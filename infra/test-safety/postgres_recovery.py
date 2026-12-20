"""Recover an enrolled standalone V3 PostgreSQL Run without rewriting its Manifest."""
from contextlib import ExitStack
from datetime import datetime, timezone
from io import BytesIO
import json
import os
import re
import subprocess
import tarfile
from threading import Thread
import time
from types import MappingProxyType

import gate
import lifecycle
import run_inputs
from postgres_recovery_records import (
    BINDING, CLUSTER, IDENTIFIER as RECOVERY_ID, Journal, digest, encoded, dispatch_intent,
)


# Same reviewed, fixed-scope approval model as postgres_run_recovery.py.
# No operational approval is issued by this implementation.
# Key: run, recovery ID, engine, container, manifest SHA-256, exit code, FinishedAt.
ABNORMAL_APPROVALS = MappingProxyType({})
TIMESTAMP = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z')
DATA = '/var/lib/postgresql/data'


def now():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    gate.require(isinstance(value, str) and TIMESTAMP.fullmatch(value), 'PG_RECOVERY_TIME_INVALID')
    whole, _, fraction = value[:-1].partition('.')
    return whole, fraction.ljust(9, '0')


def state_of(backend, container):
    state = backend.inspect_contract('container', container, '{{json .State}}')
    gate.require(isinstance(state, dict) and state.get('Status') in ('exited', 'running') and
                 state.get('Running') is (state['Status'] == 'running') and
                 all(state.get(k) is False for k in ('Paused', 'Restarting', 'OOMKilled', 'Dead')) and
                 state.get('Error') == '' and type(state.get('ExitCode')) is int and
                 all(isinstance(state.get(k), str) and state[k] for k in ('StartedAt', 'FinishedAt')),
                 'PG_RECOVERY_STATE_UNKNOWN')
    timestamp(state['StartedAt'])
    timestamp(state['FinishedAt'])
    return state


def approval(binding, stopped, clean):
    code = stopped['ExitCode']
    if code == 0:
        gate.require(clean is True, 'PG_RECOVERY_APPROVAL_REQUIRED')
        return 'explicit-clean-recovery'
    key = tuple(binding[k] for k in ('run', 'recovery_id', 'engine', 'container', 'manifest_sha256'))
    approved = ABNORMAL_APPROVALS.get((*key, code, stopped['FinishedAt']))
    gate.require(isinstance(approved, str) and bool(approved), 'PG_RECOVERY_ABNORMAL_NOT_APPROVED')
    return approved


def require_ready(store, run, *, backend=None, container=None, manifest_sha256=None):
    """Caller holds the Run lock. Before issuing credentials, also attest the boot."""
    from postgres_run_recovery import RUN as LEGACY_RECOVERY_RUN

    if run == LEGACY_RECOVERY_RUN:
        return
    journal = Journal(store, run)
    rows = journal.load()
    binding = journal.control['binding']
    gate.require(journal.control['handoff'] is None, 'PG_RECOVERY_HANDOFF_ACTIVE')
    expected_digest = manifest_sha256 or lifecycle.digest(store.path(run))
    gate.require(binding['manifest_sha256'] == expected_digest, 'MANIFEST_DIGEST_CHANGED')
    gate.require(rows and rows[-1]['phase'] == 'VERIFIED', 'POSTGRES_RUN_RECOVERY_PENDING')
    if backend is not None:
        gate.require(binding['container'] == container and binding['engine'] == backend.identity()['engine'],
                     'PG_RECOVERY_BINDING_CHANGED')
        state = state_of(backend, container)
        gate.require(state['Status'] == 'running' and state['StartedAt'] == rows[-1]['verified_started_at'] and
                     (state.get('Health') or {}).get('Status') == 'healthy',
                     'PG_RECOVERY_BOOT_NOT_VERIFIED')


