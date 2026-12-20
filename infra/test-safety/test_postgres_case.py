"""Case lifecycle checks, with opt-in tests against an isolated PG16 Unix socket."""
import asyncio
import base64
from dataclasses import replace
import hashlib
import hmac
import json
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import stat
import unittest
from unittest.mock import AsyncMock, patch

import asyncpg

from postgres_case import ADMIN, CONTROL, Binding, Case, PostgresCases, Refused

RUN = 'ws01st' + '1' * 24
SOCKET = os.environ.get('WS01_POSTGRES_CASE_TEST_SOCKET', '')


def fixture_credential():
    """Generate a PostgreSQL SCRAM verifier and its matching ephemeral password."""
    password = secrets.token_urlsafe(32)
    salt = secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 4096)
    stored = hashlib.sha256(hmac.digest(salted, b'Client Key', 'sha256')).digest()
    server = hmac.digest(salted, b'Server Key', 'sha256')
    encode = lambda data: base64.b64encode(data).decode('ascii')
    return password, f'SCRAM-SHA-256$4096:{encode(salt)}${encode(stored)}:{encode(server)}'


def interrupt_worker(binding, case_id, verifier, checkpoint):
    async def connect(database):
        return await asyncpg.connect(host=SOCKET, port=55432, database=database, user=ADMIN, timeout=5)

    async def supply(case):
        return verifier

    class Interrupted(PostgresCases):
        async def step(self, conn, case, old, stage, **oids):
            if stage == checkpoint:
                os._exit(17)
            return await super().step(conn, case, old, stage, **oids)

    service = Interrupted(binding, connect, supply)
    asyncio.run(service.provision(case_id) if checkpoint == 'DATABASE_CREATED' else service.cleanup(case_id))


class CaseContractTests(unittest.IsolatedAsyncioTestCase):
    def test_names_are_distinct_valid_bound_identifiers(self):
        a, b = Case(RUN, 'a'), Case(RUN, 'b')
        other = Case('ws01st' + '2' * 24, 'a')
        names = {value for case in (a, b, other) for value in (case.db, case.owner, case.runtime)}
        self.assertEqual(len(names), 9)
        self.assertTrue(all(re.fullmatch('[a-z_0-9]{1,63}', name) for name in names))
        with self.assertRaisesRegex(Refused, 'CASE_ID_INVALID'):
            Case(RUN, 'a"; DROP DATABASE postgres')

    async def test_missing_or_invalid_credential_fails_before_connecting(self):
        conn = AsyncMock()
        for provider, code in ((None, 'CASE_CREDENTIAL_PROVIDER_UNAVAILABLE'),
                               (AsyncMock(return_value=None), 'CASE_CREDENTIAL_UNAVAILABLE'),
                               (AsyncMock(return_value='synthetic-password'), 'CASE_CREDENTIAL_UNAVAILABLE')):
            with self.subTest(code=code), self.assertRaisesRegex(Refused, code):
                await PostgresCases(Binding(RUN, '123', 1), conn, provider).provision('a')
        conn.assert_not_awaited()


