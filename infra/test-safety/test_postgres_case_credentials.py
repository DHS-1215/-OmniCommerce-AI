"""Broker contract tests with synthetic credentials and authenticated test peers."""
import asyncio
import secrets
import traceback
import unittest

from postgres_case import Case, Refused
from postgres_case_credentials import ProvisionerCredentials, RuntimeCredentials
from test_postgres_case import RUN, fixture_credential


class FixtureBroker:
    """Test double only. No production identity, storage, or IPC claims."""
    def __init__(self, run):
        self.run = run
        self.records = {}
        self.events = []
        self.lose_reply = None

    async def admin(self, operation, body):
        case = Case(body['run'], body['case_id'])
        if case.run != self.run:
            raise PermissionError()
        if operation == 'reserve' and case not in self.records:
            password, verifier = fixture_credential()
            self.records[case] = dict(run=case.run, case_id=case.case_id, status='RESERVED',
                                      credential_id=secrets.token_hex(16), password=password, verifier=verifier)
        row = self.records[case]
        if operation != 'reserve' and body['credential_id'] != row['credential_id']:
            raise PermissionError()
        if operation == 'activate' and row['status'] != 'REVOKED':
            row['status'] = 'ACTIVE'
        if operation == 'revoke':
            self.events.append((operation, case, row['credential_id']))
            row['status'] = 'REVOKED'
            row.pop('verifier', None)
            row.pop('password', None)
        result = self.public(row)
        if operation == 'verifier' and row['status'] != 'REVOKED':
            result['verifier'] = row['verifier']
        if self.lose_reply == operation:
            self.lose_reply = None
            raise ConnectionError()
        return result

    def runtime(self, case):
        async def peer(operation, body):
            if operation != 'password' or body:
                raise PermissionError()
            row = self.records[case]
            material = {'password': row['password']} if row['status'] == 'ACTIVE' else {}
            return self.public(row) | material
        return RuntimeCredentials(peer)

    @staticmethod
    def public(row):
        return {key: row[key] for key in ('run', 'case_id', 'status', 'credential_id')}


class BrokerAdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.broker = FixtureBroker(RUN)
        self.admin = ProvisionerCredentials(self.broker.admin)
        self.a, self.b = Case(RUN, 'a'), Case(RUN, 'b')

    async def test_matching_runtime_delivery_and_cross_case_refusal(self):
        a, b = await self.admin.reserve(self.a), await self.admin.reserve(self.b)
        self.assertNotEqual(a, b)
        with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
            await self.broker.runtime(self.a).password(self.a, a)
        values = []
        for case, own, other_case, other in ((self.a, a, self.b, b), (self.b, b, self.a, a)):
            client = self.broker.runtime(case)
            await self.admin.activate(case, own)
            password = await client.password(case, own)
            values.append(password)
            self.assertEqual(await client.password(case, own), password)
            self.assertNotEqual(password, await self.admin.verifier(case, own))
            with self.assertRaisesRegex(Refused, 'CASE_BROKER_BINDING_MISMATCH'):
                await client.password(other_case, other)
        self.assertNotEqual(*values)

    async def test_concurrent_issuance_and_lost_revoke_reply(self):
        ids = await asyncio.gather(*(self.admin.reserve(self.a) for _ in range(8)))
        self.assertEqual(len(set(ids)), 1)
        credential_id = ids[0]
        await self.admin.activate(self.a, credential_id)
        self.broker.lose_reply = 'revoke'
        with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
            await self.admin.revoke(self.a, credential_id)
        await self.admin.revoke(self.a, credential_id)
        for operation in (self.admin.reserve(self.a), self.admin.activate(self.a, credential_id),
                          self.admin.verifier(self.a, credential_id),
                          self.broker.runtime(self.a).password(self.a, credential_id)):
            with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
                await operation
        self.assertEqual({event[2] for event in self.broker.events}, {credential_id})

    async def test_missing_wrong_run_or_wrong_returned_identity_fail_closed(self):
        credential_id = await self.admin.reserve(self.a)
        with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
            await self.admin.verifier(self.b, credential_id)
        with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
            await self.admin.reserve(Case('ws01st' + '2' * 24, 'a'))
        self.broker.records[self.a]['case_id'] = 'forged'
        with self.assertRaisesRegex(Refused, 'CASE_BROKER_BINDING_MISMATCH'):
            await self.admin.verifier(self.a, credential_id)

    async def test_transport_errors_are_redacted_even_in_traceback(self):
        material = 'isolated-test-secret-should-not-be-reported'

        async def broken(operation, payload):
            raise ValueError(material)

        try:
            await ProvisionerCredentials(broken).reserve(self.a)
        except Refused as error:
            self.assertIsNone(error.__context__)
            self.assertNotIn(material, ''.join(traceback.format_exception(error)))
        else:
            self.fail('transport failure accepted')
