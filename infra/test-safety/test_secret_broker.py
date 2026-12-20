"""Core and loopback integration tests. No installed service or Docker needed."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from uuid import uuid4

from postgres_case import Case, Refused
from postgres_case_credentials import ProvisionerCredentials, RuntimeCredentials, VERIFIER
from secret_broker import Registry
from secret_broker_transport import RuntimeTransport, context, serve_tls

RUN = 'ws01st' + '9' * 24
SID = 'fixture-user'


@contextmanager
def listener(registry):
    with socket.create_server(('127.0.0.1', 0)) as server:
        stop = threading.Event()
        thread = threading.Thread(target=serve_tls, args=(server, registry, stop, context(registry.tls, server=True)))
        thread.start()
        try:
            yield server.getsockname()
        finally:
            stop.set()
            thread.join(4)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / 'registry'
        # Registry tests use an injected key boundary. DPAPI is verified separately.
        Registry.initialize(self.path, bytes, '127.0.0.1')
        self.registry = Registry(self.path, bytes, {RUN: [SID]})

    def call(self, operation, case='a', actor=SID, **fields):
        return self.registry.dispatch(actor, operation, dict(run=RUN, case_id=case, **fields))

    def issue(self, case):
        identity = self.call('reserve', case)['credential_id']
        self.call('activate', case, credential_id=identity)
        return self.call('issue', case, credential_id=identity, container_id='a' * 64)

    def test_durable_concurrent_reservation_and_revocation(self):
        with ThreadPoolExecutor(4) as pool:
            ids = set(pool.map(lambda _: self.call('reserve')['credential_id'], range(8)))
        self.assertEqual(len(ids), 1)
        identity = ids.pop()
        self.assertEqual(self.call('reserve', actor='other'), {'status': 'DENIED'})
        self.registry = Registry(self.path, bytes, {RUN: [SID]})
        self.assertEqual(self.call('reserve')['credential_id'], identity)
        self.assertEqual(self.call('revoke', credential_id=identity)['status'], 'REVOKED')
        self.registry = Registry(self.path, bytes, {RUN: [SID]})
        self.assertEqual(self.call('reserve'), {'status': 'DENIED'})
        self.assertEqual(self.call('revoke', credential_id=identity)['credential_id'], identity)

    def test_corrupt_ciphertext_and_missing_key_fail_closed(self):
        cred = self.call('reserve')['credential_id']
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cases SET material=zeroblob(32)")
        with self.assertRaises(Exception) as failure:
            self.call('verifier', credential_id=cred)
        self.assertEqual(type(failure.exception).__name__, 'InvalidTag')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM meta WHERE name='key'")
        with self.assertRaises(KeyError):
            Registry(self.path, bytes, {RUN: [SID]})

    def test_isolated_sqlite_backup_includes_committed_wal_tombstones(self):
        original = self.path.stat()
        material = self.issue('a')
        copy_path = self.directory / 'isolated.sqlite3'
        with closing(sqlite3.connect(self.path)) as reader, closing(
            sqlite3.connect(self.path)
        ) as source, closing(sqlite3.connect(copy_path)) as destination:
            self.assertEqual(reader.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
            reader.execute('BEGIN')
            self.assertEqual(reader.execute('SELECT state FROM cases').fetchone(), ('ACTIVE',))
            self.call('revoke', credential_id=material['credential_id'])
            self.assertGreater(self.path.with_name(self.path.name + '-wal').stat().st_size, 0)
            source.backup(destination)
            self.assertEqual(destination.execute('PRAGMA integrity_check').fetchone(), ('ok',))
            self.assertEqual(destination.execute('SELECT state,material FROM cases').fetchone(), ('REVOKED', None))
            self.assertEqual(destination.execute('SELECT generation,revoked FROM certs').fetchone(), (1, 1))
        self.assertTrue(original.st_ino == self.path.stat().st_ino)
        self.assertFalse(copy_path.samefile(self.path))

    def test_real_mtls_a_b_peer_binding_and_rotation(self):
        a, b = self.issue('a'), self.issue('b')
        with listener(self.registry) as endpoint:
            runtime = RuntimeCredentials(RuntimeTransport(endpoint, '127.0.0.1', a))
            password = asyncio.run(runtime.password(Case(RUN, 'a'), a['credential_id']))
            b_client = RuntimeCredentials(RuntimeTransport(endpoint, '127.0.0.1', b))
            self.assertNotEqual(password, asyncio.run(b_client.password(Case(RUN, 'b'), b['credential_id'])))
            with self.assertRaisesRegex(Refused, 'CASE_BROKER_BINDING_MISMATCH'):
                asyncio.run(runtime.password(Case(RUN, 'b'), b['credential_id']))
            with self.assertRaises(Refused):
                bad = RuntimeCredentials(RuntimeTransport(endpoint, 'wrong.invalid', a))
                asyncio.run(bad.password(Case(RUN, 'a'), a['credential_id']))
            next_a = self.issue('a')
            self.assertGreater(next_a['generation'], a['generation'])
            with self.assertRaises(Refused):
                asyncio.run(runtime.password(Case(RUN, 'a'), a['credential_id']))
            self.call('revoke', credential_id=next_a['credential_id'])
            with self.assertRaises(Refused):
                client = RuntimeCredentials(RuntimeTransport(endpoint, '127.0.0.1', next_a))
                asyncio.run(client.password(Case(RUN, 'a'), a['credential_id']))
        self.assertNotIn(password.encode(), self.path.read_bytes())
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE outcome='DENIED'").fetchone()[0], 2)

    def test_unauthorized_fields_are_rejected_and_not_audited_as_values(self):
        response = self.registry.dispatch(SID, 'reserve', dict(run=RUN, case_id='a', sid='secret-marker'))
        self.assertEqual(response, {'status': 'DENIED'})
        self.assertNotIn(b'secret-marker', self.path.read_bytes())


@unittest.skipUnless(sys.platform == 'win32', 'Windows DPAPI and pipe APIs required')
class WindowsBrokerTests(unittest.TestCase):
    def test_host_process_restarts_and_refuses_replaced_registry(self):
        from run_inputs import state_acl
        from secret_broker_windows import PipeTransport, current_sid, initialize
        from test_state_acl import everyone_restricted_token, open_access
        from pywintypes import error as Win32Error
        from win32pipe import WaitNamedPipe

        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace).resolve() / 'private'
            state_acl(root, create=True)
            with socket.create_server(('127.0.0.1', 0)) as listener:
                port = listener.getsockname()[1]
            sid = current_sid()
            (root / 'broker.json').write_text(json.dumps(dict(
                host='127.0.0.1', port=port, server_name='127.0.0.1', grants={RUN: [sid]})), encoding='utf-8')
            initialize(root)
            with self.assertRaises(Exception):
                initialize(root)
            path = root / 'registry.sqlite3'
            with everyone_restricted_token(), self.assertRaises(OSError) as failure:
                open_access(path, 2)
            self.assertEqual(failure.exception.winerror, 5)
            name = r'\\.\pipe\OmniCommerceWS01SecretBroker.test.' + uuid4().hex
            import sysconfig
            command = ('import sys,site,threading; site.addsitedir(sys.argv[3]); '
                       'from pathlib import Path; from secret_broker_windows import serve; '
                       'serve(Path(sys.argv[1]), threading.Event(), pipe_name=sys.argv[2])')
            # Terminate the actual interpreter, not the venv launcher that may spawn it.
            args = [sys._base_executable, '-B', '-c', command, str(root), name,
                    sysconfig.get_paths()['purelib']]
            transport = PipeTransport(name, sid)
            for step in range(2):
                with subprocess.Popen(args, cwd=Path(__file__).resolve().parent,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as broker:
                    try:
                        import time
                        for _ in range(80):
                            try:
                                WaitNamedPipe(name, 50)
                                break
                            except Win32Error:
                                self.assertIsNone(broker.poll())
                                time.sleep(.025)
                        else:
                            self.fail('temporary Broker did not open the pipe')
                        response = transport.exchange('reserve', dict(run=RUN, case_id='restart'))
                        if step == 0:
                            original = response['credential_id']
                        self.assertEqual(response['credential_id'], original)
                        with self.assertRaises(Exception):
                            PipeTransport(name, 'S-1-5-18').exchange('reserve', dict(run=RUN, case_id='restart'))
                        with everyone_restricted_token(), self.assertRaises(Exception) as denied:
                            transport.exchange('reserve', dict(run=RUN, case_id='restart'))
                        self.assertEqual(denied.exception.winerror, 5)
                    finally:
                        broker.terminate()
                        broker.wait(5)
            replacement = root / 'replacement.sqlite3'
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
            refused = subprocess.run(args, cwd=Path(__file__).resolve().parent,
                                     capture_output=True, timeout=5)
            self.assertNotEqual(refused.returncode, 0)
            self.assertTrue(b'BROKER_DENIED' in refused.stderr)
            self.assertNotIn(original.encode(), refused.stdout + refused.stderr)

    def test_real_dpapi_private_registry_and_named_pipe(self):
        from run_inputs import state_acl
        from secret_broker_windows import (PipeTransport, current_sid, handle, pipe_listener, protect,
                                           serve_pipe, unprotect)

        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace).resolve() / 'private'
            state_acl(root, create=True)
            path = root / 'registry.sqlite3'
            Registry.initialize(path, protect, '127.0.0.1')
            state_acl(root, path)
            sid = current_sid()
            registry = Registry(path, unprotect, {RUN: [sid]})
            name = r'\\.\pipe\OmniCommerceWS01SecretBroker.test.' + uuid4().hex
            stop = threading.Event()
            with handle(pipe_listener(name, sid, {sid})) as pipe:
                thread = threading.Thread(target=serve_pipe, args=(pipe, registry, stop))
                thread.start()
                try:
                    async def check_pair():
                        transport = PipeTransport(name, sid)
                        adapter = ProvisionerCredentials(transport)
                        case = Case(RUN, 'native')
                        response = await transport('reserve', {'run': case.run, 'case_id': case.case_id})
                        identity = response['credential_id']
                        self.assertEqual(await adapter.reserve(case), identity)
                        verifier = await adapter.verifier(case, identity)
                        self.assertRegex(verifier, VERIFIER)
                        with self.assertRaises(Refused):
                            await adapter.reserve(Case('ws01st' + '0' * 24, 'native'))
                        return identity, verifier
                    identity, verifier = asyncio.run(check_pair())
                finally:
                    stop.set()
                    thread.join(4)
            restored = Registry(path, unprotect, {RUN: [sid]})
            self.assertEqual(restored.dispatch(sid, 'verifier',
                dict(run=RUN, case_id='native', credential_id=identity))['verifier'], verifier)
            self.assertNotIn(verifier.encode(), path.read_bytes())

    def test_dpapi_decrypts_after_fresh_process_and_refuses_corrupt_envelope(self):
        from run_inputs import state_acl
        from secret_broker_windows import current_sid, protect

        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace).resolve() / 'private'
            state_acl(root, create=True)
            path = root / 'registry.sqlite3'
            Registry.initialize(path, protect, '127.0.0.1')
            code = ('from pathlib import Path; import sys; from secret_broker import Registry; '
                    'from secret_broker_windows import unprotect; Registry(Path(sys.argv[1]), unprotect, {})')
            arguments = [sys.executable, '-B', '-c', code, str(path)]
            child_cwd = Path(__file__).resolve().parent
            self.assertEqual(subprocess.run(arguments, cwd=child_cwd, capture_output=True, timeout=10).returncode, 0)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE meta SET value=zeroblob(32) WHERE name='key'")
            failed = subprocess.run(arguments, cwd=child_cwd, capture_output=True, timeout=10)
            self.assertNotEqual(failed.returncode, 0)
            self.assertNotIn(current_sid().encode(), failed.stdout)
