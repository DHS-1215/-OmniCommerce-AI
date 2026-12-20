"""Recover the single authorized PostgreSQL container under its V3 Run lock."""
from contextlib import ExitStack
import json
import re
import time

import gate
import lifecycle
import run_inputs


RUN = 'ws01st55fef417e19b6bd873fa7337'
CASE = 'dualpool'
CONTAINER = 'd9aac7d702c41f8dc18e092bd6d8a52f2bfcbc816d981bd8cdcbc35c41dca62e'
NETWORK = '5137ce09f91db9f49ea3a0f1df8e5bf7162a2687efea2e1284aaf4797d24634d'
VOLUME = RUN + '_test_postgres_data'
ENGINE = '48b806ba-e30d-48a2-be42-ae75c0bb41ec'
RECOVERY = 'postgres_run_recovery'
OIDS = {'database_oid': 16402, 'owner_oid': 16400, 'runtime_oid': 16401}


def validate_stopped(*, run, case, container, identity, manifest, observed, state):
    """Validate real stopped metadata; never change ordinary gate semantics."""
    gate.require((run, case, container) == (RUN, CASE, CONTAINER), 'RECOVERY_SCOPE_MISMATCH')
    gate.require(identity == manifest.get('identity') and identity.get('engine') == ENGINE and
                 identity.get('context') == 'desktop-linux', 'DOCKER_IDENTITY_CHANGED')
    gate.require(manifest.get('run') == RUN and manifest.get('project') == RUN and
                 manifest.get('service') == 'postgres' and manifest.get('version') == 3 and
                 manifest.get('state') == 'RUN_READY' and manifest.get('postgres_local_cases') is True,
                 'RECOVERY_MANIFEST_MISMATCH')
    gate.require(state.get('Status') == 'exited' and state.get('Running') is False and
                 type(state.get('ExitCode')) is int and state.get('ExitCode') == 0 and state.get('OOMKilled') is False and
                 state.get('Dead') is False and state.get('Error') == '' and
                 bool(state.get('StartedAt')) and bool(state.get('FinishedAt')),
                 'RECOVERY_EXIT_NOT_CLEAN')
    c, n, v = observed['container'], observed['network'], observed['volume']
    registered = manifest['resources']
    gate.require(observed.get('container_set') == [CONTAINER] and observed.get('network_set') == [NETWORK] and
                 observed.get('volume_set') == [VOLUME], 'RECOVERY_RESOURCE_SET_MISMATCH')
    gate.require(c.get('id') == CONTAINER and c.get('project') == RUN and c.get('service') == 'postgres' and
                 c.get('state') == 'exited' and c.get('running') is False and
                 c.get('image') == registered.get('image_id') == observed.get('image_id') and
                 registered.get('container_id') == CONTAINER and registered.get('network_id') == NETWORK,
                 'RECOVERY_RESOURCE_MISMATCH')
    name = RUN + '_test_data'
    gate.require(c.get('mode') == name and c.get('privileged') is False and
                 c.get('host_ports') in (None, {}) and isinstance(c.get('ports'), dict) and
                 all(value in (None, []) for value in c['ports'].values()), 'RECOVERY_CONTAINER_CONFIG_CHANGED')
    networks = c.get('networks')
    gate.require(isinstance(networks, dict) and set(networks) == {name}, 'RECOVERY_NETWORK_MISMATCH')
    endpoint = networks[name]
    gate.require(isinstance(endpoint, dict) and endpoint.get('NetworkID') == NETWORK and
                 endpoint.get('EndpointID') == '' and isinstance(n, dict) and
                 (n.get('id'), n.get('name'), n.get('project'), n.get('logical'), n.get('internal'), n.get('driver')) ==
                 (NETWORK, name, RUN, 'test_data', True, 'bridge') and n.get('containers') == {},
                 'RECOVERY_NETWORK_MISMATCH')
    gate.require((v.get('name'), v.get('project'), v.get('logical'), v.get('driver')) ==
                 (VOLUME, RUN, 'test_postgres_data', 'local') and observed.get('volume_created') == registered['volume'].get('created_at') and
                 registered['volume'].get('id') == VOLUME, 'RECOVERY_VOLUME_MISMATCH')
    gate.require(lifecycle.normalized_mounts(c.get('mounts')) == lifecycle.normalized_mounts(registered.get('mounts')),
                 'RECOVERY_MOUNTS_CHANGED')
    gate.require(sorted(networks) == registered.get('networks'), 'RECOVERY_NETWORK_MISMATCH')
    return {'started_at': state['StartedAt'], 'finished_at': state['FinishedAt']}


