"""Exercise the WS-01 state ACL against disposable Windows NTFS objects."""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import gate
import lifecycle
import run_inputs


RUN = 'ws01st' + 'a' * 24
OTHER_RUN = 'ws01st' + 'b' * 24


def windows_call(api, name, result, *args):
    function = getattr(api, name)
    function.restype = result
    function.argtypes = args
    return function


@contextmanager
def everyone_restricted_token():
    """Exercise real NTFS access with an Everyone-only restricting SID."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    security = ctypes.WinDLL('advapi32', use_last_error=True)
    handle = wintypes.HANDLE
    pointer = ctypes.c_void_p

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [('sid', pointer), ('attributes', wintypes.DWORD)]

    def require(ok):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    with ExitStack() as stack:
        local_free = windows_call(kernel, 'LocalFree', pointer, pointer)
        close = windows_call(kernel, 'CloseHandle', wintypes.BOOL, handle)
        process = windows_call(kernel, 'GetCurrentProcess', handle)
        open_token = windows_call(security, 'OpenProcessToken', wintypes.BOOL,
                                  handle, wintypes.DWORD, ctypes.POINTER(handle))
        to_sid = windows_call(security, 'ConvertStringSidToSidW', wintypes.BOOL,
                              wintypes.LPCWSTR, ctypes.POINTER(pointer))
        restrict = windows_call(security, 'CreateRestrictedToken', wintypes.BOOL,
                                handle, wintypes.DWORD, wintypes.DWORD, pointer,
                                wintypes.DWORD, pointer, wintypes.DWORD,
                                ctypes.POINTER(SidAndAttributes), ctypes.POINTER(handle))
        impersonate = windows_call(security, 'ImpersonateLoggedOnUser', wintypes.BOOL, handle)
        revert = windows_call(security, 'RevertToSelf', wintypes.BOOL)
        user, restricted, everyone = handle(), handle(), pointer()
        require(open_token(process(), 0x000a, ctypes.byref(user)))  # TOKEN_QUERY | TOKEN_DUPLICATE
        stack.callback(close, user)
        require(to_sid('S-1-1-0', ctypes.byref(everyone)))
        stack.callback(local_free, everyone)
        require(restrict(user, 1, 0, None, 0, None, 1, ctypes.byref(SidAndAttributes(everyone, 0)),
                         ctypes.byref(restricted)))  # DISABLE_MAX_PRIVILEGE
        stack.callback(close, restricted)
        require(impersonate(restricted))
        stack.callback(lambda: require(revert()))
        yield


def open_access(path, rights, disposition=3, directory=False):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    handle = wintypes.HANDLE
    open_file = windows_call(kernel, 'CreateFileW', handle, wintypes.LPCWSTR, wintypes.DWORD,
                             wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, handle)
    close = windows_call(kernel, 'CloseHandle', wintypes.BOOL, handle)
    flags = 0x00200000 | (0x02000000 if directory else 0)
    file = open_file(str(path), rights, 7, None, disposition, flags, None)
    if file == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    close(file)


def acl_fixture(path, action='read'):
    system = Path(run_inputs.windows_environment()['SYSTEMROOT'])
    exe = system / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = r"""
$ErrorActionPreference='Stop'
$path=$env:WS_ACL_FIXTURE
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
$acl=Get-Acl -LiteralPath $path
$everyone=[Security.Principal.SecurityIdentifier]::new('S-1-1-0')
if ($env:WS_ACL_ACTION -eq 'grant-everyone') {
  $inherit=if ([IO.Directory]::Exists($path)) {'ContainerInherit,ObjectInherit'} else {'None'}
  $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
      $everyone,'FullControl',$inherit,'None','Allow'))
} elseif ($env:WS_ACL_ACTION -eq 'protect-root') {
  $acl.SetAccessRuleProtection($true,$false)
  foreach ($rule in @($acl.Access)) { $acl.RemoveAccessRuleSpecific($rule) }
  $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
      $sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
} elseif ($env:WS_ACL_ACTION -eq 'remove-explicit-everyone') {
  $acl.PurgeAccessRules($everyone)
}
if ($env:WS_ACL_ACTION -ne 'read') {
  (Get-Item -LiteralPath $path).SetAccessControl($acl)
  $acl=Get-Acl -LiteralPath $path
}
$raw=[Security.AccessControl.RawSecurityDescriptor]::new($acl.Sddl)
$rules=@($raw.DiscretionaryAcl | ForEach-Object {
  @{sid=$_.SecurityIdentifier.Value; mask=$_.AccessMask; flags=[int]$_.AceFlags; type=[int]$_.AceType}
})
@{current=$sid.Value; owner=$raw.Owner.Value; protected=$acl.AreAccessRulesProtected; rules=$rules} |
  ConvertTo-Json -Compress -Depth 4
