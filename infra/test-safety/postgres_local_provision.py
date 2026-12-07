"""Provision Cases on an already attested PostgreSQL test cluster."""
import asyncio
import base64
import hashlib
import hmac
import json
from pathlib import Path
import sys

import asyncpg
from postgres_case import ADMIN, CONTROL, Binding, Case, PostgresCases, require
from postgres_local_runtime import read_password


def verifier(case, password):
    salt = hmac.digest(password.encode('ascii'), ('ws01:' + case.run + ':' + case.case_id).encode(), 'sha256')[:16]
    salted = hashlib.pbkdf2_hmac('sha256', password.encode('ascii'), salt, 4096)
    stored = hashlib.sha256(hmac.digest(salted, b'Client Key', 'sha256')).digest()
    server = hmac.digest(salted, b'Server Key', 'sha256')
    encode = lambda value: base64.b64encode(value).decode('ascii')
    return f'SCRAM-SHA-256$4096:{encode(salt)}${encode(stored)}:{encode(server)}'


async def main(run, action, system_id, control_oid, case_id=None, mode=None):
    require(mode in (None, 'v3-local') and
            (action in ('initialize', 'provision', 'cleanup') or
             (mode == 'v3-local' and action in ('revoke', 'rotate'))), 'ACTION_INVALID')
    if case_id is not None:
        Case(run, case_id)
    admin_password = Path('/run/ws01/admin/bootstrap.password').read_text(encoding='ascii')

    async def connect(database):
        return await asyncpg.connect(host='postgres', port=5432, database=database,
                                     user=ADMIN, password=admin_password, timeout=5)

    conn = await connect(CONTROL)
    try:
        identity = await conn.fetchrow("""SELECT system_identifier::text AS system_id, oid::bigint AS oid
            FROM pg_control_system(), pg_database WHERE datname=current_database()""")
    finally:
        await conn.close()
    require(identity is not None, 'CLUSTER_IDENTITY_UNKNOWN')
    binding = Binding(run, system_id, int(control_oid))
    require(identity['system_id'] == binding.system_id and identity['oid'] == binding.control_oid,
            'CLUSTER_IDENTITY_MISMATCH')

    async def provide(case):
        password = read_password(Path('/run/ws01/credentials') / case.case_id / 'password')
        return verifier(case, password)

    service = PostgresCases(binding, connect, provide)
    if action == 'initialize':
        await service.initialize()
        print(json.dumps({'state': 'INITIALIZED', 'system_id': binding.system_id,
                          'control_oid': binding.control_oid}))
        return
    if action == 'provision' and mode == 'v3-local':
        await service.initialize()
    for name in ((case_id,) if case_id is not None else ('a', 'b')):
        case = Case(run, name)
        terminated = False
        if action == 'cleanup':
            row = await service.cleanup(name)
        elif action == 'rotate':
            row = await service.change_local_authorization(name, rotate=True)
        elif action == 'revoke':
            password = read_password(Path('/run/ws01/credentials') / name / 'password')
            async def login():
                return await asyncpg.connect(host='postgres', port=5432, database=case.db,
                                             user=case.runtime, password=password, timeout=5)
            async def denied():
                try:
                    connection = await login()
                except asyncpg.PostgresError as error:
                    require(error.sqlstate in ('28000', '28P01', '42501'), 'RUNTIME_DENIAL_UNKNOWN')
                    return
                await connection.close()
                require(False, 'REVOKED_LOGIN_ACCEPTED')
            async with service.locked() as control:
                await service.check_registry(control)
                prior = await service.row(control, case)
            held = await login() if prior and prior['state'] == 'CASE_READY' else None
            try:
                if held:
                    await held.fetchval('SELECT value FROM app.evidence WHERE id=1')
                row = await service.change_local_authorization(name)
                if held:
                    try:
                        await held.fetchval('SELECT value FROM app.evidence WHERE id=1')
                    except (asyncpg.ConnectionDoesNotExistError, asyncpg.AdminShutdownError,
                            asyncpg.InterfaceError, ConnectionError):
                        terminated = True
                    require(terminated, 'REVOKED_SESSION_REMAINED')
                await denied()
            finally:
                if held:
                    await held.close()
        else:
            row = await service.provision(name)
            if mode == 'v3-local':
                async with service.session(case.db, row['database_oid']) as target, target.transaction():
                    await target.execute(f'SET LOCAL ROLE {case.owner}; '
                                         'CREATE TABLE IF NOT EXISTS app.evidence(id int PRIMARY KEY,value text)')
                    await target.execute('INSERT INTO app.evidence VALUES(1,$1) ON CONFLICT DO NOTHING', name)
        print(json.dumps({'case': name, 'state': row['state'], 'database_oid': row['database_oid'],
                          'owner_oid': row['owner_oid'], 'runtime_oid': row['runtime_oid'],
                          **({'session_terminated': terminated} if action == 'revoke' else {})}), flush=True)


if __name__ == '__main__':
    try:
        require(len(sys.argv) in (5, 6), 'ARGUMENT_INVALID')
        asyncio.run(main(*sys.argv[1:]))
    except Exception as error:
        print('PROVISION_REFUSED ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
