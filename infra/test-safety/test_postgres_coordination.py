"""Actual Windows file locks in isolated directories, with no installed service."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import subprocess
import sys

import pytest

import gate
import postgres_coordination as coordination


def isolated_binding(root):
    root.mkdir()
    lock = root / 'run.lock'
    lock.touch()
    binding = coordination.Binding(root, (root.stat().st_dev, root.stat().st_ino),
                                   (lock.stat().st_dev, lock.stat().st_ino), coordination.current_sid(),
                                   'S-1-5-21-1-2-3-4242')
    coordination.protect(root, binding, True)
    coordination.protect(lock, binding)
    return binding


CHILD = """
import sys
from pathlib import Path
from postgres_coordination import Binding, lock
root, device, directory, volume, file, host, broker, wait = sys.argv[1:]
binding = Binding(Path(root), (int(device), int(directory)), (int(volume), int(file)), host, broker)
try:
    with lock(binding, role='host'):
        print('LOCKED', flush=True)
        if wait == 'yes':
            sys.stdin.readline()
except Exception as error:
    print(str(error), flush=True)
    raise SystemExit(1)
"""


@contextmanager
def process(binding, wait=False):
    args = [sys.executable, '-B', '-c', CHILD, str(binding.root), *map(str, binding.root_id),
            *map(str, binding.lock_id), binding.host_sid, binding.broker_sid, 'yes' if wait else 'no']
    child = subprocess.Popen(args, cwd=Path(__file__).parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
        for stream in (child.stdin, child.stdout, child.stderr):
            stream.close()


def test_distinct_processes_contend_and_process_exit_releases_lock(tmp_path):
    binding = isolated_binding(tmp_path / 'run')
    with process(binding, wait=True) as holder:
        assert holder.stdout.readline().strip() == 'LOCKED'
        with process(binding) as competitor:
            assert 'RUN_LOCKED_OR_INTERRUPTED' in competitor.communicate(timeout=10)[0]
            assert competitor.returncode == 1
        holder.kill()
        holder.wait(timeout=10)
    with process(binding) as successor:
        assert successor.communicate(timeout=10)[0].strip() == 'LOCKED'
        assert successor.returncode == 0


def test_run_locks_are_independent(tmp_path):
    left, right = (isolated_binding(tmp_path / name) for name in ('left', 'right'))
    with process(left, wait=True) as holder:
        assert holder.stdout.readline().strip() == 'LOCKED'
        with process(right) as independent:
            assert independent.communicate(timeout=10)[0].strip() == 'LOCKED'
            assert independent.returncode == 0


def test_corrupt_lock_and_unapproved_sid_are_rejected(tmp_path):
    binding = isolated_binding(tmp_path / 'run')
    with pytest.raises(gate.Refused, match='PG_COORDINATION_IDENTITY_MISMATCH'):
        with coordination.lock(binding, role='broker'):
            pytest.fail('unapproved Broker token')
    with process(replace(binding, broker_sid='S-1-5-21-1-2-3-4243')) as wrong_acl:
        assert 'PG_COORDINATION_ACL_INVALID' in wrong_acl.communicate(timeout=10)[0]
    (binding.root / 'run.lock').write_bytes(b'changed')
    with process(binding) as corrupt:
        assert 'PG_COORDINATION_LOCK_CHANGED' in corrupt.communicate(timeout=10)[0]
        assert corrupt.returncode == 1


def test_replaced_lock_identity_is_rejected(tmp_path):
    binding = isolated_binding(tmp_path / 'run')
    lock = binding.root / 'run.lock'
    lock.rename(binding.root / 'original.lock')
    lock.touch()
    coordination.protect(lock, binding)
    with process(binding) as replaced:
        assert 'PG_COORDINATION_LOCK_CHANGED' in replaced.communicate(timeout=10)[0]
        assert replaced.returncode == 1


def test_ntfs_denies_open_when_host_file_access_is_absent(tmp_path):
    import win32security as security

    binding = isolated_binding(tmp_path / 'run')
    acl = security.ACL()
    acl.AddAccessAllowedAce(security.ACL_REVISION, 0x120089,
                            security.ConvertStringSidToSid(binding.broker_sid))
    security.SetNamedSecurityInfo(str(binding.root / 'run.lock'), security.SE_FILE_OBJECT,
                                  security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                  None, None, acl, None)
    with process(binding) as denied:
        assert 'PG_COORDINATION_UNAVAILABLE' in denied.communicate(timeout=10)[0]
        assert denied.returncode == 1