"""
    values = dict(SystemRoot=str(system), WINDIR=str(system), WS_ACL_FIXTURE=str(path),
                  WS_ACL_ACTION=action)
    result = subprocess.run([str(exe), '-NoProfile', '-NonInteractive', '-Command', script],
                            env=values, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace'))
    return json.loads(result.stdout)


@unittest.skipUnless(os.name == 'nt', 'Windows NTFS ACL test')
class StateAclTests(unittest.TestCase):
    def setUp(self):
        # Use a unique disposable directory on the same NTFS volume as the repo.
        drive = Path(lifecycle.ROOT.anchor)
        work = self.enterContext(tempfile.TemporaryDirectory(prefix='ws01-state-acl-', dir=drive))
        self.parent = Path(work)
        self.root = self.parent / '.ws01-runs'
        self.store = lifecycle.ManifestStore(self.root)
        self.data = {'run': RUN, 'project': RUN}

    def assert_acl(self, path, protected, flags, mask=0x1f01ff):
        descriptor = acl_fixture(path)
        self.assertEqual(descriptor['owner'], descriptor['current'])
        self.assertIs(descriptor['protected'], protected)
        self.assertEqual(descriptor['rules'], [
            dict(sid=descriptor['current'], mask=mask, flags=flags, type=0)])

    def assert_denied(self, operation, *args):
        with self.assertRaises(OSError) as failure:
            operation(*args)
        self.assertEqual(failure.exception.winerror, 5)  # ERROR_ACCESS_DENIED

    def test_owner_and_exact_protected_root_acl_after_repeated_initialization(self):
        acl_fixture(self.parent, 'grant-everyone')
        run_inputs.state_acl(self.root, create=True)
        before = self.root.stat(follow_symlinks=False)
        self.assert_acl(self.root, True, 3)
        run_inputs.state_acl(self.root, create=True)
        self.assertTrue(os.path.samestat(before, self.root.stat(follow_symlinks=False)))
        self.assert_acl(self.root, True, 3)

    def test_new_manifest_lock_directory_and_nested_file_inherit_only_runner(self):
        self.store.write(self.data, new=True)
        lock = self.store.claim(RUN)
        nested = self.root / RUN
        nested.mkdir()
        evidence = nested / 'evidence'
        evidence.write_bytes(b'fixture')
        self.assert_acl(self.store.path(RUN), False, 16)
        self.assert_acl(lock, False, 16)
        self.assert_acl(nested, False, 19)
        self.assert_acl(evidence, False, 16)

    def test_sealed_snapshot_uses_explicit_read_access(self):
        self.store.write(self.data, new=True)
        nested = self.root / RUN
        nested.mkdir()
        evidence = nested / 'evidence'
        evidence.write_bytes(b'fixture')
        run_inputs.acl(evidence, install=True)
        run_inputs.acl(nested, install=True)
        self.addCleanup(run_inputs.acl, nested, install=True, building=True)
        self.assert_acl(nested, True, 0, 0x1200a9)
        self.assert_acl(evidence, True, 0, 0x1200a9)
        self.assert_denied(open_access, evidence, 2)  # FILE_WRITE_DATA
        self.assert_denied(open_access, nested / 'another', 2, 1)  # CREATE_NEW

    def snapshot(self):
        snapshot = run_inputs.Inputs(self.store, self.parent, RUN, 'postgres')
        # Preserve cleanup even if the production path leaves a sealed directory.
        self.addCleanup(lambda: run_inputs.acl(snapshot.directory, install=True, building=True)
                        if snapshot.directory.is_dir() else None)
        return snapshot

    def test_v3_snapshot_access_after_root_acl_change(self):
        snapshot = self.snapshot()
        record, hashes = snapshot.create(lifecycle.COMPOSE, lifecycle.ENV_FILE)
        with self.assertRaises(FileExistsError):
            snapshot.create(lifecycle.COMPOSE, lifecycle.ENV_FILE)
        acl_fixture(self.root, 'grant-everyone')
        acl_fixture(self.root, 'protect-root')
        manifest = dict(inputs=record, compose_sha256=hashes[0], env_sha256=hashes[1])
        with snapshot.pinned():
            snapshot.verify(manifest)
            for path in snapshot.paths:
                self.assert_denied(path.unlink)
        self.assert_acl(snapshot.directory, True, 0, 0x1200a9)
        open_access(snapshot.directory, 0x20, directory=True)
        for path in snapshot.paths:
            self.assert_acl(path, True, 0, 0x1200a9)
            open_access(path, 0x21)  # FILE_READ_DATA | FILE_EXECUTE
            open_access(path, 0x40000)  # Owner retains implicit WRITE_DAC.
            self.assert_denied(open_access, path, 2)
            self.assert_denied(path.unlink)
        probe = self.parent / 'public'
        probe.touch()
        acl_fixture(probe, 'grant-everyone')
        with everyone_restricted_token():
            open_access(probe, 1)
            for path in snapshot.paths:
                for rights in (1, 2, 0x40000, 0x80000):
                    with self.subTest(file=path.name, rights=rights):
                        self.assert_denied(open_access, path, rights)
                self.assert_denied(path.unlink)
            self.assert_denied(open_access, snapshot.directory / 'new', 2, 1)

    def test_v3_snapshot_seal_failure_cannot_publish_or_reuse_partial_input(self):
        snapshot = self.snapshot()
        apply_acl = run_inputs.acl

        def interrupt(path, *, install=False, building=False):
            if path == snapshot.directory and install and not building:
                raise OSError('injected final directory seal failure')
            return apply_acl(path, install=install, building=building)

        with patch.object(run_inputs, 'acl', side_effect=interrupt):
            with self.assertRaisesRegex(OSError, 'injected final directory seal failure'):
                snapshot.create(lifecycle.COMPOSE, lifecycle.ENV_FILE)
        self.assertFalse(self.store.path(RUN).exists())
        for path in snapshot.paths:
            self.assert_acl(path, True, 0, 0x1200a9)
        with self.assertRaisesRegex(gate.Refused, 'SNAPSHOT_ACL_INVALID'):
            with snapshot.pinned():
                self.fail('partial snapshot opened')
        with self.assertRaises(FileExistsError):
            snapshot.create(lifecycle.COMPOSE, lifecycle.ENV_FILE)

    def test_private_profile_ancestry_and_staged_publication(self):
        local = Path(run_inputs.windows_environment()['LOCALAPPDATA'])
        for directory in [*reversed(local.parents), local]:
            run_inputs.check_path(directory)
        workspace = self.enterContext(tempfile.TemporaryDirectory(prefix='ws01-state-acl-', dir=local))
        parent = Path(workspace) / 'private'
        run_inputs.state_acl(parent, create=True)
        staging = parent / '.staging'
        self.store.write(self.data, new=True)
        source = self.store.path(RUN)
        original = source.read_bytes()
        source_id = source.stat().st_ino
        run_inputs.state_acl(staging, create=True)
        store = lifecycle.ManifestStore(staging)
        with store.path(RUN).open('xb') as output:
            output.write(original)
            output.flush()
            os.fsync(output.fileno())
        self.assert_acl(store.path(RUN), False, 16)
        target = parent / '.ws01-runs'
        # A restart before the single publication step sees staging only.
        self.assertFalse(target.exists())
        self.assertEqual(lifecycle.ManifestStore(staging).read(RUN), self.data)
        staged_id = staging.stat().st_ino
        staging.rename(target)
        self.assertEqual(target.stat().st_ino, staged_id)
        self.assertEqual((target / store.path(RUN).name).read_bytes(), original)
        self.assertFalse(staging.exists())
        self.assertEqual(lifecycle.ManifestStore(target).read(RUN), self.data)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(source.stat().st_ino, source_id)
        with everyone_restricted_token():
            for directory in [*reversed(local.parents), local, parent, target]:
                for rights in (0x40, 0x10000, 0x40000, 0x80000):
                    with self.subTest(directory=directory, rights=rights):
                        self.assert_denied(open_access, directory, rights, 3, True)

    def test_fixed_root_rejects_missing_replaced_and_widened_directory(self):
        private = self.parent / 'private'
        workspace = private / 'workspace'
        active = workspace / '.ws01-runs'
        for directory in (private, workspace, active):
            run_inputs.state_acl(directory, create=True)
        with run_inputs.guard(active, True) as binding:
            pass
        old = self.store
        old.write(self.data, new=True)
        with patch.object(lifecycle, 'MANIFEST_DIR', active), patch.object(lifecycle, 'MANIFEST_DIR_ID', binding), \
             patch.dict(os.environ, {'WS01_STATE_ROOT': str(old.root)}):
            store = lifecycle.ManifestStore()
            self.assertEqual(store.root, active)
            with ExitStack() as stack:
                lifecycle.pin_state_root(stack, store)
                self.assertFalse(store.path(RUN).exists())
            with self.assertRaises(FileNotFoundError):
                lifecycle.create_only(RUN, 'test-context')
            saved = workspace / 'original'
            active.rename(saved)
            with self.assertRaisesRegex(gate.Refused, 'STATE_ROOT_MISSING'):
                lifecycle.prepare('postgres', 'test-context')
            self.assertFalse(active.exists())
            run_inputs.state_acl(active, create=True)
            with self.assertRaisesRegex(gate.Refused, 'STATE_ROOT_IDENTITY_MISMATCH'):
                lifecycle.start_run(RUN, 'test-context', authorized=True)
            active.rmdir()
            saved.rename(active)
            acl_fixture(active, 'grant-everyone')
            with self.assertRaisesRegex(gate.Refused, 'STATE_ACL_INVALID'):
                lifecycle.prepare('postgres', 'test-context')
            self.assertEqual(old.read(RUN), self.data)

    def test_restricted_token_evidence_access(self):
        self.store.write(self.data, new=True)
        self.store.write({'run': OTHER_RUN, 'project': OTHER_RUN}, new=True)
        evidence, other = self.store.path(RUN), self.store.path(OTHER_RUN)
        probe = self.parent / 'public'
        probe.write_bytes(b'fixture')
        acl_fixture(probe, 'grant-everyone')
        original = evidence.read_bytes()
        with everyone_restricted_token():
            self.assertEqual(probe.read_bytes(), b'fixture')
            for name, operation, args in [
                ('read', open_access, (evidence, 1)),  # FILE_READ_DATA
                ('create', open_access, (self.root / 'new', 2, 1)),
                ('modify', open_access, (evidence, 2)),
                ('delete', evidence.unlink, ()),
                ('other-run', open_access, (other, 1)),
            ]:
                with self.subTest(operation=name):
                    self.assert_denied(operation, *args)
        self.assertEqual(evidence.read_bytes(), original)
        self.assertTrue(other.exists())
        self.assertFalse((self.root / 'new').exists())

    def test_restricted_token_cannot_open_evidence_for_acl_write(self):
        self.store.write(self.data, new=True)
        evidence = self.store.path(RUN)
        open_access(evidence, 0x00040000)  # WRITE_DAC
        with everyone_restricted_token():
            self.assert_denied(open_access, evidence, 0x00040000)
        self.assert_acl(evidence, False, 16)

    def test_root_inheritance_protection_leaves_parent_delete_child_right(self):
        parent = self.parent / 'containing'
        root = parent / '.ws01-runs'
        run_inputs.state_acl(parent, create=True)
        run_inputs.state_acl(root, create=True)
        with everyone_restricted_token():
            self.assert_denied(open_access, parent, 0x40, 3, True)  # FILE_DELETE_CHILD

        acl_fixture(parent, 'grant-everyone')
        self.assert_acl(root, True, 3)
        with everyone_restricted_token():
            open_access(parent, 0x40, directory=True)
            self.assert_denied(root.rename, parent / 'moved')
        self.assertTrue(root.exists())

    def test_interrupted_acl_transition_rejects_explicit_leftover_then_recovers(self):
        acl_fixture(self.parent, 'grant-everyone')
        self.root.mkdir()
        evidence = self.store.path(RUN)
        evidence.write_text(json.dumps(self.data), encoding='utf-8')
        other = self.store.path(OTHER_RUN)
        other.write_text(json.dumps({'run': OTHER_RUN, 'project': OTHER_RUN}), encoding='utf-8')
        original = [(p.stat().st_ino, p.read_bytes()) for p in (evidence, other)]
        acl_fixture(evidence, 'grant-everyone')
        acl_fixture(self.root, 'protect-root')

        self.assert_acl(self.root, True, 3)
        self.assert_acl(other, False, 16)
        with self.assertRaisesRegex(gate.Refused, 'STATE_ACL_INVALID'):
            self.store.read(RUN)

        acl_fixture(evidence, 'remove-explicit-everyone')
        self.assert_acl(evidence, False, 16)
        self.assertEqual(self.store.read(RUN), self.data)
        self.assertEqual([(p.stat().st_ino, p.read_bytes()) for p in (evidence, other)], original)

    def test_broadened_acl_is_rejected_without_repair(self):
        self.store.write(self.data, new=True)
        evidence = self.store.path(RUN)
        for path in (evidence, self.root):
            with self.subTest(path=path.name):
                widened = acl_fixture(path, 'grant-everyone')
                with self.assertRaisesRegex(gate.Refused, 'STATE_ACL_INVALID'):
                    self.store.read(RUN)
                self.assertEqual(acl_fixture(path), widened)

    def test_failed_manifest_replacement_preserves_previous_evidence(self):
        self.store.write(self.data, new=True)
        evidence = self.store.path(RUN)
        before = evidence.read_bytes()
        with patch.object(lifecycle.os, 'replace', side_effect=OSError('injected')):
            with self.assertRaisesRegex(OSError, 'injected'):
                self.store.write(dict(self.data, state='updated'))
        self.assertEqual(evidence.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [evidence])
        self.assert_acl(evidence, False, 16)
        self.store.write(dict(self.data, state='updated'))
        self.assertEqual(self.store.read(RUN)['state'], 'updated')


if __name__ == '__main__':
    unittest.main()
