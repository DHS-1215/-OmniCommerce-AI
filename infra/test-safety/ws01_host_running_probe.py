"""Disposable, opt-in real-host probe; preserves all resources on failure."""
import json
from pathlib import Path
import secrets
import subprocess
import sys
import sysconfig
import win32con
import win32file

import gate
import postgres_local_credential as credential
from postgres_local_attestation import verified_run
from postgres_case import LOCK
import run_inputs

RUN = 'ws01st7b2cfa0d90f8480ba130f717'
MANIFEST = '3eb13ae320874ece4127b59b71fd37360eefcd719bba4b7655c1dbdec274325d'
PG = '5515f733c1f2712b7bf69346e774cc7bad88dda4cb36556160c467469350c93b'
IMAGE = 'sha256:cfadd58f168531f4a2843807ba1619aeb4f37214d9fcab0d726966f25637415d'
SYSTEM_ID = '7715873180292333602'
OID = '16384'


def remove_credentials(root, case, identity):
    gate.require({path.name for path in root.iterdir()} == {'password', 'binding.key', 'binding.json'},
                 'CREDENTIAL_INVENTORY_UNKNOWN')
    with credential.pinned(root, RUN, case) as found:
        gate.require(found == identity, 'CREDENTIAL_IDENTITY_CHANGED')
    handles = []
    try:
        for name in ('password', 'binding.key', 'binding.json'):
            path = root / name
            run_inputs.state_acl(root, path)
            info = run_inputs.check_path(path)
            gate.require(info.st_nlink == 1, 'CREDENTIAL_LINK_UNKNOWN')
            handle = win32file.CreateFile(str(path), win32con.GENERIC_READ | win32con.DELETE, 0,
                                          None, win32con.OPEN_EXISTING, 0x00200000, None)
            handles.append(handle)
            actual = win32file.GetFileInformationByHandle(handle)
            current = (actual[4], (actual[8] << 32) | actual[9])
            gate.require(not actual[0] & 0x400 and actual[7] == 1 and
                         current == (info.st_dev, info.st_ino) and
                         (name != 'password' or current == identity), 'CREDENTIAL_IDENTITY_CHANGED')
        for handle in handles:
            win32file.SetFileInformationByHandle(handle, win32file.FileDispositionInfo, True)
    finally:
        for handle in handles:
            handle.Close()
    gate.require(not any(root.iterdir()), 'CREDENTIAL_INVENTORY_UNKNOWN')
    run_inputs.state_acl(root)
    info = run_inputs.check_path(root)
    handle = win32file.CreateFile(str(root), win32con.GENERIC_READ | win32con.DELETE, 0,
                                  None, win32con.OPEN_EXISTING, 0x02200000, None)
    try:
        actual = win32file.GetFileInformationByHandle(handle)
        gate.require(not actual[0] & 0x400 and
                     (actual[4], (actual[8] << 32) | actual[9]) == (info.st_dev, info.st_ino),
                     'CREDENTIAL_DIRECTORY_CHANGED')
        win32file.SetFileInformationByHandle(handle, win32file.FileDispositionInfo, True)
    finally:
        handle.Close()


def main():
    case = 'hostrun' + secrets.token_hex(5)
    root = gate.ROOT / '.ws01-secrets' / RUN / 'cases' / case
    identity = credential.create(root, RUN, case)
    print(json.dumps({'case': case, 'credential_identity': identity}), flush=True)
    with verified_run(RUN, case, MANIFEST, identity) as (_, _, backend, verify):
        verify()
        gate.require(backend.snapshot()['container_id'] == PG, 'PG_CONTAINER_CHANGED')
    args = [RUN, case, 'provision', '--manifest-sha256', MANIFEST,
            '--credential-volume', str(identity[0]), '--credential-file-id', str(identity[1]),
            '--system-id', SYSTEM_ID, '--control-oid', OID, '--image-id', IMAGE]
    lock = subprocess.Popen(['docker', 'exec', '-i', '--user', 'postgres', PG, 'psql', '-X', '-qAt', '-v', 'ON_ERROR_STOP=1',
                             '-U', 'ws01_bootstrap', '-d', 'ws01_test'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    child = None
    try:
        lock.stdin.write("SET statement_timeout = '10s'; SELECT pg_advisory_lock(%d); SELECT 'WS01_LOCK_READY';\n" % LOCK)
        lock.stdin.flush()
        while True:
            line = lock.stdout.readline()
            gate.require(bool(line), 'LOCK_PROCESS_FAILED')
            if line.strip() == 'WS01_LOCK_READY':
                break
        code = """import sys, time, site
site.addsitedir(%r)
import lifecycle
old = lifecycle.Docker.call
def call(self, *args, **kw):
    result = old(self, *args, **kw)
    if args[0] == 'start':
        print('HOST_STARTED ' + args[1], flush=True)
        time.sleep(120)
    return result
lifecycle.Docker.call = call
import postgres_local_entry
raise SystemExit(postgres_local_entry.main())
""" % sysconfig.get_paths()['purelib']
        child = subprocess.Popen([sys._base_executable, '-B', '-c', code, *args], cwd=Path(__file__).parent,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        registered = child.stdout.readline().strip()
        started = child.stdout.readline().strip()
        gate.require(registered.startswith('HELPER_REGISTERED ') and started.startswith('HOST_STARTED '),
                     'HOST_CHECKPOINT_NOT_REACHED')
        cid = registered.split()[1]
        gate.require(started.split()[1] == cid, 'HOST_HELPER_MISMATCH')
        state = subprocess.check_output(['docker', 'inspect', '--format', '{{.State.Status}}', cid], text=True).strip()
        gate.require(state == 'running', 'HELPER_NOT_RUNNING')
        child.kill()
        child.wait(timeout=10)
        print(json.dumps({'event': 'HOST_KILLED', 'pid': child.pid, 'exit': child.returncode,
                          'container': cid, 'state': state}), flush=True)
        lock.stdin.write('SELECT pg_advisory_unlock(%d);\n\\q\n' % LOCK)
        lock.stdin.flush()
        lock.wait(timeout=10)
        retry = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('postgres_local_entry.py')),
                                *args, '--recover'], capture_output=True, text=True, timeout=90)
        print(json.dumps({'event': 'RECOVER', 'exit': retry.returncode,
                          'stdout': retry.stdout, 'stderr': retry.stderr}), flush=True)
        gate.require(retry.returncode == 0 and cid in retry.stdout and 'CASE_READY' in retry.stdout,
                     'RECOVERY_FAILED')
        args[2] = 'cleanup'
        cleanup = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('postgres_local_entry.py')),
                                  *args], capture_output=True, text=True, timeout=90)
        print(json.dumps({'event': 'CLEANUP', 'exit': cleanup.returncode,
                          'stdout': cleanup.stdout, 'stderr': cleanup.stderr}), flush=True)
        gate.require(cleanup.returncode == 0 and 'CLEANUP_COMPLETED' in cleanup.stdout, 'CLEANUP_FAILED')
        remove_credentials(root, case, identity)
        print('CREDENTIALS_REMOVED_BY_VERIFIED_HANDLES', flush=True)
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            child.wait(timeout=10)
        if lock.poll() is None:
            lock.kill()
            lock.wait(timeout=10)


if __name__ == '__main__':
    main()
