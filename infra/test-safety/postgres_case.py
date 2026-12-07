"""PostgreSQL 16 Case lifecycle for a separately attested disposable cluster.

The caller must supply an administrator connection factory for that cluster and
a trusted credential provider. There is deliberately no DSN or Docker CLI here.
"""
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import hmac
import re

import asyncpg


CONTROL = 'ws01_test'
ADMIN = 'ws01_bootstrap'
LOCK = 0x575330315047
SYSTEM_DATABASES = {CONTROL, 'postgres', 'template0', 'template1'}
SCHEMA = 'ws01_case_control'
ROLE_FLAGS = 'NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS'
STAGES = ('PROVISIONING', 'ROLES_CREATED', 'DATABASE_CREATED', 'PERMISSIONS_APPLIED', 'CASE_READY',
          'CLEANUP_INTENT', 'DATABASE_CLEANUP', 'ROLE_CLEANUP', 'CREDENTIAL_REVOCATION', 'CLEANUP_COMPLETED')


class Refused(RuntimeError):
    def __init__(self, code, sqlstate=None):
        super().__init__(code)
        self.sqlstate = sqlstate


def require(condition, code):
    if not condition:
        raise Refused(code)


@dataclass(frozen=True)
class Binding:
    run: str
    system_id: str
    control_oid: int

    def __post_init__(self):
        require(re.fullmatch(r'ws01st[0-9a-f]{24}', self.run) and
                re.fullmatch(r'[0-9]{1,20}', self.system_id) and self.control_oid > 0,
                'CLUSTER_BINDING_INVALID')