def decide_resume(intent, state):
    """Reconcile durable start intent with the same container's observed state.

    The caller must first independently revalidate container and engine identity.
    """
    gate.require(type(intent) is dict and set(intent) == {'run', 'case', 'container', 'phase', 'started_at', 'finished_at'} and
                 (intent['run'], intent['case'], intent['container'], intent['phase']) ==
                 (RUN, CASE, CONTAINER, 'START_INTENT') and
                 all(isinstance(intent[k], str) and intent[k] for k in ('started_at', 'finished_at')),
                 'RECOVERY_INTENT_INVALID')
    gate.require(type(state) is dict and state.get('OOMKilled') is False and state.get('Dead') is False and
                 state.get('Error') == '', 'RECOVERY_STATE_INVALID')
    if state.get('Status') == 'exited' and state.get('Running') is False:
        gate.require(type(state.get('ExitCode')) is int and state['ExitCode'] == 0 and
                     state.get('StartedAt') == intent['started_at'] and
                     state.get('FinishedAt') == intent['finished_at'], 'RECOVERY_STATE_AMBIGUOUS')
        return 'START'
    if state.get('Status') == 'running' and state.get('Running') is True:
        gate.require(isinstance(state.get('StartedAt'), str) and state['StartedAt'] > intent['finished_at'] and
                     state.get('FinishedAt') in (intent['finished_at'], '0001-01-01T00:00:00Z'),
                     'RECOVERY_STATE_AMBIGUOUS')
        return 'VERIFY'
    raise gate.Refused('RECOVERY_STATE_AMBIGUOUS')


def stopped_metadata(backend):
    project = 'label=com.docker.compose.project=' + RUN
    return {
        'container_set': backend.call('ps', '-aq', '--no-trunc', '--filter', project).splitlines(),
        'network_set': backend.call('network', 'ls', '-q', '--no-trunc', '--filter', project).splitlines(),
        'volume_set': backend.call('volume', 'ls', '-q', '--filter', project).splitlines(),
        'container': backend.inspect_contract('container', CONTAINER, gate.CONTAINER_FORMAT),
        'network': json.loads(backend.call('network', 'inspect', '--format', gate.NETWORK_FORMAT, NETWORK)),
        'volume': json.loads(backend.call('volume', 'inspect', '--format', gate.VOLUME_FORMAT, VOLUME)),
        'volume_created': backend.call('volume', 'inspect', '--format', '{{.CreatedAt}}', VOLUME),
        'image_id': backend.image_id(),
    }


def advance(manifest, store, inspect_state, check_stopped, start, verify):
    """Persist intent before dispatch and reconcile after an interrupted start."""
    state = inspect_state()
    record = manifest.get(RECOVERY)
    if record is None:
        stopped = check_stopped(state)
        record = {'intent': dict(run=RUN, case=CASE, container=CONTAINER, phase='START_INTENT', **stopped)}
        manifest[RECOVERY] = record
        store.write(manifest)
    gate.require(type(record) is dict and set(record) in ({'intent'}, {'intent', 'completed'}),
                 'RECOVERY_INTENT_INVALID')
    state = inspect_state()
    action = decide_resume(record['intent'], state)
    if action == 'START':
        gate.require('completed' not in record, 'RECOVERY_ALREADY_COMPLETED')
        check_stopped(state)
        start()
    if 'completed' in record:
        gate.require(record['completed']['started_at'] == state['StartedAt'], 'RECOVERY_STATE_AMBIGUOUS')
        return record['completed']
    checked = verify()
    record['completed'] = checked
    store.write(manifest)
    return checked


