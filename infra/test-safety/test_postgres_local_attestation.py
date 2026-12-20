import os
import json
import subprocess
import sysconfig
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import gate
import postgres_local_attestation as attestation
import run_inputs
import postgres_local_entry as entry
import postgres_local_credential as credential
from postgres_local_lock import run_lock
from postgres_local_intent import Intent
from postgres_case import Case


class AttestationInputTests(unittest.TestCase):
    def test_unresolved_helpers_fail_closed_before_creation(self):
        run = 'ws01st' + '1' * 24
        class Backend:
            def __init__(self, occupied):
                self.occupied = occupied
                self.calls = []

            def call(self, *args):
                self.calls.append(args)
                return 'a' * 64 if args[-1] == 'label=ws01.role=' + self.occupied else ''
        for role in ('local-provisioner', 'local-runtime'):
            backend = Backend(role)
            with self.assertRaisesRegex(gate.Refused, 'UNRESOLVED_HELPER_REQUIRES_REVIEW'):
                entry.require_no_unresolved_helpers(backend, run)
            self.assertTrue(all(call[0] == 'ps' for call in backend.calls))
        entry.require_no_unresolved_helpers(Backend('none'), run)

    def test_unapproved_image_is_rejected_before_resource_access(self):
        with patch.object(entry, 'verified_run') as verify:
            with self.assertRaisesRegex(gate.Refused, 'HELPER_IDENTITY_INVALID'):
                entry.execute('ws01st' + '1' * 24, 'a', 'provision', '0' * 64,
                              (1, 2), '123', 1, 'sha256:' + 'f' * 64)
            verify.assert_not_called()

    def test_invalid_binding_is_rejected_before_opening_resources(self):
        with patch.object(attestation.lifecycle, 'pin_state_root') as pin:
            for digest, identity in (('invalid', (1, 2)), ('0' * 64, (0, 2)),
                                     ('0' * 64, (True, 2))):
                with self.subTest(digest=digest, identity=identity):
                    with self.assertRaises(gate.Refused):
                        with attestation.verified_run('ws01st' + '1' * 24, 'a', digest, identity):
                            pass
            pin.assert_not_called()

    def test_helper_requires_exact_container_and_readonly_mount(self):
        case = Case('ws01st' + '1' * 24, 'a')
        container = 'a' * 64
        network = 'b' * 64
        image = 'sha256:' + 'c' * 64
        command = ['python', '-B']
        source = Path('D:/fixture/password')
        raw = {'Id': container, 'Image': image, 'State': {'Status': 'created'},
               'NetworkSettings': {'Networks': {case.run + '_test_data': {'NetworkID': network}}},
               'Config': {'Labels': {'ws01.run': case.run, 'ws01.case': case.case_id,
                                     'ws01.role': 'local-provisioner'},
                          'User': entry.USER, 'Cmd': command, 'Entrypoint': None,
                          'Env': ['PATH=/bin'], 'Tty': False, 'OpenStdin': False},
               'HostConfig': {'NetworkMode': network, 'ReadonlyRootfs': True, 'Privileged': False,
                              'CapDrop': ['ALL'], 'SecurityOpt': ['no-new-privileges']},
               'Mounts': [{'Destination': '/secret', 'Type': 'bind', 'RW': False, 'Source': str(source)}]}
        class Backend:
            def call(self, *args):
                if args[0] == 'image':
                    return json.dumps([{'Id': image, 'Config': {'Env': ['PATH=/bin']}}])
                return json.dumps([raw])
        with patch.object(gate, 'same_path', return_value=True):
            self.assertEqual(entry.inspect_helper(Backend(), container, case, image, network, command,
                                                  {'/secret': source}), 'created')
            with self.assertRaisesRegex(gate.Refused, 'HELPER_BATCH_MISMATCH'):
                entry.inspect_helper(Backend(), container, case, image, network, command,
                                     {'/secret': source}, batch='1' * 32)
            raw['Mounts'][0]['RW'] = True
            with self.assertRaisesRegex(gate.Refused, 'HELPER_MOUNT_MISMATCH'):
                entry.inspect_helper(Backend(), container, case, image, network, command, {'/secret': source})
            raw['Mounts'][0]['RW'] = False
            raw['Id'] = 'd' * 64
            with self.assertRaisesRegex(gate.Refused, 'HELPER_CONFIG_INVALID'):
                entry.inspect_helper(Backend(), container, case, image, network, command, {'/secret': source})
            raw['Id'] = container
            raw['Config']['Labels']['ws01.role'] = 'local-provisioner'
            raw['NetworkSettings']['Networks']['unexpected'] = {'NetworkID': 'e' * 64}
            with self.assertRaisesRegex(gate.Refused, 'HELPER_NETWORK_MISMATCH'):
                entry.inspect_helper(Backend(), container, case, image, network, command, {'/secret': source})
            del raw['NetworkSettings']['Networks']['unexpected']
            raw['Config']['Labels']['ws01.role'] = 'local-runtime'
            self.assertEqual(entry.inspect_helper(Backend(), container, case, image, network, command,
                                                  {'/secret': source}, 'local-runtime'), 'created')
            with self.assertRaisesRegex(gate.Refused, 'HELPER_CONFIG_INVALID'):
                entry.inspect_helper(Backend(), container, case, image, network, command, {'/secret': source})