def historical_cluster(store, run, name, container):
    from postgres_case import Case
    from postgres_v3_case import receipt_oids
    from v3_case import read

    case = Case(run, name)
    path = store.root / (run + '.postgres.' + case.key + '.json')
    try:
        row = json.loads(read(store.root, path))
    except (OSError, ValueError):
        raise gate.Refused('PG_RECOVERY_BASELINE_UNAVAILABLE') from None
    gate.require(isinstance(row, dict) and
                 tuple(row.get(k) for k in ('run', 'case', 'container', 'database', 'owner', 'runtime')) ==
                 (run, name, container, case.db, case.owner, case.runtime) and
                 isinstance(row.get('cluster'), str) and CLUSTER.fullmatch(row['cluster']),
                 'PG_RECOVERY_BASELINE_INVALID')
    receipt = row.get('receipt')
    receipt_oids(receipt)
    gate.require((row.get('state'), receipt.get('state')) in
                 (('READY', 'CASE_READY'), ('CLEANED', 'CLEANUP_COMPLETED')) and receipt.get('case') == name,
                 'PG_RECOVERY_BASELINE_INVALID')
    return row['cluster']


def read_pgdata_file(backend, container, relative, size):
    """Read a bounded tar stream. No extraction, link following or helper containers."""
    data = {}
    command = backend.command('cp', f'{container}:{DATA}/{relative}', '-')
    try:
        with subprocess.Popen(command, cwd=lifecycle.ROOT, env=backend.process_env(),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            def capture():
                data['archive'] = process.stdout.read(65537)

            reader = Thread(target=capture, daemon=True)
            reader.start()
            reader.join(15)
            if reader.is_alive() or len(data.get('archive', b'')) > 65536:
                process.kill()
                reader.join(5)
                raise gate.Refused('PG_RECOVERY_PGDATA_UNVERIFIED')
            try:
                gate.require(process.wait(timeout=5) == 0, 'PG_RECOVERY_PGDATA_UNVERIFIED')
            except subprocess.TimeoutExpired:
                process.kill()
                raise
        with tarfile.open(fileobj=BytesIO(data['archive']), mode='r:') as archive:
            members = archive.getmembers()
            gate.require(len(members) == 1 and members[0].isreg() and not members[0].issparse() and
                         members[0].name == relative.rsplit('/', 1)[-1] and members[0].size == size,
                         'PG_RECOVERY_PGDATA_UNVERIFIED')
            return archive.extractfile(members[0]).read()
    except (KeyError, OSError, subprocess.SubprocessError, tarfile.TarError, ValueError):
        raise gate.Refused('PG_RECOVERY_PGDATA_UNVERIFIED') from None


def verify_pgdata(backend, container, cluster):
    gate.require(read_pgdata_file(backend, container, 'PG_VERSION', 3) == b'16\n',
                 'PG_RECOVERY_PGDATA_UNVERIFIED')
    control = read_pgdata_file(backend, container, 'global/pg_control', 8192)
    # The enrolled Docker Desktop PostgreSQL 16 image uses the native little-endian
    # system identifier at the start of pg_control. PostgreSQL validates the file
    # on boot; the authenticated SQL check below verifies the live cluster and OID.
    gate.require(len(control) == 8192 and str(int.from_bytes(control[:8], 'little')) == cluster.split(':')[0],
                 'PG_RECOVERY_PGDATA_IDENTITY_CHANGED')


def check_resources(backend, manifest, state, root):
    run, registered = manifest['run'], manifest['resources']
    container, network = registered['container_id'], registered['network_id']
    volume = registered['volume']['id']
    project = 'label=com.docker.compose.project=' + run
    for selectors, target in ((('ps', '-aq', '--no-trunc'), container),
                              (('network', 'ls', '-q', '--no-trunc'), network),
                              (('volume', 'ls', '-q'), volume)):
        gate.require(backend.call(*selectors, '--filter', project).splitlines() == [target],
                     'PG_RECOVERY_RESOURCE_SET_CHANGED')
    gate.require(not os.path.lexists(root / (run + '.local-intent.json')) and
                 not backend.call('ps', '-aq', '--filter', 'label=ws01.run=' + run),
                 'PG_RECOVERY_HELPER_PRESENT')
    gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
    lifecycle.check_config_contract(manifest, backend)
    gate.require(backend.secret_identities() == manifest['secret_identities'], 'BOOTSTRAP_IDENTITY_CHANGED')
    lifecycle.verify_runtime(manifest, backend, registered)
    if state['Status'] == 'running':
        lifecycle.require_same_resources(registered, backend.snapshot())
    c = backend.inspect_contract('container', container, gate.CONTAINER_FORMAT)
    n = json.loads(backend.call('network', 'inspect', '--format', gate.NETWORK_FORMAT, network))
    v = json.loads(backend.call('volume', 'inspect', '--format', gate.VOLUME_FORMAT, volume))
    name = run + '_test_data'
    gate.require((c.get('id'), c.get('project'), c.get('service'), c.get('image'), c.get('state'),
                  c.get('running'), c.get('mode'), c.get('privileged')) ==
                 (container, run, 'postgres', registered['image_id'], state['Status'],
                  state['Running'], name, False) and c.get('host_ports') in (None, {}) and
                 isinstance(c.get('ports'), dict) and all(p in (None, []) for p in c['ports'].values()),
                 'PG_RECOVERY_CONTAINER_CHANGED')
    gate.require(lifecycle.normalized_mounts(c.get('mounts')) ==
                 lifecycle.normalized_mounts(registered['mounts']), 'PG_RECOVERY_MOUNTS_CHANGED')
    gate.require((v.get('name'), v.get('project'), v.get('logical'), v.get('driver')) ==
                 (volume, run, 'test_postgres_data', 'local') and
                 backend.call('volume', 'inspect', '--format', '{{.CreatedAt}}', volume) ==
                 registered['volume']['created_at'], 'PG_RECOVERY_VOLUME_CHANGED')
    members, networks = n.get('containers'), c.get('networks')
    gate.require((n.get('id'), n.get('name'), n.get('project'), n.get('logical'), n.get('internal'),
                  n.get('driver')) == (network, name, run, 'test_data', True, 'bridge') and
                 isinstance(networks, dict) and set(networks) == {name} and
                 isinstance(networks[name], dict) and networks[name].get('NetworkID') == network and
                 isinstance(members, dict), 'PG_RECOVERY_NETWORK_CHANGED')
    if state['Status'] == 'exited':
        gate.require(networks[name].get('EndpointID') == '' and not members, 'PG_RECOVERY_NETWORK_CHANGED')
    else:
        gate.require(set(members) == {container}, 'PG_RECOVERY_NETWORK_CHANGED')


def stopped_stamp(state):
    return {k: state[k] for k in ('Status', 'ExitCode', 'StartedAt', 'FinishedAt')}


def reconcile(journal, binding, cluster, clean, inspect, check, probe, dispatch, verify):
    """Executed under the Run lock. A DISPATCHING record is never dispatched again."""
    rows = journal.load()
    gate.require(journal.control['handoff'] is None, 'PG_RECOVERY_HANDOFF_ACTIVE')
    record = rows[-1] if rows else None
    state = inspect()
    check(state)
    gate.require(all(journal.control['binding'][key] == binding[key] for key in BINDING),
                 'PG_RECOVERY_BINDING_CHANGED')
    decision = journal.reviews.get(record['recovery_id'], {}) if record else {}
    closed = decision.get('decision') == 'CLOSED_NOT_DISPATCHED'
    if record is None or record['recovery_id'] != binding['recovery_id']:
        gate.require(record is None or record['phase'] == 'VERIFIED' or closed, 'POSTGRES_RUN_RECOVERY_PENDING')
        gate.require(not closed or decision['replacement_recovery_id'] == binding['recovery_id'],
                     'PG_RECOVERY_REPLACEMENT_NOT_APPROVED')
        gate.require(not any(row['recovery_id'] == binding['recovery_id'] for row in rows),
                     'PG_RECOVERY_ID_ALREADY_USED')
        gate.require(state['Status'] == 'exited' and
                     (record is None or (closed and stopped_stamp(state) == record['before']) or
                      state['StartedAt'] == record.get('verified_started_at')),
                     'PG_RECOVERY_STOP_NOT_ATTESTED')
        allowed = approval(binding, state, clean)
        probe()
        record = dict(binding, version=1, expected_cluster=cluster, authorization=allowed, phase='INTENT',
                      before=stopped_stamp(state), started_at=now(), dispatch='not_sent')
        rows.append(record)
        journal.save(rows)
        decision = {}
    gate.require(decision.get('decision') not in ('CLOSED_NOT_DISPATCHED', 'QUARANTINED_UNRESOLVED'),
                 'PG_RECOVERY_REVIEW_BLOCKED')
    gate.require(all(record.get(k) == v for k, v in binding.items()) and
                 record.get('expected_cluster') == cluster, 'PG_RECOVERY_BINDING_CHANGED')
    before = record['before']
    gate.require(approval(binding, before, clean) == record.get('authorization'),
                 'PG_RECOVERY_APPROVAL_CHANGED')
    if record['phase'] == 'INTENT':
        gate.require(stopped_stamp(state) == before, 'PG_RECOVERY_STOP_CHANGED')
        probe()
        state = inspect()
        check(state)
        gate.require(stopped_stamp(state) == before, 'PG_RECOVERY_STOP_CHANGED')
        record.update(phase='DISPATCHING', dispatch='unknown', dispatch_at=now())
        record['dispatch_intent_sha256'] = digest(encoded(dispatch_intent(record)))
        journal.save(rows)
        dispatch()
        record.update(phase='DISPATCH_RETURNED', dispatch='returned', dispatch_returned_at=now())
        journal.save(rows)
        state = inspect()
        check(state)
    try:
        gate.require(record['phase'] != 'DISPATCHING' or decision.get('decision') == 'DISPATCH_CONFIRMED',
                     'PG_RECOVERY_DISPATCH_UNCERTAIN')
        gate.require(state['Status'] == 'running' and timestamp(state['StartedAt']) > timestamp(before['FinishedAt']),
                     'PG_RECOVERY_DISPATCH_UNCERTAIN')
        if record['phase'] == 'VERIFIED':
            gate.require(state['StartedAt'] == record['verified_started_at'], 'PG_RECOVERY_BOOT_NOT_VERIFIED')
        if decision.get('decision') == 'DISPATCH_CONFIRMED':
            gate.require(state['StartedAt'] == decision['observed_boot'], 'PG_RECOVERY_REVIEW_STATE_CHANGED')
        check_result = verify(state['StartedAt'])
        gate.require(check_result == cluster, 'PG_RECOVERY_CLUSTER_CHANGED')
    except gate.Refused as exc:
        if record['phase'] != 'VERIFIED':
            record.update(last_verification_error=lifecycle.error_code(exc), last_checked_at=now(),
                          last_health=(state.get('Health') or {}).get('Status'))
            journal.save(rows)
        raise
    if record['phase'] != 'VERIFIED':
        record.update(phase='VERIFIED', dispatch='start_observed', health='healthy', cluster=cluster,
                      verification='IDENTITY_MATCHED',
                      system_identifier=cluster.split(':')[0], control_database_oid=int(cluster.split(':')[1]),
                      verified_started_at=state['StartedAt'], completed_at=now())
        journal.save(rows)
    return record


def recover(run, context, container, manifest_sha256, recovery_id, baseline_case, *, clean=False, action='recover'):
    from postgres_local_entry import verify_bootstrap_acl
    from postgres_local_lock import run_lock
    from postgres_run_recovery import RUN as LEGACY_RECOVERY_RUN
    from postgres_v3_case import admin_query

    gate.require(run != LEGACY_RECOVERY_RUN and context == 'desktop-linux' and lifecycle.HEX64.fullmatch(container) and
                 lifecycle.HEX64.fullmatch(manifest_sha256) and RECOVERY_ID.fullmatch(recovery_id),
                 'PG_RECOVERY_SCOPE_INVALID')
    store = lifecycle.ManifestStore()
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        stack.enter_context(run_lock(store, run))
        path = store.path(run)
        stack.enter_context(run_inputs.guard(path))
        gate.require(lifecycle.digest(path) == manifest_sha256, 'MANIFEST_DIGEST_CHANGED')
        manifest = store.read(run)
        lifecycle.require_reliable_locked_manifest(manifest, run, context)
        lifecycle.require_manifest(manifest, run, context, 'RUN_READY')
        gate.require(manifest['version'] == 3 and manifest['service'] == 'postgres' and
                     manifest.get('postgres_local_cases') is True and 'parent_run' not in manifest and
                     'postgres_run_recovery' not in manifest and manifest['resources']['container_id'] == container,
                     'PG_RECOVERY_SCOPE_INVALID')
        cluster = historical_cluster(store, run, baseline_case, container)
        backend = lifecycle.Docker(context, 'postgres', run)
        lifecycle.bind_inputs(stack, store, manifest, backend)
        bootstrap = lifecycle.ROOT / '.ws01-secrets' / run / 'postgres/bootstrap.password'
        run_inputs.pin_parents(stack, bootstrap)
        stack.enter_context(run_inputs.guard(bootstrap))
        verify_bootstrap_acl(bootstrap.parent, bootstrap, allow_protected=True)
        binding = dict(run=run, recovery_id=recovery_id, context=context, container=container,
                       engine=manifest['identity']['engine'], manifest_sha256=manifest_sha256,
                       baseline_case=baseline_case)

        def inspect():
            return state_of(backend, container)

        def check(state):
            gate.require(lifecycle.digest(path) == manifest_sha256, 'MANIFEST_DIGEST_CHANGED')
            check_resources(backend, manifest, state, store.root)

        def verify(started):
            deadline = time.monotonic() + 60
            while True:
                state = inspect()
                gate.require(state['Status'] == 'running' and state['StartedAt'] == started,
                             'PG_RECOVERY_BOOT_CHANGED')
                health = (state.get('Health') or {}).get('Status')
                if health == 'healthy':
                    break
                gate.require(health == 'starting' and time.monotonic() < deadline,
                             'PG_RECOVERY_HEALTH_FAILED')
                time.sleep(1)
            check(state)
            actual = admin_query(backend, container,
                                 "SELECT system_identifier::text || ':' || oid::text FROM pg_control_system(), "
                                 "pg_database WHERE datname=current_database()")
            after = inspect()
            check(after)
            gate.require(after['Status'] == 'running' and after['StartedAt'] == started and
                         (after.get('Health') or {}).get('Status') == 'healthy', 'PG_RECOVERY_BOOT_CHANGED')
            return actual

        journal = Journal(store, run)
        if action != 'recover':
            state = inspect()
            check(state)
            fixed = {key: binding[key] for key in BINDING}
            if action == 'enroll':
                gate.require(state['Status'] == 'exited', 'PG_RECOVERY_ENROLLMENT_REQUIRES_STOP')
                verify_pgdata(backend, container, cluster)
                journal.enroll(fixed)
                return {'run': run, 'status': 'ENROLLED'}
            gate.require(action == 'review', 'PG_RECOVERY_ACTION_INVALID')
            rows = journal.load()
            gate.require(journal.control['handoff'] is None, 'PG_RECOVERY_HANDOFF_ACTIVE')
            target = next((row for row in rows if row['recovery_id'] == recovery_id), None)
            gate.require(journal.control['binding'] == fixed and target is not None and
                         target['expected_cluster'] == cluster,
                         'PG_RECOVERY_REVIEW_BINDING_CHANGED')
            if recovery_id in journal.reviews:
                return journal.reviews[recovery_id]
            gate.require(target is rows[-1], 'PG_RECOVERY_REVIEW_NOT_PENDING')
            return journal.review(rows, state)
        return reconcile(journal, binding, cluster, clean, inspect, check,
                         lambda: verify_pgdata(backend, container, cluster),
                         lambda: lifecycle.plan_mutation(backend, container)(lambda: None), verify)
