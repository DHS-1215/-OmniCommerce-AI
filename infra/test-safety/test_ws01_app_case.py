"""Isolated tests for the application's opt-in WS-01 connection boundary."""
import sys
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app.db.ws01_case import CaseConnectionError, CaseIdentity, connect_case, read_case_password
from postgres_case import Case


class ApplicationCaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.run = 'ws01st' + '1' * 24
        self.expected = Case(self.run, 'a')
        self.variables = {'WS01_CASE_RUN': self.run, 'WS01_CASE_ID': 'a',
                          'WS01_CASE_DATABASE_OID': '123', 'WS01_CASE_ROLE_OID': '456'}
        self.identity = CaseIdentity.from_environment(self.variables)

    def test_names_match_provisioner_and_no_mode_is_opted_in(self):
        self.assertEqual((self.identity.database, self.identity.role),
                         (self.expected.db, self.expected.runtime))
        self.assertIsNone(CaseIdentity.from_environment({}))

    def test_application_session_selects_case_engine_and_rejects_partial_mode(self):
        code = ('import sys;sys.path.insert(0,sys.argv[1]);import app.db.session as s;'
                'assert s.case_identity is not None;assert s.engine.url.password is None;'
                'assert s.engine.url.database is None')
        env = os.environ.copy()
        env.update(self.variables)
        env['WS01_TEST_RUN_ID'] = self.run
        backend = str(Path(__file__).resolve().parents[2] / 'backend')
        good = subprocess.run([sys.executable, '-B', '-c', code, backend], env=env,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(good.returncode, 0, good.stderr)
        del env['WS01_CASE_ROLE_OID']
        bad = subprocess.run([sys.executable, '-B', '-c', code, backend], env=env,
                             capture_output=True, text=True, timeout=30)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn('WS01_CASE_IDENTITY_INVALID', bad.stderr)

    def test_partial_and_invalid_identity_fails_closed(self):
        for overrides in ({'WS01_CASE_RUN': ''}, {'WS01_CASE_ID': '../a'},
                          {'WS01_CASE_DATABASE_OID': '0'}, {'WS01_CASE_ROLE_OID': '4294967296'}):
            with self.subTest(overrides=overrides), self.assertRaises(CaseConnectionError):
                CaseIdentity.from_environment(dict(self.variables, **overrides))
        with self.assertRaises(CaseConnectionError):
            CaseIdentity.from_environment({'WS01_CASE_RUN': self.run})
        with self.assertRaises(CaseConnectionError):
            CaseIdentity.from_environment({'WS01_TEST_RUN_ID': self.run})
        with self.assertRaises(CaseConnectionError):
            CaseIdentity.from_environment(dict(self.variables, WS01_TEST_RUN_ID='ws01st' + '2' * 24))

    async def test_actual_database_role_and_oids_must_all_match(self):
        with tempfile.TemporaryDirectory() as temporary:
            password = Path(temporary) / 'password'
            password.write_bytes(b'x' * 43)
            row = {'db': self.identity.database, 'role': self.identity.role, 'db_oid': 123, 'role_oid': 456}
            for field in row:
                with self.subTest(field=field):
                    conn = AsyncMock()
                    altered = dict(row)
                    altered[field] = 1 if field.endswith('_oid') else 'other'
                    conn.fetchrow.return_value = altered
                    with self.assertRaisesRegex(CaseConnectionError, 'IDENTITY_MISMATCH'):
                        await connect_case(self.identity, connect=AsyncMock(return_value=conn), password_path=password)
                    conn.close.assert_awaited_once()
            conn = AsyncMock()
            conn.fetchrow.return_value = row
            self.assertIs(await connect_case(self.identity, connect=AsyncMock(return_value=conn),
                                             password_path=password), conn)

    async def test_missing_credential_and_connection_failure_never_leak_password(self):
        with tempfile.TemporaryDirectory() as temporary:
            password = Path(temporary) / 'password'
            with self.assertRaisesRegex(CaseConnectionError, 'CREDENTIAL_UNAVAILABLE'):
                read_case_password(password)
            password.write_bytes(b'x' * 43)
            with self.assertRaises(CaseConnectionError) as failure:
                await connect_case(self.identity, connect=AsyncMock(side_effect=ValueError('x' * 43)),
                                   password_path=password)
            self.assertNotIn('x' * 43, str(failure.exception))