@dataclass(frozen=True)
class Case:
    run: str
    case_id: str

    def __post_init__(self):
        require(re.fullmatch(r'ws01st[0-9a-f]{24}', self.run) and
                re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', self.case_id), 'CASE_ID_INVALID')

    @property
    def key(self):
        return hashlib.sha256(f'{self.run}:{self.case_id}'.encode()).hexdigest()[:40]

    @property
    def db(self):
        return 'ws01_db_' + self.key

    @property
    def owner(self):
        return 'ws01_owner_' + self.key

    @property
    def runtime(self):
        return 'ws01_rt_' + self.key


class PostgresCases:
    def __init__(self, binding, connect, runtime_verifier=None, *, credentials=None):
        require(runtime_verifier is None or credentials is None, 'CASE_CREDENTIAL_PROVIDER_AMBIGUOUS')
        self.binding = binding
        self.connect = connect
        # Explicit raw verifier injection is reserved for isolated SQL fixtures.
        self.runtime_verifier = runtime_verifier
        self.credentials = credentials

    async def boundary(self, name, side):
        """Named durable-effect checkpoint for the opt-in local fixture matrix."""
        return None

    @asynccontextmanager
    async def session(self, database, expected_oid):
        try:
            conn = await self.connect(database)
            try:
                actual = await conn.fetchrow("""
                    SELECT current_database() AS db, current_user AS actor,
                           pg_catalog.current_setting('server_version_num')::int AS version,
                           system_identifier::text AS system_id, oid::bigint
                      FROM pg_catalog.pg_control_system(), pg_catalog.pg_database
                     WHERE datname = current_database()
                """)
                require(actual is not None and actual['db'] == database and actual['actor'] == ADMIN and
                        actual['system_id'] == self.binding.system_id and actual['oid'] == expected_oid and
                        160000 <= actual['version'] < 170000, 'CLUSTER_IDENTITY_MISMATCH')
                await conn.execute("SET search_path TO pg_catalog")
                await conn.execute("SET lock_timeout TO '5s'; SET statement_timeout TO '30s'; "
                                   "SET log_parameter_max_length TO 0; SET log_parameter_max_length_on_error TO 0")
                yield conn
            finally:
                await conn.close()
        except asyncpg.PostgresError as error:
            raise Refused('POSTGRES_REJECTED', error.sqlstate) from None

    @asynccontextmanager
    async def locked(self):
        async with self.session(CONTROL, self.binding.control_oid) as conn:
            await conn.execute('SELECT pg_advisory_lock($1::bigint)', LOCK)
            yield conn

    async def initialize(self):
        """Enable Case provisioning only on a freshly attested, dedicated cluster."""
        async with self.locked() as conn, conn.transaction():
            if await conn.fetchval('SELECT to_regnamespace($1)::oid', SCHEMA) is None:
                databases = await conn.fetch('SELECT datname FROM pg_database')
                require({row['datname'] for row in databases} == SYSTEM_DATABASES, 'CLUSTER_NOT_FRESH')
                require(not await conn.fetchval("""
                    SELECT EXISTS(SELECT 1 FROM pg_roles
                                  WHERE oid >= 16384 AND rolname <> current_user)
                """), 'CLUSTER_NOT_FRESH')
                for db in sorted(SYSTEM_DATABASES):
                    await conn.execute(f'REVOKE ALL ON DATABASE {db} FROM PUBLIC')
                await conn.execute(f"""
                    CREATE SCHEMA {SCHEMA} AUTHORIZATION {ADMIN};
                    REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC;
                    CREATE TABLE {SCHEMA}.binding (run text PRIMARY KEY);
                    CREATE TABLE {SCHEMA}.cases (
                        case_id text PRIMARY KEY, state text NOT NULL, owner_oid bigint,
                        runtime_oid bigint, database_oid bigint, history jsonb NOT NULL,
                        credential_id text
                    )
                """)
                await conn.execute(f'INSERT INTO {SCHEMA}.binding VALUES ($1)', self.binding.run)
            await self.check_registry(conn)

    async def check_registry(self, conn):
        trusted = await conn.fetchval("""
            SELECT nspowner = (SELECT oid FROM pg_roles WHERE rolname=current_user)
               AND NOT EXISTS (SELECT 1 FROM aclexplode(coalesce(nspacl,acldefault('n',nspowner)))
                                WHERE grantee<>nspowner)
               AND (SELECT count(*) FROM pg_class c WHERE c.relnamespace=n.oid
                      AND c.relname IN ('binding','cases') AND c.relkind='r' AND c.relowner=nspowner
                      AND NOT EXISTS (SELECT 1 FROM aclexplode(coalesce(c.relacl,acldefault('r',c.relowner)))
                                       WHERE grantee<>c.relowner)) = 2
              FROM pg_namespace n WHERE nspname=$1
        """, SCHEMA)
        require(trusted is True, 'CASE_REGISTRY_UNTRUSTED')
        rows = await conn.fetch(f'SELECT run FROM {SCHEMA}.binding')
        require([row['run'] for row in rows] == [self.binding.run], 'CASE_REGISTRY_UNTRUSTED')

    async def row(self, conn, case):
        return await conn.fetchrow(f'SELECT * FROM {SCHEMA}.cases WHERE case_id=$1', case.case_id)

    async def step(self, conn, case, old, stage, *, owner=None, runtime=None, database=None):
        changed = await conn.fetchval(f"""
            UPDATE {SCHEMA}.cases SET state=$3, owner_oid=coalesce($4,owner_oid),
                   runtime_oid=coalesce($5,runtime_oid), database_oid=coalesce($6,database_oid),
                   history=history || jsonb_build_array(jsonb_build_object('stage',$3::text,'at',clock_timestamp()))
             WHERE case_id=$1 AND state=$2 RETURNING state
        """, case.case_id, old, stage, owner, runtime, database)
        require(changed == stage, 'CASE_STATE_CONFLICT')
        return await self.row(conn, case)

    async def role(self, conn, name):
        return await conn.fetchrow("""
            SELECT oid::bigint, rolcanlogin, rolpassword,
                   (rolsuper OR rolcreatedb OR rolcreaterole OR rolinherit OR rolreplication OR rolbypassrls
                    OR rolvaliduntil IS NOT NULL OR rolconnlimit <> -1
                    OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=a.oid OR roleid=a.oid)) AS unsafe
              FROM pg_authid a WHERE rolname=$1
        """, name)

    async def roles(self, conn, case, row, login):
        owner, runtime = await self.role(conn, case.owner), await self.role(conn, case.runtime)
        require(owner and runtime and owner['oid'] == row['owner_oid'] and runtime['oid'] == row['runtime_oid'] and
                not owner['unsafe'] and not runtime['unsafe'] and not owner['rolcanlogin'] and
                owner['rolpassword'] is None and runtime['rolcanlogin'] is login, 'CASE_ROLE_MISMATCH')
        require(not await conn.fetchval("""
            SELECT EXISTS (SELECT 1 FROM pg_database
                            WHERE datdba::bigint=$2 OR (datdba::bigint=$1 AND datname<>$3))
        """, owner['oid'], runtime['oid'], case.db), 'CASE_ROLE_MISMATCH')
        return runtime

    async def database(self, conn, case):
        return await conn.fetchrow("""
            SELECT oid::bigint, datdba::bigint AS owner, datallowconn, datacl IS NULL AS default_acl,
                   datistemplate, datconnlimit, shobj_description(oid,'pg_database') AS label
              FROM pg_database WHERE datname=$1
        """, case.db)

    async def check_database(self, conn, case, row, live, *, runtime_connect=True):
        db = await self.database(conn, case)
        require(db and db['oid'] == row['database_oid'] and db['owner'] == row['owner_oid'] and
                db['label'] == f'ws01:{case.run}:{case.case_id}' and db['datallowconn'] is live and
                not db['datistemplate'] and db['datconnlimit'] == -1, 'CASE_DATABASE_MISMATCH')
        acl = await conn.fetch("""
            SELECT grantee::bigint, privilege_type, is_grantable
              FROM pg_database d, LATERAL aclexplode(d.datacl) WHERE d.datname=$1
        """, case.db)
        wanted = [(row['owner_oid'], right, False) for right in ('CONNECT', 'CREATE', 'TEMPORARY')]
        if live and runtime_connect:
            wanted.append((row['runtime_oid'], 'CONNECT', False))
        require(sorted(map(tuple, acl)) == sorted(wanted), 'CASE_DATABASE_ACL_MISMATCH')
        foreign = await conn.fetchval("""
            SELECT EXISTS (SELECT 1 FROM pg_database
                            WHERE datname <> $1 AND has_database_privilege($2::bigint::oid,oid,'CONNECT'))
        """, case.db, row['runtime_oid'])
        require(not foreign, 'CASE_CROSS_CONNECT_GRANTED')

    async def check_runtime(self, conn, case, row, verifier):
        runtime = await self.roles(conn, case, row, True)
        require(runtime['rolpassword'] is not None and hmac.compare_digest(runtime['rolpassword'], verifier),
                'CASE_CREDENTIAL_CHANGED')
        settings = await conn.fetch("""
            SELECT setdatabase::bigint,setconfig FROM pg_db_role_setting WHERE setrole::bigint=$1
        """, row['runtime_oid'])
        require([tuple(setting) for setting in settings] ==
                [(row['database_oid'], ['search_path=pg_catalog, app'])], 'CASE_ROLE_SETTINGS_MISMATCH')
        await self.check_database(conn, case, row, True)

    async def configure_schema(self, case, row):
        async with self.session(case.db, row['database_oid']) as conn, conn.transaction():
            await conn.execute(f"""
                SET LOCAL ROLE {case.owner};
                REVOKE ALL ON SCHEMA public FROM PUBLIC;
                CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION {case.owner};
                REVOKE ALL ON SCHEMA app FROM PUBLIC;
                GRANT USAGE ON SCHEMA app TO {case.runtime};
                ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {case.runtime};
                ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT USAGE ON SEQUENCES TO {case.runtime};
                ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
                ALTER DEFAULT PRIVILEGES REVOKE USAGE ON TYPES FROM PUBLIC;
            """)
            await self.check_schema(conn, case, row)

    async def check_schema(self, conn, case, row):
        schemas = await conn.fetch("""
            SELECT n.nspname, n.nspowner::bigint, n.nspacl::text,
                   has_schema_privilege($1::bigint::oid,n.oid,'USAGE') AS usage,
                   has_schema_privilege($1::bigint::oid,n.oid,'CREATE') AS create,
                   EXISTS (SELECT 1 FROM aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner)))
                            WHERE grantee=0 OR (grantee<>n.nspowner AND grantee<>$1::bigint::oid)
                               OR (grantee=$1::bigint::oid AND (is_grantable OR privilege_type<>'USAGE'))) AS unsafe
              FROM pg_namespace n WHERE nspname IN ('app','public') ORDER BY nspname
        """, row['runtime_oid'])
        require(len(schemas) == 2 and schemas[0]['nspowner'] == row['owner_oid'] and
                schemas[0]['usage'] and not schemas[1]['usage'] and
                not any(item['create'] or item['unsafe'] for item in schemas), 'CASE_SCHEMA_ACL_MISMATCH')
        defaults = await conn.fetch("""
            SELECT coalesce(nspname,''), defaclobjtype::text, grantee::bigint, privilege_type, is_grantable
              FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace,
                   LATERAL aclexplode(defaclacl) WHERE defaclrole::bigint=$1 AND grantee <> defaclrole
        """, row['owner_oid'])
        expected = [('app', 'r', row['runtime_oid'], right, False)
                    for right in ('SELECT', 'INSERT', 'UPDATE', 'DELETE')]
        expected.append(('app', 'S', row['runtime_oid'], 'USAGE', False))
        guards = await conn.fetchval("""
            SELECT count(*) FROM pg_default_acl
             WHERE defaclrole::bigint=$1 AND defaclnamespace=0 AND defaclobjtype IN ('f','T')
        """, row['owner_oid'])
        require(sorted(map(tuple, defaults)) == sorted(expected) and guards == 2, 'CASE_DEFAULT_ACL_MISMATCH')
        objects = await conn.fetch("""
            SELECT c.oid::bigint, c.relkind::text, c.relowner::bigint, a.grantee::bigint, a.privilege_type,
                   a.is_grantable
              FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              LEFT JOIN LATERAL aclexplode(c.relacl) a ON a.grantee<>c.relowner
             WHERE n.nspname='app' AND c.relkind IN ('r','p','v','m','f','S')
        """)
        grants = {}
        for obj in objects:
            require(obj['relowner'] == row['owner_oid'], 'CASE_OBJECT_OWNER_MISMATCH')
            actual, wanted = grants.setdefault(obj['oid'], (set(), {'USAGE'} if obj['relkind'] == 'S' else
                                                {'SELECT', 'INSERT', 'UPDATE', 'DELETE'}))
            require(obj['grantee'] == row['runtime_oid'] and not obj['is_grantable'],
                    'CASE_OBJECT_ACL_MISMATCH')
            actual.add(obj['privilege_type'])
        require(all(actual == wanted for actual, wanted in grants.values()), 'CASE_OBJECT_ACL_MISMATCH')

    async def provision(self, case_id):
        case = Case(self.binding.run, case_id)
        require(self.credentials is not None or self.runtime_verifier is not None, 'CASE_CREDENTIAL_PROVIDER_UNAVAILABLE')
        if self.credentials is None:
            verifier = await self.runtime_verifier(case)
            require(isinstance(verifier, str) and re.fullmatch(
                r'SCRAM-SHA-256\$4096:[A-Za-z0-9+/]{22}==\$[A-Za-z0-9+/]{43}=:[A-Za-z0-9+/]{43}=', verifier),
                'CASE_CREDENTIAL_UNAVAILABLE')
        async with self.locked() as conn:
            await self.check_registry(conn)
            row = await self.row(conn, case)
            if row is None:
                require(not await self.database(conn, case) and not await self.role(conn, case.owner) and
                        not await self.role(conn, case.runtime), 'CASE_RESOURCE_UNREGISTERED')
                credential_id = await self.credentials.reserve(case) if self.credentials is not None else None
                await conn.execute(f"""
                    INSERT INTO {SCHEMA}.cases(case_id,state,history,credential_id)
                    VALUES ($1,'PROVISIONING',jsonb_build_array(jsonb_build_object('stage','PROVISIONING','at',clock_timestamp())),$2)
                """, case.case_id, credential_id)
                row = await self.row(conn, case)
            require(row['state'] in STAGES[:5], 'CASE_STATE_INVALID')
            require((row['credential_id'] is None) == (self.credentials is None), 'CASE_CREDENTIAL_BINDING_MISMATCH')
            if self.credentials is not None:
                verifier = await self.credentials.verifier(case, row['credential_id'])
            if row['state'] == 'PROVISIONING':
                require(not await self.database(conn, case) and not await self.role(conn, case.owner) and
                        not await self.role(conn, case.runtime), 'CASE_RESOURCE_UNREGISTERED')
                async with conn.transaction():
                    await self.boundary('owner', 'before')
                    await conn.execute(f'CREATE ROLE {case.owner} NOLOGIN {ROLE_FLAGS}')
                    await self.boundary('owner', 'after')
                    await self.boundary('runtime', 'before')
                    await conn.execute(f'CREATE ROLE {case.runtime} NOLOGIN {ROLE_FLAGS}')
                    await self.boundary('runtime', 'after')
                    owner, runtime = await self.role(conn, case.owner), await self.role(conn, case.runtime)
                    row = await self.step(conn, case, 'PROVISIONING', 'ROLES_CREATED',
                                          owner=owner['oid'], runtime=runtime['oid'])
            await self.roles(conn, case, row, row['state'] == 'CASE_READY')
            if row['state'] == 'ROLES_CREATED':
                db = await self.database(conn, case)
                if db is None:
                    await self.boundary('database', 'before')
                    await conn.execute(f'CREATE DATABASE {case.db} OWNER {case.owner} TEMPLATE template0 ALLOW_CONNECTIONS false')
                    await self.boundary('database', 'after')
                    db = await self.database(conn, case)
                require(db and db['owner'] == row['owner_oid'] and not db['datallowconn'] and
                        db['default_acl'] and db['label'] is None and not db['datistemplate'] and
                        db['datconnlimit'] == -1, 'CASE_DATABASE_UNATTESTED')
                await self.boundary('bind', 'before')
                async with conn.transaction():
                    await conn.execute(f'REVOKE ALL ON DATABASE {case.db} FROM PUBLIC; '
                                       f"COMMENT ON DATABASE {case.db} IS 'ws01:{case.run}:{case.case_id}'; "
                                       f'ALTER DATABASE {case.db} ALLOW_CONNECTIONS true')
                    row = await self.step(conn, case, 'ROLES_CREATED', 'DATABASE_CREATED', database=db['oid'])
                await self.boundary('bind', 'after')
            if row['state'] == 'DATABASE_CREATED':
                await self.check_database(conn, case, row, True, runtime_connect=False)
                await self.configure_schema(case, row)
                row = await self.step(conn, case, 'DATABASE_CREATED', 'PERMISSIONS_APPLIED')
            if row['state'] == 'PERMISSIONS_APPLIED':
                await self.boundary('activate', 'before')
                await self.check_database(conn, case, row, True, runtime_connect=False)
                async with self.session(case.db, row['database_oid']) as target:
                    await self.check_schema(target, case, row)
                async with conn.transaction():
                    await conn.execute("SELECT set_config('ws01.runtime_verifier',$1,true)", verifier)
                    await conn.execute(f"""
                        DO $case$ BEGIN
                          EXECUTE format('ALTER ROLE {case.runtime} LOGIN PASSWORD %L',
                                         current_setting('ws01.runtime_verifier'));
                        END $case$;
                        ALTER ROLE {case.runtime} IN DATABASE {case.db} SET search_path TO pg_catalog, app;
                        GRANT CONNECT ON DATABASE {case.db} TO {case.runtime}
                    """)
                    await self.check_runtime(conn, case, row, verifier)
                    row = await self.step(conn, case, 'PERMISSIONS_APPLIED', 'CASE_READY')
                await self.boundary('activate', 'after')
            else:
                await self.check_runtime(conn, case, row, verifier)
            async with self.session(case.db, row['database_oid']) as target:
                await self.check_schema(target, case, row)
            if self.credentials is not None:
                await self.credentials.activate(case, row['credential_id'])
            return dict(row)

    async def cleanup(self, case_id):
        case = Case(self.binding.run, case_id)
        async with self.locked() as conn:
            await self.check_registry(conn)
            try:
                return await self.cleanup_locked(conn, case)
            except (Refused, asyncpg.PostgresError) as error:
                if not conn.is_closed():
                    code = str(error) if isinstance(error, Refused) else 'POSTGRES_REJECTED'
                    try:
                        await conn.execute(f"""
                            UPDATE {SCHEMA}.cases SET history=history || jsonb_build_array(
                                jsonb_build_object('stage',state,'at',clock_timestamp(),
                                                   'cleanup_refused',$2::text,'sqlstate',$3::text))
                             WHERE case_id=$1
                        """, case.case_id, code, error.sqlstate)
                    except (asyncpg.PostgresError, OSError):
                        error.add_note('CASE_AUDIT_WRITE_FAILED')
                raise

    async def change_local_authorization(self, case_id, *, rotate=False):
        """Suspend or restore only the locally delivered fixture credential."""
        require(self.credentials is None and self.runtime_verifier is not None,
                'CASE_LOCAL_AUTHORIZATION_REQUIRED')
        case = Case(self.binding.run, case_id)
        verifier = await self.runtime_verifier(case)
        require(isinstance(verifier, str) and re.fullmatch(
            r'SCRAM-SHA-256\$4096:[A-Za-z0-9+/]{22}==\$[A-Za-z0-9+/]{43}=:[A-Za-z0-9+/]{43}=', verifier),
            'CASE_CREDENTIAL_UNAVAILABLE')
        async with self.locked() as conn:
            await self.check_registry(conn)
            row = await self.row(conn, case)
            require(row and row['credential_id'] is None and
                    row['state'] in ('CASE_READY', 'CASE_REVOKING', 'CASE_REVOKED'), 'CASE_STATE_INVALID')
            state = row['state']
            if rotate:
                if state == 'CASE_READY':
                    await self.check_runtime(conn, case, row, verifier)
                    return dict(row)
                require(state == 'CASE_REVOKED', 'CASE_STATE_INVALID')
                await self.roles(conn, case, row, False)
                await self.check_database(conn, case, row, True, runtime_connect=False)
                async with conn.transaction():
                    await conn.execute("SELECT set_config('ws01.runtime_verifier',$1,true)", verifier)
                    await conn.execute(f"""
                        DO $case$ BEGIN
                          EXECUTE format('ALTER ROLE {case.runtime} LOGIN PASSWORD %L',
                                         current_setting('ws01.runtime_verifier'));
                        END $case$;
                        GRANT CONNECT ON DATABASE {case.db} TO {case.runtime}
                    """)
                    await self.check_runtime(conn, case, row, verifier)
                    return dict(await self.step(conn, case, state, 'CASE_READY'))
            if state == 'CASE_READY':
                await self.check_runtime(conn, case, row, verifier)
                await self.boundary('revoke', 'before')
                async with conn.transaction():
                    await conn.execute(f'REVOKE CONNECT ON DATABASE {case.db} FROM {case.runtime}; '
                                       f'ALTER ROLE {case.runtime} NOLOGIN PASSWORD NULL')
                    row = await self.step(conn, case, state, 'CASE_REVOKING')
                await self.boundary('revoke', 'after')
            await self.roles(conn, case, row, False)
            await self.check_database(conn, case, row, True, runtime_connect=False)
            results = await conn.fetch("""
                SELECT pg_terminate_backend(pid,5000) FROM pg_stat_activity
                 WHERE usesysid::bigint=$1 AND datid::bigint=$2 AND backend_type='client backend'
            """, row['runtime_oid'], row['database_oid'])
            require(all(r[0] for r in results) and not await conn.fetchval(
                'SELECT EXISTS (SELECT FROM pg_stat_activity WHERE usesysid::bigint=$1)',
                row['runtime_oid']), 'CASE_RUNTIME_SESSIONS_REMAIN')
            if row['state'] == 'CASE_REVOKING':
                row = await self.step(conn, case, 'CASE_REVOKING', 'CASE_REVOKED')
            return dict(row)

    async def cleanup_locked(self, conn, case):
        row = await self.row(conn, case)
        require(row is not None and row['state'] in (*STAGES[4:], 'CASE_REVOKED'), 'CASE_STATE_INVALID')
        require((row['credential_id'] is None) == (self.credentials is None), 'CASE_CREDENTIAL_BINDING_MISMATCH')
        if row['state'] in ('CREDENTIAL_REVOCATION', 'CLEANUP_COMPLETED'):
            require(not await self.database(conn, case) and not await self.role(conn, case.owner) and
                    not await self.role(conn, case.runtime), 'CASE_RESOURCE_REAPPEARED')
            if row['state'] == 'CREDENTIAL_REVOCATION':
                return await self.revoke_credential(conn, case, row)
            return dict(row)
        await self.roles(conn, case, row, row['state'] == 'CASE_READY')
        if row['state'] in ('CASE_READY', 'CASE_REVOKED'):
            await self.check_database(conn, case, row, True, runtime_connect=row['state'] == 'CASE_READY')
            async with conn.transaction():
                await conn.execute(f'ALTER DATABASE {case.db} ALLOW_CONNECTIONS false; '
                                   f'REVOKE CONNECT ON DATABASE {case.db} FROM {case.runtime}; '
                                   f'ALTER ROLE {case.runtime} NOLOGIN')
                row = await self.step(conn, case, row['state'], 'CLEANUP_INTENT')
        if row['state'] in ('CLEANUP_INTENT', 'DATABASE_CLEANUP'):
            if await self.database(conn, case):
                await self.check_database(conn, case, row, False)
                sessions = await conn.fetch('SELECT usesysid::bigint FROM pg_stat_activity WHERE datid::bigint=$1',
                                            row['database_oid'])
                require(all(s['usesysid'] == row['runtime_oid'] for s in sessions), 'CASE_SESSIONS_UNKNOWN')
                require(not sessions, 'CASE_SESSIONS_ACTIVE')
                if row['state'] == 'CLEANUP_INTENT':
                    row = await self.step(conn, case, 'CLEANUP_INTENT', 'DATABASE_CLEANUP')
                await self.boundary('cleanup', 'before')
                await conn.execute(f'DROP DATABASE {case.db}')
                await self.boundary('cleanup', 'after')
                require(not await self.database(conn, case), 'CASE_DATABASE_STILL_PRESENT')
            require(row['state'] == 'DATABASE_CLEANUP', 'CASE_DATABASE_ABSENT_WITHOUT_INTENT')
            row = await self.step(conn, case, 'DATABASE_CLEANUP', 'ROLE_CLEANUP')
        require(not await self.database(conn, case), 'CASE_RESOURCE_REAPPEARED')
        await self.roles(conn, case, row, False)
        require(not await conn.fetchval("""
            SELECT EXISTS(SELECT 1 FROM pg_shdepend WHERE refclassid='pg_authid'::regclass
                            AND refobjid::bigint IN ($1,$2))
        """, row['owner_oid'], row['runtime_oid']), 'CASE_ROLE_DEPENDENCIES')
        async with conn.transaction():
            await conn.execute(f'DROP ROLE {case.runtime}, {case.owner}')
            stage = 'CREDENTIAL_REVOCATION' if self.credentials is not None else 'CLEANUP_COMPLETED'
            row = await self.step(conn, case, 'ROLE_CLEANUP', stage)
        if self.credentials is not None:
            return await self.revoke_credential(conn, case, row)
        return dict(row)

    async def revoke_credential(self, conn, case, row):
        await self.credentials.revoke(case, row['credential_id'])
        return dict(await self.step(conn, case, 'CREDENTIAL_REVOCATION', 'CLEANUP_COMPLETED'))