def recover(run, name, container, context):
    from postgres_case import Case
    from postgres_local_credential import pinned
    from postgres_local_entry import verify_bootstrap_acl
    from postgres_local_lock import run_lock
    from postgres_v3_case import execute_postgres, receipt_oids
    from v3_case import read

    gate.require((run, name, container, context) == (RUN, CASE, CONTAINER, 'desktop-linux'),
                 'RECOVERY_SCOPE_MISMATCH')
    case = Case(run, name)
    store = lifecycle.ManifestStore()
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        stack.enter_context(run_lock(store, run))
        manifest = store.read(run)
        lifecycle.require_manifest(manifest, run, context, 'RUN_READY')
        gate.require(manifest['version'] == 3 and manifest['service'] == 'postgres' and
                     manifest.get('postgres_local_cases') is True and 'parent_run' not in manifest,
                     'RECOVERY_MANIFEST_MISMATCH')
        resources = manifest['resources']
        gate.require((resources['container_id'], resources['network_id'], resources['volume']['id']) ==
                     (CONTAINER, NETWORK, VOLUME), 'RECOVERY_RESOURCE_MISMATCH')
        backend = lifecycle.Docker(context, 'postgres', run)
        lifecycle.bind_inputs(stack, store, manifest, backend)
        prefix = run + '.postgres.' + case.key
        row = json.loads(read(store.root, store.root / (prefix + '.json')))
        gate.require((row['run'], row['case'], row['container'], row['database'], row['owner'], row['runtime'],
                      row['state']) == (run, name, container, case.db, case.owner, case.runtime, 'READY') and
                     row['receipt'].get('state') == 'CASE_READY' and row['receipt'].get('case') == name and
                     receipt_oids(row['receipt']) == OIDS, 'RECOVERY_CASE_MISMATCH')
        gate.require(not row.get('retired') and re.fullmatch('[0-9a-f]{32}', row['generation']),
                     'RECOVERY_CREDENTIAL_MISMATCH')
        credential = store.root / (prefix + '.credentials') / row['generation']
        stack.enter_context(pinned(credential, run, name))
        bootstrap = lifecycle.ROOT / '.ws01-secrets' / run / 'postgres/bootstrap.password'
        run_inputs.pin_parents(stack, bootstrap)
        stack.enter_context(run_inputs.guard(bootstrap))
        verify_bootstrap_acl(bootstrap.parent, bootstrap, allow_protected=True)

        def common():
            identity = backend.identity()
            gate.require(identity == manifest['identity'] and identity['engine'] == ENGINE,
                         'DOCKER_IDENTITY_CHANGED')
            lifecycle.check_config_contract(manifest, backend)
            gate.require(backend.secret_identities() == manifest['secret_identities'], 'BOOTSTRAP_CHANGED')
            lifecycle.verify_runtime(manifest, backend, resources)
            return identity

        def inspect_state():
            return backend.inspect_contract('container', container, '{{json .State}}')

        def check_stopped(state):
            gate.require(not (store.root / (run + '.local-intent.json')).exists() and
                         not backend.call('ps', '-aq', '--filter', 'label=ws01.run=' + run),
                         'RECOVERY_HELPER_PRESENT')
            return validate_stopped(run=run, case=name, container=container, identity=common(),
                                    manifest=manifest, observed=stopped_metadata(backend), state=state)

        def check_running():
            common()
            observed = backend.snapshot()
            lifecycle.require_same_resources(resources, observed)
            gate.require(observed['state'] == 'running' and observed['network_phase'] == 'NETWORK_CONNECTED',
                         'RECOVERY_NOT_RUNNING')
            network = json.loads(backend.call('network', 'inspect', '--format', gate.NETWORK_FORMAT, NETWORK))
            # The existing Case verifier can briefly attach its attested helper.
            gate.require(container in network['containers'], 'RECOVERY_NETWORK_MISMATCH')

        def verify():
            deadline = time.monotonic() + 60
            while True:
                state = inspect_state()
                decide_resume(manifest[RECOVERY]['intent'], state)
                gate.require(state.get('Running') is True, 'RECOVERY_NOT_RUNNING')
                if (state.get('Health') or {}).get('Status') == 'healthy':
                    break
                gate.require(time.monotonic() < deadline, 'RECOVERY_HEALTH_TIMEOUT')
                time.sleep(1)
            check_running()
            network = json.loads(backend.call('network', 'inspect', '--format', gate.NETWORK_FORMAT, NETWORK))
            pending_path = store.root / (run + '.local-intent.json')
            pending = pending_path.exists()
            allowed_members = {container}
            if pending:
                helper = json.loads(read(store.root, pending_path))
                gate.require((helper.get('run'), helper.get('case'), helper.get('action'), helper.get('network')) ==
                             (run, name, 'verify', NETWORK), 'RECOVERY_HELPER_MISMATCH')
                if helper.get('container_id'):
                    allowed_members.add(helper['container_id'])
            gate.require(set(network['containers']) <= allowed_members, 'RECOVERY_NETWORK_MISMATCH')
            result = execute_postgres(store, backend, manifest, name, 'recover' if pending else 'verify',
                                     None, check_running)
            gate.require(result.get('state') == 'VERIFIED' and result.get('read_write') is True and
                         receipt_oids(result) == OIDS and result.get('cluster') == row['cluster'],
                         'RECOVERY_CASE_MISMATCH')
            return dict(result, started_at=state['StartedAt'], health='healthy')

        common()
        return advance(manifest, store, inspect_state, check_stopped,
                       lambda: lifecycle.plan_mutation(backend, container)(lambda: None), verify)
