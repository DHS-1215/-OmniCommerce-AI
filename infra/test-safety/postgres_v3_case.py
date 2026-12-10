"""V3 orchestration for the existing local PostgreSQL helper and SQL journal."""
from contextlib import ExitStack
import json
import os
import re
import secrets

import gate
import run_inputs
from postgres_case import Case
from postgres_local_credential import create, pinned
from postgres_local_entry import PROVISIONER_IMAGE, execute, verify_bootstrap_acl
from postgres_local_intent import Intent
from v3_case import publish, read


OID_FIELDS = ('database_oid', 'owner_oid', 'runtime_oid')


def receipt_oids(receipt):
    gate.require(isinstance(receipt, dict) and all(type(receipt.get(key)) is int and receipt[key] > 0
                                                  for key in OID_FIELDS), 'POSTGRES_RECEIPT_OIDS_MISSING')
    return {key: receipt[key] for key in OID_FIELDS}


def admin_query(backend, cid, sql):
    return backend.call('exec', cid, 'sh', '-ec',
                        'export PGPASSWORD="$(cat /run/ws01/postgres/bootstrap.password)"; '
                        'exec psql -XwAt -v ON_ERROR_STOP=1 -h 127.0.0.1 -U ws01_bootstrap -d ws01_test '
                        '-c "$1"', 'ws01', sql)


