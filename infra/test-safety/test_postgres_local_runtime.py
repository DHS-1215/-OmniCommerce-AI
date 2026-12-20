import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from postgres_case import Case, Refused
import postgres_local_runtime as runtime
from postgres_local_provision import verifier


class RuntimeIdentityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.case = Case('ws01st' + '1' * 24, 'a')

    def test_password_file_rejects_missing_and_invalid(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'password'
            with self.assertRaisesRegex(Refused, 'CASE_CREDENTIAL_UNAVAILABLE'):
                runtime.read_password(path)
            path.write_bytes(b'invalid')
            with self.assertRaisesRegex(Refused, 'CASE_CREDENTIAL_INVALID'):
                runtime.read_password(path)
            path.write_bytes(b'x' * 43)
            self.assertEqual(runtime.read_password(path), 'x' * 43)

    def test_verifier_stays_stable_and_is_case_bound(self):
        other = Case(self.case.run, 'b')
        first = verifier(self.case, 'x' * 43)
        self.assertEqual(first, verifier(self.case, 'x' * 43))
        self.assertNotEqual(first, verifier(other, 'x' * 43))
        self.assertNotIn('x' * 43, first)

    async def test_declared_identity_refused_before_credential_or_connection(self):
        connect = AsyncMock()
        with patch.object(runtime, 'read_password') as password:
            cases = ((self.case.run, self.case.case_id, 'wrong', self.case.runtime),
                     (self.case.run, self.case.case_id, self.case.db, 'wrong'),
                     (self.case.run, 'b', self.case.db, self.case.runtime),
                     ('ws01st' + '2' * 24, self.case.case_id, self.case.db, self.case.runtime))
            for values in cases:
                with self.subTest(values=values), self.assertRaisesRegex(Refused, 'CASE_IDENTITY_MISMATCH'):
                    await runtime.open_case(*values, connect=connect)
            password.assert_not_called()
            connect.assert_not_awaited()

    async def test_observed_database_and_role_are_checked(self):
        connection = AsyncMock()
        connection.fetchrow.return_value = {'db': self.case.db, 'username': self.case.runtime}
        connect = AsyncMock(return_value=connection)
        with patch.object(runtime, 'read_password', return_value='x' * 43):
            self.assertIs(await runtime.open_case(self.case.run, self.case.case_id, self.case.db,
                                                 self.case.runtime, connect=connect), connection)
            connection.fetchrow.return_value = {'db': self.case.db, 'username': 'other'}
            with self.assertRaisesRegex(Refused, 'CASE_IDENTITY_MISMATCH'):
                await runtime.open_case(self.case.run, self.case.case_id, self.case.db,
                                        self.case.runtime, connect=connect)
            connection.close.assert_awaited_once()

    async def test_authentication_errors_do_not_leak_password(self):
        with patch.object(runtime, 'read_password', return_value='x' * 43):
            connect = AsyncMock(side_effect=ValueError('x' * 43))
            with self.assertRaises(Refused) as error:
                await runtime.open_case(self.case.run, self.case.case_id, self.case.db,
                                        self.case.runtime, connect=connect)
            self.assertNotIn('x' * 43, str(error.exception))
