"""Coordinate the five V3 component projects through one Run and Case journal."""
from contextlib import ExitStack, contextmanager
import hashlib
import os
import re
import secrets

import gate
import lifecycle
from postgres_local_lock import run_lock
from v3_case import execute


SERVICES = ('postgres', 'redis', 'qdrant', 'opensearch', 'minio')
TARGET = {'provision': 'READY', 'verify': 'READY', 'revoke': 'REVOKED',
          'rotate': 'READY', 'cleanup': 'CLEANED'}
PROVIDER_STATES = {'CASE_READY': 'READY', 'VERIFIED': 'READY',
                   'CASE_REVOKED': 'REVOKED', 'CLEANUP_COMPLETED': 'CLEANED'}
UNREGISTERED = {'POSTGRES_CASE_UNREGISTERED', 'CASE_UNREGISTERED_OR_OCCUPIED',
                'QDRANT_CASE_UNREGISTERED', 'OPENSEARCH_CASE_UNREGISTERED', 'MINIO_CASE_UNREGISTERED'}


def component_ids(run):
    return {service: 'ws01st' + hashlib.sha256(f'{run}:{service}'.encode('ascii')).hexdigest()[:24]
            for service in SERVICES}


def prepare_all(context, authorized, *, qdrant_test_ttl=None):
    gate.require(authorized and context == 'desktop-linux', 'MULTI_RUN_LOCAL_POSTGRES_AUTHORIZATION_REQUIRED')
    gate.require(qdrant_test_ttl is None or
                 (type(qdrant_test_ttl) is int and 15 <= qdrant_test_ttl <= 120), 'QDRANT_TEST_TTL_INVALID')
    store = lifecycle.ManifestStore()
    run = 'ws01st' + secrets.token_hex(12)
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        stack.enter_context(run_lock(store, run))
        identity = lifecycle.Docker(context, 'postgres', run).identity()
        lifecycle.Docker(context, 'postgres', run).fresh()
        row = dict(version=3, service='all', run=run, project=run, identity=identity,
                   state='PREPARING', components=component_ids(run), cases={},
                   qdrant_test_ttl=qdrant_test_ttl)
        store.write(row, new=True)
        return continue_prepare(store, row, context)


def continue_prepare(store, row, context):
    run = row['run']
    lifecycle.Docker(context, 'postgres', run).fresh()
    for service in SERVICES:
        child = row['components'][service]
        if os.path.lexists(store.path(child)):
            manifest = assert_component(store, row, service)
            gate.require(manifest['state'] == 'PREPARED', 'MULTI_RUN_COMPONENT_STATE_CHANGED')
            with ExitStack() as stack:
                backend = lifecycle.Docker(context, service, child)
                lifecycle.bind_inputs(stack, store, manifest, backend)
                gate.require(backend.identity() == row['identity'], 'DOCKER_IDENTITY_CHANGED')
                lifecycle.check_config_contract(manifest, backend)
                backend.fresh()
        else:
            manifest = lifecycle.prepare(service, context, store=store, run=child, parent=run,
                                         local_postgres=service == 'postgres',
                                         qdrant_test_ttl=row.get('qdrant_test_ttl') if service == 'qdrant' else None)
            gate.require(manifest['identity'] == row['identity'], 'DOCKER_IDENTITY_CHANGED')
    row['state'] = 'PREPARED'
    store.write(row)
    return row


def resume_prepare(run, context, authorized):
    gate.require(authorized and context == 'desktop-linux', 'MULTI_RUN_LOCAL_POSTGRES_AUTHORIZATION_REQUIRED')
    store = lifecycle.ManifestStore()
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        row = stack.enter_context(locked_group(store, run, context))
        gate.require(row['state'] in ('PREPARING', 'PREPARED'), 'MULTI_RUN_STATE_INVALID')
        return continue_prepare(store, row, context)


def assert_component(store, row, service):
    child = store.read(row['components'][service])
    gate.require(child.get('version') == 3 and child.get('parent_run') == row['run'] and
                 child.get('service') == service and child.get('identity') == row['identity'],
                 'MULTI_RUN_COMPONENT_IDENTITY_CHANGED')
    return child


