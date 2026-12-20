"""Opt-in real-host receipt crash probe; retain resources on any failure."""
import json
from pathlib import Path
import secrets
import subprocess
import sys
import sysconfig

import gate
import postgres_local_credential as credential
from postgres_case import Case
from ws01_host_running_probe import RUN, MANIFEST, PG, IMAGE, SYSTEM_ID, OID, remove_credentials

HERE = Path(__file__).resolve().parent
ENTRY = HERE / 'postgres_local_entry.py'


def run_entry(args, recover=False):
    return subprocess.run([sys.executable, '-B', str(ENTRY), *args, *(['--recover'] if recover else [])],
                          capture_output=True, text=True, timeout=90)


def terminate_at(args, point, recover=False):
    code = '''import sys, time, site
site.addsitedir(%r)
import lifecycle, postgres_local_entry as e
old = lifecycle.Docker.call
clear = e.clear_intent
def call(self, *args, **kw):
    if args[:2] == ('container', 'rm') and %r == 'before_rm':
        print('CHECKPOINT', flush=True); time.sleep(120)
    result = old(self, *args, **kw)
    if args[:2] == ('container', 'rm') and %r == 'after_rm':
        print('CHECKPOINT', flush=True); time.sleep(120)
    return result
def pending(*args):
    if %r == 'before_clear':
        print('CHECKPOINT', flush=True); time.sleep(120)
    return clear(*args)
lifecycle.Docker.call = call
e.clear_intent = pending
raise SystemExit(e.main())
''' % (sysconfig.get_paths()['purelib'], point, point, point)
    proc = subprocess.Popen([sys._base_executable, '-B', '-c', code, *args,
                             *(['--recover'] if recover else [])], cwd=HERE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        lines = []
        while True:
            line = proc.stdout.readline()
            gate.require(bool(line), 'CHECKPOINT_NOT_REACHED')
            lines.append(line.strip())
            if line.strip() == 'CHECKPOINT':
                break
        proc.kill()
        proc.wait(timeout=10)
        gate.require(proc.returncode != 0, 'PROCESS_NOT_TERMINATED')
        print(json.dumps({'point': point, 'pid': proc.pid, 'exit': proc.returncode, 'output': lines}), flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        proc.stdout.close()
        proc.stderr.close()


def one(point):
    name = 'receipt' + secrets.token_hex(5)
    case = Case(RUN, name)
    root = (gate.ROOT / '.ws01-secrets' / RUN / 'cases' / name).absolute()
    identity = credential.create(root, RUN, name)
    args = [RUN, name, 'provision', '--manifest-sha256', MANIFEST,
            '--credential-volume', str(identity[0]), '--credential-file-id', str(identity[1]),
            '--system-id', SYSTEM_ID, '--control-oid', OID, '--image-id', IMAGE]
    print(json.dumps({'case': name, 'credential_identity': identity}), flush=True)
    ready = run_entry(args)
    gate.require(ready.returncode == 0 and 'CASE_READY' in ready.stdout, 'SETUP_FAILED')
    args[2] = 'cleanup'
    terminate_at(args, point)
    if point == 'after_rm':
        terminate_at(args, 'before_clear', recover=True)
    recovered = run_entry(args, recover=True)
    print(json.dumps({'recovery': point, 'exit': recovered.returncode,
                      'stdout': recovered.stdout, 'stderr': recovered.stderr}), flush=True)
    gate.require(recovered.returncode == 0 and 'CLEANUP_COMPLETED' in recovered.stdout, 'RECOVERY_FAILED')
    second = run_entry(args, recover=True)
    gate.require(second.returncode != 0, 'MISSING_INTENT_INFERRED_SUCCESS')
    repeat = run_entry(args)
    gate.require(repeat.returncode == 0 and 'CLEANUP_COMPLETED' in repeat.stdout, 'REPEAT_CLEANUP_FAILED')
    sql = ("SELECT (SELECT count(*) FROM pg_database WHERE datname='%s'), "
           "(SELECT count(*) FROM pg_roles WHERE rolname IN ('%s','%s')), "
           "(SELECT state FROM ws01_case_control.cases WHERE case_id='%s')") % (case.db, case.owner, case.runtime, name)
    check = subprocess.check_output(['docker', 'exec', '--user', 'postgres', PG, 'psql', '-X', '-qAt',
                                     '-U', 'ws01_bootstrap', '-d', 'ws01_test', '-c', sql], text=True).strip()
    gate.require(check == '0|0|CLEANUP_COMPLETED', 'POSTGRES_CLEANUP_UNKNOWN')
    remaining = subprocess.check_output(['docker', 'ps', '-aq', '--no-trunc', '--filter',
                                         'label=ws01.case=' + name, '--filter', 'label=ws01.run=' + RUN],
                                        text=True).strip()
    gate.require(not remaining, 'HELPER_CLEANUP_UNKNOWN')
    remove_credentials(root, name, identity)
    print(json.dumps({'case': name, 'postgres': check, 'repeat_recover_exit': second.returncode,
                      'repeat_cleanup_exit': repeat.returncode, 'result': 'PASS'}), flush=True)


if __name__ == '__main__':
    one('before_rm')
    one('after_rm')
