"""Grant tests use isolated NTFS files and an isolated local pipe."""
import json
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4


@unittest.skipUnless(sys.platform == 'win32', 'Windows ACL and named pipe required')
class GrantTests(unittest.TestCase):
    def setUp(self):
        from run_inputs import state_acl
        from secret_broker_windows import GRANT_AUTHORIZER_RUN, GRANT_MANAGER

        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp).resolve() / 'private'
        state_acl(self.root, create=True)
        self.old_run = GRANT_AUTHORIZER_RUN
        self.grants = {self.old_run: [GRANT_MANAGER], 'ws01st' + '8' * 24: ['S-1-5-18']}
        self.config = self.root / 'broker.json'
        self.config.write_text(json.dumps(dict(host='127.0.0.1', port=54947,
                                               server_name='127.0.0.1', grants=self.grants)), encoding='utf-8')
        self.registry = SimpleNamespace(grants={k: frozenset(v) for k, v in self.grants.items()},
                                        delivery=threading.RLock())
        self.stop = threading.Event()

    def add(self, actor=None, body=None):
        from secret_broker_windows import add_run_grant, GRANT_MANAGER, GRANT_REQUEST

        return add_run_grant(self.root, self.registry, actor or GRANT_MANAGER,
                             GRANT_REQUEST if body is None else body, self.stop)

    def test_exact_identity_scope_and_idempotent_restart(self):
        from secret_broker_windows import GRANT_MANAGER, GRANT_RUN, settings

        original = self.config.read_bytes()
        self.assertEqual(self.add(actor='S-1-5-18'), {'status': 'DENIED'})
        self.assertEqual(self.add(body={'run': self.old_run, 'sid': GRANT_MANAGER}), {'status': 'DENIED'})
        self.assertEqual(self.add(body={'run': GRANT_RUN, 'sid': 'S-1-5-18'}), {'status': 'DENIED'})
        authorizer = self.registry.grants.pop(self.old_run)
        self.assertEqual(self.add(), {'status': 'DENIED'})
        self.registry.grants[self.old_run] = authorizer
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self.add()['status'], 'GRANTED')
        persisted = self.config.read_bytes()
        self.assertEqual(self.add()['status'], 'GRANTED')
        self.assertEqual(self.config.read_bytes(), persisted)
        cfg = settings(self.root)
        self.assertEqual(cfg['grants'], {**self.grants, GRANT_RUN: [GRANT_MANAGER]})
        self.assertEqual(self.registry.grants[GRANT_RUN], frozenset([GRANT_MANAGER]))
        result = subprocess.run([sys.executable, '-B', '-c',
                                 'import json,sys; from pathlib import Path; '
                                 'from secret_broker_windows import settings; '
                                 'print(json.dumps(settings(Path(sys.argv[1]))["grants"],sort_keys=True))',
                                 str(self.root)], cwd=Path(__file__).resolve().parent,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), cfg['grants'])

    def test_failure_before_and_after_replace_fails_closed(self):
        import secret_broker_windows as broker

        original = self.config.read_bytes()
        with patch.object(broker.os, 'replace', side_effect=OSError('fixture')):
            with self.assertRaises(OSError):
                self.add()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(self.registry.grants, {k: frozenset(v) for k, v in self.grants.items()})
        original_replace = broker.os.replace

        def replace_then_fail(source, target):
            original_replace(source, target)
            raise OSError('ambiguous publish')

        with patch.object(broker.os, 'replace', side_effect=replace_then_fail):
            with self.assertRaises(OSError):
                self.add()
        self.assertTrue(self.stop.is_set())
        self.assertEqual(self.registry.grants, {})
        self.assertEqual(broker.settings(self.root)['grants'][broker.GRANT_RUN], [broker.GRANT_MANAGER])

    def test_protected_configuration_keeps_its_acl(self):
        import secret_broker_windows as broker
        import win32security as security

        owner = broker.current_sid()
        descriptor = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f'O:{owner}D:P(A;;FA;;;{owner})', 1)
        security.SetNamedSecurityInfo(str(self.config), security.SE_FILE_OBJECT, 4 - 0x80000000,
                                      None, None, descriptor.GetSecurityDescriptorDacl(), None)
        before = broker.grant_acl(self.config, owner)
        self.assertTrue(before[1])
        self.assertEqual(self.add()['status'], 'GRANTED')
        self.assertEqual(broker.grant_acl(self.config, owner), before)

    def test_authenticated_pipe_and_denied_runtime_dispatch(self):
        import secret_broker_windows as broker
        from secret_broker import Registry

        self.assertEqual(broker.current_sid(), broker.GRANT_MANAGER)
        name = r'\\.\pipe\OmniCommerceWS01SecretBroker.test.' + uuid4().hex
        path = self.root / 'registry.sqlite3'
        Registry.initialize(path, broker.protect, '127.0.0.1')
        registry = Registry(path, broker.unprotect, self.grants)
        self.assertEqual(registry.dispatch('fixture', 'ADD_RUN_GRANT', broker.GRANT_REQUEST, runtime=True),
                         {'status': 'DENIED'})
        with broker.handle(broker.pipe_listener(name, broker.current_sid(), {broker.GRANT_MANAGER})) as pipe:
            thread = threading.Thread(target=broker.serve_pipe, args=(pipe, registry, self.stop, self.root))
            thread.start()
            try:
                self.assertEqual(broker.PipeTransport(name, broker.current_sid()).exchange(
                    'reserve', {'run': broker.GRANT_RUN, 'case_id': 'a'}), {'status': 'DENIED'})
                result = broker.PipeTransport(name, broker.current_sid()).exchange('ADD_RUN_GRANT',
                                                                                  broker.GRANT_REQUEST)
                self.assertEqual(result, {'status': 'GRANTED', **broker.GRANT_REQUEST})
                status = broker.PipeTransport(name, broker.current_sid()).exchange(
                    'GET_RUN_GRANT_STATUS', broker.GRANT_REQUEST)
                self.assertEqual(status, {'status': 'OK', 'disk_exact': True, 'memory_exact': True,
                                         'disk_present': True, 'memory_present': True,
                                         'authorizer_grant_present': True, 'authorizer_disk_grant_present': True,
                                         'case_a_exists': False, 'case_a_same_owner': False,
                                         'case_a_revoked': False, 'historical_case_reached': False})
                reserved = broker.PipeTransport(name, broker.current_sid()).exchange(
                    'reserve', {'run': broker.GRANT_RUN, 'case_id': 'fixture'})
                self.assertEqual(reserved['status'], 'RESERVED')
            finally:
                self.stop.set()
                thread.join(4)
                self.assertFalse(thread.is_alive())

    def test_status_when_authorizer_missing_is_read_only(self):
        import secret_broker_windows as broker
        from secret_broker import Registry

        path = self.root / 'registry.sqlite3'
        Registry.initialize(path, broker.protect, '127.0.0.1')
        registry = Registry(path, broker.unprotect, self.grants)
        registry.grants.pop(self.old_run)
        before_grants = registry.grants.copy()
        before_config = hashlib.sha256(self.config.read_bytes()).digest()
        before_database = hashlib.sha256(path.read_bytes()).digest()
        before_files = {item.name for item in self.root.iterdir()}
        request = broker.GRANT_REQUEST.copy()
        self.assertEqual(broker.add_run_grant(self.root, registry, broker.GRANT_MANAGER, request, self.stop),
                         {'status': 'DENIED'})
        self.assertEqual(broker.grant_status(self.root, registry, 'S-1-5-18', request),
                         {'status': 'DENIED'})
        for changed in ({**request, 'sid': 'S-1-5-18'}, {**request, 'run': self.old_run},
                        {**request, 'extra': 'value'}, {'run': request['run']}):
            self.assertEqual(broker.grant_status(self.root, registry, broker.GRANT_MANAGER, changed),
                             {'status': 'DENIED'})
        result = broker.grant_status(self.root, registry, broker.GRANT_MANAGER, request)
        self.assertEqual(result, {'status': 'OK', 'disk_exact': False, 'memory_exact': False,
                                  'disk_present': False, 'memory_present': False,
                                  'authorizer_grant_present': False, 'authorizer_disk_grant_present': True,
                                  'case_a_exists': False, 'case_a_same_owner': False,
                                  'case_a_revoked': False, 'historical_case_reached': None})
        self.assertEqual(hashlib.sha256(self.config.read_bytes()).digest(), before_config)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before_database)
        self.assertEqual({item.name for item in self.root.iterdir()}, before_files)
        self.assertEqual(registry.grants, before_grants)

    def test_status_pipe_with_no_authorizer_or_other_grants(self):
        import socket
        import secret_broker_windows as broker
        from pywintypes import error as Win32Error
        from win32pipe import WaitNamedPipe

        with socket.create_server(('127.0.0.1', 0)) as listener:
            port = listener.getsockname()[1]
        self.config.write_text(json.dumps(dict(host='127.0.0.1', port=port,
                                               server_name='127.0.0.1', grants={})), encoding='utf-8')
        broker.initialize(self.root)
        name = r'\\.\pipe\OmniCommerceWS01SecretBroker.test.' + uuid4().hex
        command = ('import sys,threading; from pathlib import Path; from secret_broker_windows import serve; '
                   'serve(Path(sys.argv[1]), threading.Event(), pipe_name=sys.argv[2])')
        with subprocess.Popen([sys.executable, '-B', '-c', command, str(self.root), name],
                              cwd=Path(__file__).resolve().parent,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
            try:
                for _ in range(100):
                    try:
                        WaitNamedPipe(name, 50)
                        break
                    except Win32Error:
                        self.assertIsNone(child.poll())
                        time.sleep(.025)
                else:
                    self.fail('isolated Broker did not start')
                pipe = broker.PipeTransport(name, broker.current_sid())
                self.assertEqual(pipe.exchange('ADD_RUN_GRANT', broker.GRANT_REQUEST), {'status': 'DENIED'})
                result = pipe.exchange('GET_RUN_GRANT_STATUS', broker.GRANT_REQUEST)
                self.assertEqual(result['status'], 'OK')
                self.assertFalse(result['authorizer_grant_present'])
                self.assertFalse(result['authorizer_disk_grant_present'])
            finally:
                child.terminate()
                child.wait(5)

    def test_client_requires_exact_success(self):
        import add_run_grant
        from secret_broker_windows import GRANT_REQUEST

        with patch.object(add_run_grant.PipeTransport, 'exchange',
                          return_value={'status': 'GRANTED', **GRANT_REQUEST}) as exchange:
            self.assertEqual(add_run_grant.main(), 0)
            exchange.assert_called_once_with('ADD_RUN_GRANT', GRANT_REQUEST)
        with patch.object(add_run_grant.PipeTransport, 'exchange', return_value={'status': 'DENIED'}):
            self.assertEqual(add_run_grant.main(), 1)
        status = {'status': 'OK', 'disk_exact': False, 'memory_exact': False,
                  'disk_present': False, 'memory_present': False,
                  'authorizer_grant_present': False, 'authorizer_disk_grant_present': True,
                  'case_a_exists': False, 'case_a_same_owner': False,
                  'case_a_revoked': False, 'historical_case_reached': None}
        with patch.object(add_run_grant.PipeTransport, 'exchange', return_value=status):
            self.assertEqual(add_run_grant.status(), 0)
        with patch.object(add_run_grant.PipeTransport, 'exchange',
                          return_value={**status, 'authorizer_grant_present': 'False'}):
            self.assertEqual(add_run_grant.status(), 1)

    def test_grant_survives_isolated_broker_process_restart(self):
        import socket
        import secret_broker_windows as broker
        from pywintypes import error as Win32Error
        from win32pipe import WaitNamedPipe

        with socket.create_server(('127.0.0.1', 0)) as listener:
            port = listener.getsockname()[1]
        config = json.loads(self.config.read_bytes())
        config['port'] = port
        self.config.write_text(json.dumps(config), encoding='utf-8')
        broker.initialize(self.root)
        name = r'\\.\pipe\OmniCommerceWS01SecretBroker.test.' + uuid4().hex
        command = ('import sys,threading; from pathlib import Path; from secret_broker_windows import serve; '
                   'stop=threading.Event(); '
                   'threading.Thread(target=lambda:(sys.stdin.buffer.read(),stop.set()),daemon=True).start(); '
                   'serve(Path(sys.argv[1]), stop, pipe_name=sys.argv[2])')
        args = [sys.executable, '-B', '-c', command, str(self.root), name]
        for step in range(2):
            with subprocess.Popen(args, cwd=Path(__file__).resolve().parent,
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as child:
                try:
                    for _ in range(100):
                        try:
                            WaitNamedPipe(name, 50)
                            break
                        except Win32Error:
                            self.assertIsNone(child.poll())
                            time.sleep(.025)
                    else:
                        self.fail('isolated Broker did not start')
                    pipe = broker.PipeTransport(name, broker.current_sid())
                    if step == 0:
                        self.assertEqual(pipe.exchange('ADD_RUN_GRANT', broker.GRANT_REQUEST)['status'], 'GRANTED')
                    else:
                        self.assertEqual(pipe.exchange('reserve',
                            {'run': broker.GRANT_RUN, 'case_id': 'restart'})['status'], 'RESERVED')
                finally:
                    child.stdin.close()
                    try:
                        child.wait(15)
                    except subprocess.TimeoutExpired:
                        child.terminate()
                        child.wait(5)
                        self.fail('isolated Broker did not stop and release its files')
                    self.assertEqual(child.returncode, 0)