@unittest.skipUnless(sys.platform == 'win32', 'Windows NTFS and ACL required')
class CredentialGuardTests(unittest.TestCase):
    def test_intent_records_creation_and_preserves_unresolved_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'state'
            run_inputs.state_acl(root, create=True)
            run = 'ws01st' + '1' * 24
            intent = Intent(root, run)
            original = intent.begin('a', 'b' * 32, 'provision', 'sha256:' + 'c' * 64, 'd' * 64)
            self.assertEqual(original['state'], 'CREATE_INTENT')
            with self.assertRaisesRegex(gate.Refused, 'UNRESOLVED_INTENT_REQUIRES_REVIEW'):
                intent.begin('a', 'e' * 32, 'provision', 'sha256:' + 'c' * 64, 'd' * 64)
            registered = intent.register(original, 'f' * 64)
            self.assertEqual(registered['state'], 'CREATED')
            self.assertEqual(json.loads(intent.path.read_text()), registered)
            self.assertEqual(intent.read('a', 'provision', 'sha256:' + 'c' * 64, 'd' * 64), registered)
            with self.assertRaisesRegex(gate.Refused, 'INTENT_MISMATCH'):
                intent.read('b', 'provision', 'sha256:' + 'c' * 64, 'd' * 64)
            with self.assertRaisesRegex(gate.Refused, 'INTENT_CHANGED'):
                intent.register(original, 'a' * 64)
            result = entry.validated_result(json.dumps({'case': 'a', 'state': 'CASE_READY',
                                            'database_oid': 3, 'owner_oid': 1, 'runtime_oid': 2}),
                                            'provision', 'a', '123', 1)
            completed = intent.complete(registered, result)
            self.assertEqual(completed['state'], 'COMPLETED')
            self.assertEqual(completed['exit_code'], 0)
            self.assertEqual(intent.read('a', 'provision', 'sha256:' + 'c' * 64, 'd' * 64), completed)
            damaged = dict(completed, result=completed['result'] + ' ')
            intent.path.write_text(json.dumps(damaged))
            with self.assertRaisesRegex(gate.Refused, 'INTENT_RESULT_INVALID'):
                intent.read('a', 'provision', 'sha256:' + 'c' * 64, 'd' * 64)

    def test_result_must_match_action_and_contain_only_known_fields(self):
        data = {'case': 'a', 'state': 'CASE_READY', 'database_oid': 3, 'owner_oid': 1, 'runtime_oid': 2}
        with self.assertRaisesRegex(gate.Refused, 'HELPER_OUTPUT_INVALID'):
            entry.validated_result(json.dumps(data), 'cleanup', 'a', '123', 1)
        data['extra'] = 'secret'
        with self.assertRaisesRegex(gate.Refused, 'HELPER_OUTPUT_INVALID'):
            entry.validated_result(json.dumps(data), 'provision', 'a', '123', 1)

    def test_run_lock_releases_on_independent_process_termination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'state'
            run_inputs.state_acl(root, create=True)
            run = 'ws01st' + '1' * 24
            child_code = ('import sys,time,site;site.addsitedir(sys.argv[3]);sys.path.insert(0,sys.argv[4]);'
                          'from pathlib import Path;from types import SimpleNamespace;'
                          'from postgres_local_lock import run_lock;'
                          'lock=run_lock(SimpleNamespace(root=Path(sys.argv[1])),sys.argv[2]);'
                          'lock.__enter__();print("READY",flush=True);time.sleep(60)')
            child = subprocess.Popen([sys._base_executable, '-B', '-c', child_code, str(root), run,
                                      sysconfig.get_paths()['purelib'], str(Path(__file__).resolve().parent)],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                ready = child.stdout.readline().strip()
                if ready != 'READY':
                    child.wait(5)
                    self.fail('lock child failed: ' + child.stderr.read())
                with self.assertRaisesRegex(gate.Refused, 'RUN_LOCKED_OR_INTERRUPTED'):
                    with run_lock(SimpleNamespace(root=root), run):
                        pass
                child.kill()
                child.wait(5)
                self.assertNotEqual(child.returncode, 0)
                self.assertFalse((root / (run + '.lock')).exists())
                with run_lock(SimpleNamespace(root=root), run):
                    self.assertTrue((root / (run + '.lock')).exists())
                self.assertFalse((root / (run + '.lock')).exists())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(5)
                child.stdout.close()
                child.stderr.close()

    def test_unknown_existing_lock_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'state'
            run_inputs.state_acl(root, create=True)
            run = 'ws01st' + '1' * 24
            path = root / (run + '.lock')
            path.write_bytes(b'unknown')
            with self.assertRaisesRegex(gate.Refused, 'RUN_LOCKED_OR_INTERRUPTED'):
                with run_lock(SimpleNamespace(root=root), run):
                    pass
            self.assertEqual(path.read_bytes(), b'unknown')

    def test_persisted_binding_rejects_content_change_and_wrong_case(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary) / 'cases'
            run_inputs.state_acl(parent, create=True)
            root = parent / 'a'
            run = 'ws01st' + '1' * 24
            identity = credential.create(root, run, 'a')
            with credential.pinned(root, run, 'a') as found:
                self.assertEqual(found, identity)
            with self.assertRaisesRegex(gate.Refused, 'CASE_CREDENTIAL_ALREADY_EXISTS'):
                credential.create(root, run, 'a')
            with self.assertRaisesRegex(gate.Refused, 'CASE_CREDENTIAL_BINDING_INVALID'):
                with credential.pinned(root, run, 'b'):
                    pass
            path = root / 'password'
            info = path.stat()
            path.write_bytes(b'x' * 64)
            self.assertEqual(path.stat().st_ino, info.st_ino)
            with self.assertRaisesRegex(gate.Refused, 'CASE_CREDENTIAL_CHANGED'):
                with credential.pinned(root, run, 'a'):
                    pass

    def test_acl_file_identity_and_write_exclusion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'case'
            run_inputs.state_acl(root, create=True)
            path = root / 'password'
            path.write_bytes(b'x' * 64)
            run_inputs.state_acl(root, path)
            info = path.stat()
            with run_inputs.guard(path.absolute()) as identity:
                self.assertEqual(identity, (info.st_dev, info.st_ino))
                with self.assertRaises(PermissionError):
                    with path.open('wb'):
                        pass
                with self.assertRaises(PermissionError):
                    os.unlink(path)
            self.assertEqual(path.read_bytes(), b'x' * 64)