def run_transition(store, row, context, operation, authorized):
    target = 'CREATED_VERIFIED' if operation == 'create-only' else 'RUN_READY'
    source = 'PREPARED' if operation == 'create-only' else 'CREATED_VERIFIED'
    if operation == 'create-only' and row['state'] == 'PREPARING':
        continue_prepare(store, row, context)
    if operation == 'start':
        gate.require(authorized, 'START_AUTHORIZATION_REQUIRED')
        if row['state'] == 'PREPARED':
            gate.require(all(assert_component(store, row, service)['state'] in ('CREATED', 'CREATED_VERIFIED')
                             for service in SERVICES), 'MULTI_RUN_STATE_INVALID')
            run_transition(store, row, context, 'create-only', False)
    gate.require(row['state'] in (source, target), 'MULTI_RUN_STATE_INVALID')
    for service in SERVICES:
        child = assert_component(store, row, service)
        state = child['state']
        if state == target:
            with ExitStack() as stack:
                backend = lifecycle.Docker(context, service, child['run'])
                lifecycle.bind_inputs(stack, store, child, backend)
                gate.require(backend.identity() == row['identity'], 'DOCKER_IDENTITY_CHANGED')
                current = backend.snapshot()
                lifecycle.require_same_resources(child['resources'], current)
                gate.require(current['state'] == child['resources']['state'] and
                             current['network_phase'] == child['resources']['network_phase'] and
                             backend.secret_identities() == child['secret_identities'],
                             'MULTI_RUN_COMPONENT_STATE_CHANGED')
                lifecycle.verify_runtime(child, backend, current)
            continue
        gate.require(row['state'] == source, 'MULTI_RUN_COMPONENT_STATE_CHANGED')
        if operation == 'create-only':
            lifecycle.create_only(child['run'], context, store=store, parent=row['run'])
        else:
            if state in ('CREATING', 'CREATED'):
                lifecycle.create_only(child['run'], context, store=store, parent=row['run'])
            lifecycle.start_run(child['run'], context, store=store, authorized=True, parent=row['run'])
    row['state'] = target
    store.write(row)
    return row


def provider_state(receipt):
    return PROVIDER_STATES.get(receipt['state'], receipt['state'])


def verify_postgres_identity(service, receipt, previous):
    if service == 'postgres':
        from postgres_v3_case import receipt_oids
        gate.require(receipt_oids(receipt) == receipt_oids(previous) and
                     receipt.get('cluster') == previous.get('cluster'), 'POSTGRES_RECEIPT_IDENTITY_CHANGED')