def execute_postgres(store, backend, manifest, name, action, peer, verify):
    gate.require(manifest.get('postgres_local_cases') is True and backend.context == 'desktop-linux',
                 'POSTGRES_LOCAL_CASE_NOT_ENROLLED')
    run = manifest['run']
    case = Case(run, name)
    resources = manifest['resources']
    bootstrap = gate.ROOT / '.ws01-secrets' / run / 'postgres/bootstrap.password'
    # Query only the already attested server, via the same TCP admission path
    # as the Compose healthcheck. The credential stays inside the container.
    with run_inputs.guard(bootstrap):
        verify_bootstrap_acl(bootstrap.parent, bootstrap, allow_protected=True)
        identity = admin_query(backend, resources['container_id'],
                               "SELECT system_identifier::text || ':' || oid::text FROM pg_control_system(), "
                               "pg_database WHERE datname=current_database()")
    gate.require(re.fullmatch(r'[0-9]{1,20}:[1-9][0-9]{0,9}', identity), 'POSTGRES_CLUSTER_IDENTITY_UNKNOWN')
    system, oid = identity.split(':')
    record_path = store.root / (run + '.postgres.' + case.key + '.json')
    fixed = dict(run=run, case=name, container=resources['container_id'], cluster=identity,
                 database=case.db, owner=case.owner, runtime=case.runtime)
    row = json.loads(read(store.root, record_path)) if os.path.lexists(record_path) else None
    states = ('PROVISIONING', 'READY', 'REVOKING', 'REVOKED', 'ROTATING', 'CLEANING', 'CLEANED')
    if row is not None:
        gate.require(type(row) is dict and all(row.get(k) == v for k, v in fixed.items()) and
                     row.get('state') in states and type(row.get('retired')) is list and
                     all(isinstance(x, str) and re.fullmatch(r'[0-9a-f]{32}', x)
                         for x in (row.get('generation'), *row['retired'])),
                     'POSTGRES_CASE_RECORD_CHANGED')

    def save(**values):
        nonlocal row
        row = dict(row or fixed, **values)
        publish(store.root, record_path, json.dumps(row, sort_keys=True).encode('ascii'))

    intent = Intent(store.root, run)
    if os.path.lexists(intent.path):
        pending = json.loads(read(store.root, intent.path))
        gate.require(pending.get('case') == name and action == 'recover',
                     'POSTGRES_HELPER_REQUIRES_RECOVERY')
    else:
        pending = None
    if row is None:
        gate.require(action == 'provision', 'POSTGRES_CASE_UNREGISTERED')
        save(state='PROVISIONING', generation=secrets.token_hex(16), retired=[], receipt=None)
    if action == 'recover':
        action = (pending['action'] if pending else
                  dict(PROVISIONING='provision', READY='verify', REVOKING='revoke',
                       REVOKED='revoke', ROTATING='rotate', CLEANING='cleanup', CLEANED='cleanup')[row['state']])
        if pending and action == 'verify':
            peer = row.get('verify_peer')
    if action == 'rotate' and row['state'] == 'REVOKED':
        save(state='ROTATING', generation=secrets.token_hex(16), retired=[*row['retired'], row['generation']])
    if action == 'revoke' and row['state'] == 'READY':
        save(state='REVOKING')
    if action == 'cleanup' and row['state'] in ('READY', 'REVOKED'):
        save(state='CLEANING')
    allowed = {'provision': ('PROVISIONING', 'READY'), 'verify': ('READY',),
               'revoke': ('REVOKING', 'REVOKED'), 'rotate': ('ROTATING', 'READY'),
               'cleanup': ('CLEANING', 'CLEANED')}
    gate.require(action in allowed and row['state'] in allowed[action], 'POSTGRES_CASE_STATE_INVALID')
    base = store.root / (run + '.postgres.' + case.key + '.credentials')
    generation = base / row['generation']

    def remove_credentials():
        for value in (row['generation'], *row['retired']):
            path = base / value
            retiring = base / (value + '.retiring')
            allowed_files = {'password', 'binding.key', 'binding.json'}
            if path.exists():
                gate.require(not os.path.lexists(retiring), 'CREDENTIAL_RETIREMENT_CONFLICT')
                with pinned(path, run, name):
                    gate.require({p.name for p in path.iterdir()} == allowed_files, 'CREDENTIAL_SET_CHANGED')
                os.replace(path, retiring)
            if os.path.lexists(retiring):
                run_inputs.state_acl(retiring)
                remaining = list(retiring.iterdir())
                gate.require({p.name for p in remaining} <= allowed_files, 'CREDENTIAL_SET_CHANGED')
                for item in remaining:
                    run_inputs.state_acl(retiring, item)
                    item.unlink()
                retiring.rmdir()
        if base.exists():
            base.rmdir()

    if row['state'] == 'CLEANED':
        gone = admin_query(backend, resources['container_id'],
                           f"SELECT NOT EXISTS(SELECT FROM pg_database WHERE datname='{case.db}') "
                           f"AND NOT EXISTS(SELECT FROM pg_roles WHERE rolname IN ('{case.owner}','{case.runtime}')) "
                           f"AND NOT EXISTS(SELECT FROM pg_stat_activity WHERE datname='{case.db}' "
                           f"OR usename IN ('{case.owner}','{case.runtime}'))")
        gate.require(gone == 't', 'POSTGRES_CASE_RESOURCES_REAPPEARED')
        remove_credentials()
        receipt_oids(row['receipt'])
        return dict(row['receipt'], service='postgres', generation=row['generation'], **fixed)
    if action in ('provision', 'rotate') and not os.path.lexists(generation):
        gate.require(row['state'] in ('PROVISIONING', 'ROTATING'), 'POSTGRES_CREDENTIAL_MISSING')
        run_inputs.state_acl(base, create=True)
        staging = base / ('.' + row['generation'] + '.pending')
        if not os.path.lexists(staging):
            create(staging, run, name)
        with pinned(staging, run, name):
            pass
        os.replace(staging, generation)
    with ExitStack() as stack:
        credential = stack.enter_context(pinned(generation, run, name))
        retired = None
        if row['retired'] and action == 'verify':
            old = base / row['retired'][-1]
            stack.enter_context(pinned(old, run, name))
            retired = old / 'password'
        expected_oids = None
        if action == 'verify':
            bound = receipt_oids(row['receipt'])
            expected_oids = (bound['database_oid'], bound['runtime_oid'])
            if not pending:
                save(verify_peer=peer)
        result = json.loads(execute(run, name, action, '', credential, system, int(oid),
                                    PROVISIONER_IMAGE, recover=pending is not None, peer=peer, retired=retired,
                                    expected_oids=expected_oids,
                                    checked=(case, generation / 'password', backend, verify)))
        if action == 'verify':
            observed = admin_query(
                backend, resources['container_id'],
                f"SELECT d.oid, d.datdba, r.oid FROM pg_database d JOIN pg_roles o ON o.oid = d.datdba "
                f"CROSS JOIN pg_roles r WHERE d.datname='{case.db}' AND o.rolname='{case.owner}' "
                f"AND r.rolname='{case.runtime}'")
            gate.require(observed == '|'.join(str(bound[key]) for key in OID_FIELDS),
                         'POSTGRES_RECEIPT_IDENTITY_CHANGED')
            result.update(bound)
        else:
            found = receipt_oids(result)
            if row['receipt'] is not None:
                gate.require(found == receipt_oids(row['receipt']), 'POSTGRES_RECEIPT_IDENTITY_CHANGED')
    if action != 'verify':
        save(state={'provision': 'READY', 'rotate': 'READY', 'revoke': 'REVOKED',
                    'cleanup': 'CLEANED'}[action], receipt=result)
    if action == 'cleanup':
        remove_credentials()
    return dict(result, service='postgres', generation=row['generation'],
                **{key: value for key, value in fixed.items() if key not in result})
