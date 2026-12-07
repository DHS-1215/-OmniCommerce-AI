"""Exercise Case isolation from one credential-mounted Runtime."""
import asyncio
import json
import sys

import asyncpg
from postgres_case import Case, require
from pathlib import Path
from postgres_local_runtime import open_case, read_password


async def v3_verify(run, case_name, peer, database_oid, runtime_oid):
    case = Case(run, case_name)
    password = read_password()
    conn = await open_case(run, case_name, case.db, case.runtime)
    async def rejected(operation, codes):
        try:
            result = await operation
        except asyncpg.PostgresError as error:
            require(error.sqlstate in codes, 'DENIAL_STATE_MISMATCH')
            return
        if isinstance(result, asyncpg.Connection):
            await result.close()
        require(False, 'EXPECTED_DENIAL_MISSING')
    def login(database, role, key):
        return asyncpg.connect(host='postgres', port=5432, database=database,
                               user=role, password=key, ssl=False, timeout=5)
    try:
        actual = await conn.fetchrow('SELECT (SELECT oid FROM pg_database WHERE datname=current_database()) AS db, '
                                    '(SELECT oid FROM pg_roles WHERE rolname=current_user) AS role')
        require(tuple(actual) == (int(database_oid), int(runtime_oid)), 'RUNTIME_RESOURCE_OID_CHANGED')
        require(await conn.fetchval('SELECT value FROM app.evidence WHERE id=1') == case_name,
                'OWN_DATA_MISMATCH')
        await conn.execute('INSERT INTO app.evidence VALUES(2,$1) ON CONFLICT (id) DO UPDATE SET value=$1',
                           case_name)
        require(await conn.fetchval('SELECT value FROM app.evidence WHERE id=2') == case_name, 'OWN_WRITE_FAILED')
        for sql in ('CREATE ROLE ws01_forbidden', 'CREATE DATABASE ws01_forbidden',
                    'CREATE SCHEMA ws01_forbidden', 'CREATE TEMP TABLE ws01_forbidden(id int)'):
            await rejected(conn.execute(sql), ('42501',))
        await rejected(login(case.db, case.runtime, 'wrong-test-password'), ('28P01',))
        await rejected(login(case.db, case.owner, password), ('28P01', '28000'))
        if peer:
            other = Case(run, peer)
            await rejected(login(other.db, case.runtime, password), ('42501',))
        retired = Path('/run/ws01/case/retired')
        if retired.exists():
            await rejected(login(case.db, case.runtime, read_password(retired)), ('28P01',))
        print(json.dumps(dict(case=case_name, state='VERIFIED', read_write=True,
                              peer_denied=peer or None, old_password_denied=retired.exists())))
    finally:
        await conn.close()


async def exercise(run, case_name):
    case = Case(run, case_name)
    other = Case(run, 'b' if case_name == 'a' else 'a')
    conn = await open_case(run, case_name, case.db, case.runtime)
    results = {}

    async def denied(name, expected, operation):
        try:
            await operation
        except asyncpg.PostgresError as error:
            require(error.sqlstate == expected, 'SQLSTATE_MISMATCH')
            results[name] = error.sqlstate
            return
        raise RuntimeError('EXPECTED_DENIAL_MISSING')

    try:
        results['own_read'] = await conn.fetchval('SELECT value FROM app.evidence WHERE id=1')
        require(results['own_read'] == case_name, 'OWN_DATA_MISMATCH')
        await conn.execute('INSERT INTO app.evidence(id,value) VALUES(2,$1)', case_name)
        require(await conn.fetchval('SELECT count(*) FROM app.evidence') == 2, 'OWN_WRITE_FAILED')
        for name, statement in (
            ('create_role', 'CREATE ROLE ws01_forbidden'),
            ('create_database', 'CREATE DATABASE ws01_forbidden'),
            ('create_schema', 'CREATE SCHEMA ws01_forbidden'),
            ('create_temp', 'CREATE TEMP TABLE ws01_forbidden(id integer)'),
            ('alter_owner', f'ALTER DATABASE {case.db} OWNER TO {case.runtime}'),
            ('other_schema', f'ALTER SCHEMA app OWNER TO {other.runtime}'),
        ):
            await denied(name, '42501', conn.execute(statement))
        results['other_schema_usage'] = await conn.fetchval(
            "SELECT has_schema_privilege($1,'app','USAGE')", other.runtime)
        require(results['other_schema_usage'] is False, 'CROSS_SCHEMA_GRANTED')
        await denied('cross_database_query', '0A000',
                     conn.fetchval(f'SELECT value FROM {other.db}.app.evidence'))
        password = read_password()
        for name, database, secret, state in (
            ('cross_database_connect', other.db, password, '42501'),
            ('wrong_password', case.db, 'wrong-test-password', '28P01'),
            ('missing_password', case.db, None, '28P01'),
        ):
            await denied(name, state, asyncpg.connect(host='postgres', port=5432, database=database,
                                                      user=case.runtime, password=secret, ssl=False, timeout=5))
        flags = await conn.fetchrow("""SELECT rolsuper,rolcreatedb,rolcreaterole,rolinherit,
            rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user""")
        require(not any(flags.values()), 'ROLE_FLAGS_UNSAFE')
        results['role_flags_safe'] = True
        results['own_write'] = True
        print(json.dumps({'case': case_name, 'checks': results}, sort_keys=True), flush=True)
    finally:
        await conn.close()


if __name__ == '__main__':
    try:
        require(len(sys.argv) == 3 and sys.argv[2] in ('a', 'b'), 'ARGUMENT_INVALID')
        asyncio.run(exercise(*sys.argv[1:]))
    except Exception as error:
        print('CASE_ACCEPTANCE_REFUSED ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