@unittest.skipUnless(SOCKET, 'opt-in disposable PostgreSQL 16 socket required')
class NativePostgresCaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        path = Path(SOCKET)
        self.assertRegex(str(path), r'^/tmp/ws01-pg16-[a-zA-Z0-9]+/socket$')
        for directory in (path, path.parent):
            info = directory.lstat()
            self.assertTrue(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid())
            self.assertEqual(info.st_mode & 0o777, 0o700)
        conn = await self.connect(CONTROL)
        try:
            self.assertEqual(await conn.fetchval('SHOW data_directory'), str(path.parent / 'data'))
            self.assertEqual(await conn.fetchval('SHOW listen_addresses'), '')
            identity = await conn.fetchrow("""
                SELECT system_identifier::text AS system, oid::bigint
                  FROM pg_control_system(), pg_database WHERE datname=current_database()
            """)
        finally:
            await conn.close()
        self.binding = Binding(RUN, identity['system'], identity['oid'])
        self.credentials = {}
        self.ops = PostgresCases(self.binding, self.connect, self.verifier)
        await self.ops.initialize()
        self.prefix = 'test_' + secrets.token_hex(5)

    async def connect(self, database, user=ADMIN, password=None):
        return await asyncpg.connect(host=SOCKET, port=55432, database=database, user=user,
                                     password=password, timeout=5)

    async def verifier(self, case):
        if case not in self.credentials:
            self.credentials[case] = fixture_credential()
        return self.credentials[case][1]

    def case(self, suffix):
        return Case(RUN, self.prefix + suffix)

    async def create(self, case):
        return await self.ops.provision(case.case_id)

    async def cleanup(self, case):
        return await self.ops.cleanup(case.case_id)

    async def runtime(self, case, database=None, password=None):
        return await self.connect(database or case.db, case.runtime,
                                  self.credentials[case][0] if password is None else password)

    async def sqlstate(self, state, operation):
        with self.assertRaises(asyncpg.PostgresError) as failure:
            await operation
        self.assertEqual(failure.exception.sqlstate, state)

    async def make_table(self, case, value):
        conn = await self.connect(case.db)
        try:
            await conn.execute(f'SET ROLE {case.owner}; '
                               'CREATE TABLE app.evidence(id bigserial PRIMARY KEY, value text NOT NULL)')
            await conn.execute('INSERT INTO app.evidence(value) VALUES($1)', value)
        finally:
            await conn.close()

    async def test_real_runtime_matrix_and_cross_case_denials(self):
        a, b = self.case('a'), self.case('b')
        first, second = await self.create(a), await self.create(b)
        self.assertNotEqual(first['database_oid'], second['database_oid'])
        self.assertNotEqual(first['runtime_oid'], second['runtime_oid'])
        for case, other in ((a, b), (b, a)):
            await self.make_table(case, case.case_id)
            client = await self.runtime(case)
            try:
                self.assertEqual(await client.fetchval('SELECT value FROM evidence'), case.case_id)
                self.assertEqual(await client.fetchval("INSERT INTO evidence(value) VALUES ('second') RETURNING id"), 2)
                self.assertEqual(await client.fetchval('SELECT count(*) FROM evidence'), 2)
                row = await client.fetchrow("""
                    SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,rolinherit
                      FROM pg_roles WHERE rolname=current_user
                """)
                self.assertFalse(any(row.values()))
                self.assertFalse(await client.fetchval("""
                    SELECT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles
                                                                           WHERE rolname=current_user))
                """))
                for sql in ('CREATE ROLE ws01_unauthorized_fixture', 'CREATE DATABASE ws01_unauthorized_fixture',
                            f'ALTER DATABASE {case.db} OWNER TO {case.runtime}',
                            f'ALTER SCHEMA app OWNER TO {other.runtime}',
                            'CREATE TABLE app.unauthorized(id int)', 'TRUNCATE app.evidence',
                            'CREATE TEMP TABLE unauthorized(id int)'):
                    with self.subTest(sql=sql):
                        await self.sqlstate('42501', client.execute(sql))
                notices = []
                client.add_log_listener(lambda connection, notice: notices.append(notice.sqlstate))
                await client.execute(f'GRANT USAGE ON SCHEMA app TO {other.runtime}')
                self.assertIn('01007', notices)
                self.assertFalse(await client.fetchval("SELECT has_schema_privilege($1,'app','USAGE')", other.runtime))
                await self.sqlstate('0A000', client.fetchval(f'SELECT value FROM {other.db}.app.evidence'))
            finally:
                await client.close()
            await self.sqlstate('42501', self.runtime(case, other.db))
            await self.sqlstate('42501', self.runtime(case, CONTROL))
            await self.sqlstate('28P01', self.runtime(case, password='wrong-fixture-password'))
            self.assertEqual(await self.create(case), first if case == a else second)
        for case in (a, b):
            finished = await self.cleanup(case)
            self.assertEqual(finished['state'], 'CLEANUP_COMPLETED')
            self.assertEqual(await self.cleanup(case), finished)

    async def test_linux_runtime_uses_mtls_password_in_real_postgres(self):
        import tempfile

        from postgres_case_credentials import ProvisionerCredentials
        from postgres_case_runtime import verify_database
        from secret_broker import Registry, encoded
        from test_secret_broker import listener

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'registry'
            Registry.initialize(path, bytes, '127.0.0.1')
            broker = Registry(path, bytes, {RUN: ['fixture-user']})

            async def provisioner(operation, body):
                return broker.dispatch('fixture-user', operation, body)

            ops = PostgresCases(self.binding, self.connect, credentials=ProvisionerCredentials(provisioner))
            a, b = self.case('runtime-a'), self.case('runtime-b')
            await ops.provision(a.case_id)
            try:
                await ops.provision(b.case_id)
                try:
                    reserved = await provisioner('reserve', dict(run=RUN, case_id=a.case_id))
                    fields = dict(run=RUN, case_id=a.case_id, credential_id=reserved['credential_id'],
                                  container_id='a' * 64)
                    issued = await provisioner('issue', fields)
                    payload = dict(fields, **{k: issued[k] for k in ('certificate', 'private_key', 'trust')})
                    connect = asyncpg.connect

                    async def use_private_socket(**kwargs):
                        self.assertEqual((kwargs['host'], kwargs['port']), ('postgres', 5432))
                        return await connect(**dict(kwargs, host=SOCKET, port=55432))

                    with listener(broker) as endpoint, patch('postgres_case_runtime.BROKER', endpoint), patch(
                        'postgres_case_runtime.asyncpg.connect', side_effect=use_private_socket
                    ) as actual:
                        await verify_database(encoded(payload) + b'\n')
                        with self.assertRaisesRegex(Refused, 'CASE_BROKER_BINDING_MISMATCH'):
                            await verify_database(encoded(dict(payload, case_id=b.case_id)) + b'\n')
                        await provisioner('revoke_identity', dict(
                            run=RUN, case_id=a.case_id, credential_id=reserved['credential_id'],
                            fingerprint=issued['fingerprint']))
                        with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
                            await verify_database(encoded(payload) + b'\n')
                        actual.assert_awaited_once()
                finally:
                    await ops.cleanup(b.case_id)
            finally:
                await ops.cleanup(a.case_id)

    async def test_interrupted_provisioning_reopens_exact_case(self):
        for checkpoint, after in (('ROLES_CREATED', True), ('DATABASE_CREATED', False),
                                  ('PERMISSIONS_APPLIED', False)):
            case = self.case(checkpoint.lower())
            step = self.ops.step

            async def interrupt(conn, identity, old, new, **oids):
                if new == checkpoint and not after:
                    raise RuntimeError('interrupted')
                result = await step(conn, identity, old, new, **oids)
                if new == checkpoint and after:
                    raise RuntimeError('interrupted')
                return result

            with self.subTest(checkpoint=checkpoint):
                if after:
                    # Fail after the role transaction is committed, on the next read.
                    check = self.ops.database

                    async def read_after_roles(conn, identity):
                        row = await self.ops.row(conn, identity)
                        if row is not None and row['state'] == checkpoint:
                            raise RuntimeError('interrupted')
                        return await check(conn, identity)

                    failure = patch.object(self.ops, 'database', side_effect=read_after_roles)
                else:
                    failure = patch.object(self.ops, 'step', side_effect=interrupt)
                with failure, self.assertRaisesRegex(RuntimeError, 'interrupted'):
                    await self.create(case)
                record = await self.create(case)
                self.assertEqual(record['state'], 'CASE_READY')
                self.assertEqual(await self.create(case), record)
                await self.cleanup(case)

    async def test_concurrent_lifecycle_and_cleanup_after_drop_interruption(self):
        case = self.case('race')
        one, two = await asyncio.gather(self.create(case), self.create(case))
        self.assertEqual(one, two)
        step = self.ops.step

        async def interrupt(conn, identity, old, new, **oids):
            if new == 'ROLE_CLEANUP':
                self.assertIsNone(await self.ops.database(conn, identity))
                raise RuntimeError('interrupted after database drop')
            return await step(conn, identity, old, new, **oids)

        with patch.object(self.ops, 'step', side_effect=interrupt), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            await self.cleanup(case)
        a, b = await asyncio.gather(self.cleanup(case), self.cleanup(case))
        self.assertEqual(a, b)
        self.assertEqual(a['state'], 'CLEANUP_COMPLETED')

    async def test_independent_process_exits_after_create_and_drop(self):
        case = self.case('process')
        verifier = await self.verifier(case)
        for point in ('DATABASE_CREATED', 'ROLE_CLEANUP'):
            child = multiprocessing.get_context('spawn').Process(
                target=interrupt_worker, args=(self.binding, case.case_id, verifier, point))
            child.start()
            try:
                await asyncio.to_thread(child.join, 15)
                self.assertEqual(child.exitcode, 17)
            finally:
                if child.is_alive():
                    child.terminate()
                    await asyncio.to_thread(child.join, 5)
                child.close()
            conn = await self.connect(CONTROL)
            try:
                row = await self.ops.row(conn, case)
                database = await self.ops.database(conn, case)
            finally:
                await conn.close()
            if point == 'DATABASE_CREATED':
                self.assertEqual(row['state'], 'ROLES_CREATED')
                self.assertFalse(database['datallowconn'])
                self.assertEqual((await self.create(case))['database_oid'], database['oid'])
            else:
                self.assertEqual(row['state'], 'DATABASE_CLEANUP')
                self.assertIsNone(database)
                self.assertEqual((await self.cleanup(case))['state'], 'CLEANUP_COMPLETED')

    async def test_unregistered_database_role_and_wrong_cluster_are_refused(self):
        case = self.case('foreign')
        conn = await self.connect(CONTROL)
        try:
            await conn.execute(f'CREATE DATABASE {case.db} ALLOW_CONNECTIONS false')
            with self.assertRaisesRegex(Refused, 'CASE_RESOURCE_UNREGISTERED'):
                await self.create(case)
            await conn.execute(f'DROP DATABASE {case.db}')
            await conn.execute(f'CREATE ROLE {case.runtime} NOLOGIN')
            with self.assertRaisesRegex(Refused, 'CASE_RESOURCE_UNREGISTERED'):
                await self.create(case)
            await conn.execute(f'DROP ROLE {case.runtime}')
        finally:
            await conn.close()
        invalid = PostgresCases(replace(self.binding, system_id='1'), self.connect, self.verifier)
        with self.assertRaisesRegex(Refused, 'CLUSTER_IDENTITY_MISMATCH'):
            await invalid.provision(case.case_id)

    async def test_sessions_and_role_membership_drift_refused(self):
        case = self.case('sessions')
        await self.create(case)
        admin = await self.connect(case.db)
        client = await self.runtime(case)
        try:
            with self.assertRaisesRegex(Refused, 'CASE_SESSIONS_UNKNOWN'):
                await self.cleanup(case)
        finally:
            await admin.close()
        try:
            with self.assertRaisesRegex(Refused, 'CASE_SESSIONS_ACTIVE'):
                await self.cleanup(case)
            # Closing admission does not invalidate an established PostgreSQL
            # session. Cleanup must wait for this verified client to drain.
            self.assertEqual(await client.fetchval('SELECT 1'), 1)
            with self.assertRaises(asyncpg.PostgresError) as refused:
                await self.runtime(case)
            self.assertIn(refused.exception.sqlstate, ('28000', '55000'))
            control = await self.connect(CONTROL)
            try:
                self.assertFalse(await control.fetchval(
                    'SELECT datallowconn FROM pg_database WHERE datname=$1', case.db))
                self.assertFalse(await control.fetchval(
                    'SELECT rolcanlogin FROM pg_roles WHERE rolname=$1', case.runtime))
            finally:
                await control.close()
        finally:
            await client.close()
        finished = await self.cleanup(case)
        audit = json.loads(finished['history'])
        self.assertEqual([entry['cleanup_refused'] for entry in audit if 'cleanup_refused' in entry],
                         ['CASE_SESSIONS_UNKNOWN', 'CASE_SESSIONS_ACTIVE'])
        case = self.case('membership')
        await self.create(case)
        conn = await self.connect(CONTROL)
        try:
            await conn.execute(f'GRANT {case.owner} TO {case.runtime}')
            with self.assertRaisesRegex(Refused, 'CASE_ROLE_MISMATCH'):
                await self.create(case)
            await conn.execute(f'REVOKE {case.owner} FROM {case.runtime}')
        finally:
            await conn.close()
        await self.cleanup(case)

    async def test_acl_and_dependency_drift_fail_closed(self):
        case = self.case('drift')
        record = await self.create(case)
        conn = await self.connect(CONTROL)
        try:
            await conn.execute(f'GRANT CONNECT ON DATABASE {case.db} TO PUBLIC')
            with self.assertRaisesRegex(Refused, 'CASE_DATABASE_ACL_MISMATCH'):
                await self.create(case)
            await conn.execute(f'REVOKE CONNECT ON DATABASE {case.db} FROM PUBLIC')
            self.assertEqual(await self.create(case), record)
            await conn.execute(f'CREATE SCHEMA retained AUTHORIZATION {case.runtime}')
            with self.assertRaisesRegex(Refused, 'CASE_ROLE_DEPENDENCIES'):
                await self.cleanup(case)
            self.assertIsNotNone(await self.ops.role(conn, case.runtime))
            self.assertIsNone(await self.ops.database(conn, case))
            await conn.execute('DROP SCHEMA retained')
            self.assertEqual((await self.cleanup(case))['state'], 'CLEANUP_COMPLETED')
        finally:
            await conn.close()

    async def test_broker_binding_survives_lost_acknowledgments(self):
        from postgres_case_credentials import ProvisionerCredentials
        from test_postgres_case_credentials import FixtureBroker

        case = self.case('broker')
        broker = FixtureBroker(RUN)
        ops = PostgresCases(self.binding, self.connect, credentials=ProvisionerCredentials(broker.admin))
        for operation in ('reserve', 'activate'):
            broker.lose_reply = operation
            with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
                await ops.provision(case.case_id)
        record = await ops.provision(case.case_id)
        self.assertEqual(record['state'], 'CASE_READY')
        credential_id = record['credential_id']
        password = await broker.runtime(case).password(case, credential_id)
        self.assertNotIn(password, str(record))
        self.assertNotIn(await ops.credentials.verifier(case, credential_id), str(record))
        client = await self.connect(case.db, case.runtime, password)
        await client.close()
        broker.lose_reply = 'revoke'
        with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
            await ops.cleanup(case.case_id)
        control = await self.connect(CONTROL)
        try:
            self.assertEqual((await ops.row(control, case))['state'], 'CREDENTIAL_REVOCATION')
            self.assertIsNone(await ops.database(control, case))
            self.assertIsNone(await ops.role(control, case.runtime))
        finally:
            await control.close()
        with self.assertRaisesRegex(Refused, 'CASE_BROKER_REFUSED'):
            await broker.runtime(case).password(case, credential_id)
        self.assertEqual((await ops.cleanup(case.case_id))['state'], 'CLEANUP_COMPLETED')


if __name__ == '__main__':
    unittest.main()