def case_transition(store, row, context, name, action, peer):
    gate.require(row['state'] == 'RUN_READY', 'MULTI_RUN_NOT_READY')
    gate.require(re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', name) is not None, 'CASE_ID_INVALID')
    cases = row['cases']
    record = cases.get(name)
    if record is None:
        gate.require(action == 'provision', 'MULTI_CASE_UNREGISTERED')
        record = cases[name] = dict(state=None, last=None, pending=None, receipts={})
    plan = record['pending']
    if action == 'recover' and plan is None:
        for service in SERVICES:
            child = assert_component(store, row, service)
            gate.require(child['state'] == 'RUN_READY', 'MULTI_RUN_COMPONENT_NOT_READY')
            receipt = invoke_provider(row, context, service, name, 'recover')
            saved = record['receipts'][service]
            gate.require(provider_state(receipt) == record['state'] and
                         receipt['generation'] == saved['generation'],
                         'MULTI_CASE_PROVIDER_STATE_CHANGED')
            verify_postgres_identity(service, receipt, saved)
        return case_output(row, name)
    if plan is None:
        allowed = {'provision': (None, 'READY'), 'verify': ('READY',),
                   'revoke': ('READY', 'REVOKED'), 'rotate': ('REVOKED',), 'cleanup': ('READY', 'REVOKED', 'CLEANED')}
        if action == 'rotate' and record['last'] == 'rotate' and record['state'] == 'READY':
            return case_transition(store, row, context, name, 'recover', None)
        gate.require(record['state'] in allowed[action], 'MULTI_CASE_STATE_INVALID')
        if peer is not None:
            gate.require(action == 'verify' and peer != name and peer in cases and
                         cases[peer]['state'] == 'READY' and cases[peer]['pending'] is None, 'CASE_PEER_INVALID')
        plan = record['pending'] = dict(action=action, peer=peer, done={}, inflight=None)
        store.write(row)
    else:
        gate.require(action == 'recover', 'MULTI_CASE_RECOVERY_REQUIRED')
    for service in SERVICES:
        child = assert_component(store, row, service)
        gate.require(child['state'] == 'RUN_READY', 'MULTI_RUN_COMPONENT_NOT_READY')
        if service in plan['done']:
            if action == 'recover':
                live = invoke_provider(row, context, service, name, 'recover')
                saved = plan['done'][service]
                gate.require(provider_state(live) == TARGET[plan['action']] and
                             live['generation'] == saved['generation'],
                             'MULTI_CASE_PROVIDER_STATE_CHANGED')
                verify_postgres_identity(service, live, saved)
            continue
        interrupted = plan['inflight'] == service
        plan['inflight'] = service
        store.write(row)
        receipt = finish_provider(row, context, service, name, plan, interrupted)
        gate.require(provider_state(receipt) == TARGET[plan['action']], 'MULTI_CASE_PROVIDER_STATE_CHANGED')
        previous = record['receipts'].get(service)
        if previous is not None:
            gate.require((receipt['generation'] != previous['generation']) == (plan['action'] == 'rotate'),
                         'MULTI_CASE_GENERATION_CHANGED')
            verify_postgres_identity(service, receipt, previous)
        plan['done'][service] = receipt
        plan['inflight'] = None
        store.write(row)
    if plan['action'] == 'verify':
        for service, receipt in plan['done'].items():
            record['receipts'][service].update(receipt)
    else:
        record['receipts'].update(plan['done'])
        record['last'] = plan['action']
    record.update(state=TARGET[plan['action']], pending=None)
    store.write(row)
    return case_output(row, name)


def finish_provider(row, context, service, name, plan, interrupted):
    operation = plan['action']
    if interrupted:
        try:
            recovered = invoke_provider(row, context, service, name, 'recover')
        except gate.Refused as exc:
            if operation != 'provision' or str(exc) not in UNREGISTERED:
                raise
        else:
            # PostgreSQL recovery can return VERIFIED without the provision OIDs.
            if (operation != 'verify' and provider_state(recovered) == TARGET[operation] and
                    not (operation == 'provision' and recovered['state'] == 'VERIFIED')):
                return recovered
    return invoke_provider(row, context, service, name, operation, peer=plan['peer'])


def invoke_provider(row, context, service, name, operation, *, peer=None):
    child = row['components'][service]
    receipt = execute(child, name, operation, context, peer=peer, parent=row['run'])
    gate.require(receipt.get('service') == service and receipt.get('run') == child and receipt.get('case') == name,
                 'MULTI_CASE_PROVIDER_IDENTITY_CHANGED')
    if service == 'postgres':
        from postgres_v3_case import receipt_oids
        receipt_oids(receipt)
        gate.require(re.fullmatch(r'[0-9]{1,20}:[1-9][0-9]{0,9}', receipt.get('cluster', '')) and
                     re.fullmatch(r'[0-9a-f]{32}', receipt.get('generation', '')),
                     'POSTGRES_RECEIPT_IDENTITY_CHANGED')
    return receipt


def case_output(row, name):
    record = row['cases'][name]
    return dict(run=row['run'], case=name, state=record['state'], services=record['receipts'])


@contextmanager
def locked_group(store, run, context):
    with run_lock(store, run):
        row = store.read(run)
        gate.require(row.get('version') == 3 and row['service'] == 'all' and
                     row['components'] == component_ids(run) and
                     lifecycle.Docker(context, 'postgres', run).identity() == row['identity'],
                     'MULTI_RUN_IDENTITY_CHANGED')
        yield row


def start_all(run, context):
    store = lifecycle.ManifestStore()
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        row = stack.enter_context(locked_group(store, run, context))
        return run_transition(store, row, context, 'start', True)


def dispatch_cli(args):
    store = lifecycle.ManifestStore()
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        first = store.read(args.run)
        gate.require('parent_run' not in first, 'USE_PARENT_RUN')
        if first['service'] != 'all':
            if args.action == 'case':
                return execute(args.run, args.case, args.operation, args.context, peer=args.peer)
            return lifecycle.create_only(args.run, args.context, store=store)
        row = stack.enter_context(locked_group(store, args.run, args.context))
        if args.action == 'case':
            return case_transition(store, row, args.context, args.case, args.operation, args.peer)
        return run_transition(store, row, args.context, args.action, False)
