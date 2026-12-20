"""Recovery exercises use only a fake Docker backend and an isolated state directory."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
import copy
import json
from io import BytesIO
import tarfile
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import gate
import lifecycle as life
import postgres_local_entry
import postgres_recovery as recovery
import postgres_recovery_records as records
import postgres_coordination as coordination
import run_inputs
import v3_case
from postgres_case import Case
from test_postgres_coordination import isolated_binding, process


RUN = 'ws01st' + '1' * 24
CID, NET = '2' * 64, '3' * 64
VOL, IMAGE = RUN + '_test_postgres_data', 'sha256:' + '4' * 64
CLUSTER = '7720865596702298146:16384'
IDENTITY = dict(context='desktop-linux', engine='fake-engine', endpoint_sha256='5' * 64)
BOOT = '2026-12-19T10:00:00.000000001Z'
STOP = '2026-12-19T11:00:00Z'
RECOVERED = '2026-12-19T11:00:00.000000001Z'


@pytest.fixture
def rig(tmp_path, monkeypatch):
    class Backend:
        def __init__(self):
            self.state = dict(Status='exited', Running=False, Dead=False, OOMKilled=False,
                              Paused=False, Restarting=False, Error='', ExitCode=0,
                              StartedAt=BOOT, FinishedAt=STOP)
            self.resources = dict(container_id=CID, image_id=IMAGE, network_id=NET, mounts=[],
                                  networks=[RUN + '_test_data'],
                                  volume=dict(id=VOL, created_at='volume-created'))
            self.container_ids = CID
            self.helpers = ''
            self.identity = Mock(return_value=IDENTITY)
            self.secret_identities = Mock(return_value={'bootstrap.password': {'device': 1, 'inode': 2}})
            self.start = Mock(side_effect=self.boot)
            self.probe = Mock(return_value=CLUSTER)
            self.network_id = NET
            self.volume = VOL
            self.calls = []

        def inspect_contract(self, kind, container, fmt):
            assert (kind, container) == ('container', CID)
            if fmt == '{{json .State}}':
                return dict(self.state)
            assert fmt == gate.CONTAINER_FORMAT
            return dict(id=self.resources['container_id'], project=RUN, service='postgres', image=IMAGE,
                        state=self.state['Status'], running=self.state['Running'], privileged=False,
                        mode=RUN + '_test_data', host_ports={}, ports={}, mounts=self.resources['mounts'],
                        networks={RUN + '_test_data': dict(NetworkID=self.network_id,
                                  EndpointID='runtime-endpoint' if self.state['Running'] else '')})

        def boot(self):
            self.state.update(Status='running', Running=True, StartedAt=RECOVERED,
                              FinishedAt='0001-01-01T00:00:00Z', ExitCode=0, Health={'Status': 'healthy'})

        def call(self, *args):
            self.calls.append(args)
            if args[0] == 'ps':
                return self.helpers if args[-1].startswith('label=ws01.run=') else self.container_ids
            if args[1] == 'ls':
                return self.network_id if args[0] == 'network' else self.volume
            if args[:2] == ('network', 'inspect'):
                return json.dumps(dict(id=self.network_id, name=RUN + '_test_data', project=RUN,
                                       logical='test_data', internal=True, driver='bridge',
                                       containers={CID: {}} if self.state['Running'] else {}))
            if args[:2] == ('volume', 'inspect'):
                if args[-2] == '{{.CreatedAt}}':
                    return self.resources['volume']['created_at']
                return json.dumps(dict(name=self.volume, project=RUN, logical='test_postgres_data', driver='local'))
            if args[:2] == ('exec', CID):
                return self.probe()
            raise AssertionError(args)

        def snapshot(self):
            return self.resources

        def target_state(self, container):
            return dict(id=container, project=RUN, service='postgres')

        def mutation(self, container):
            assert container == CID
            return lambda mark: (mark(), self.start())

    private = tmp_path / 'private'
    private.mkdir()
    store, backend = life.ManifestStore(private), Backend()
    shared = isolated_binding(tmp_path / 'coordination')
    monkeypatch.setattr(coordination, 'COORDINATION', {RUN: shared})
    monkeypatch.setattr(recovery, 'now', lambda: '2026-12-19T11:01:00Z' if backend.state['Running'] else STOP)
    manifest = dict(run=RUN, project=RUN, version=3, service='postgres', state='RUN_READY',
                    postgres_local_cases=True, identity=IDENTITY, resources=copy.deepcopy(backend.resources),
                    secret_identities=backend.secret_identities())
    path = store.path(RUN)
    path.write_text(json.dumps(manifest))
    digest = life.digest(path)
    monkeypatch.setattr(life, 'ManifestStore', lambda: store)
    monkeypatch.setattr(life, 'pin_state_root', Mock())
    monkeypatch.setattr(life, 'bind_inputs', Mock())
    monkeypatch.setattr(life, 'require_reliable_locked_manifest', Mock())
    monkeypatch.setattr(life, 'verify_runtime', Mock())
    monkeypatch.setattr(life, 'check_config_contract', Mock())
    monkeypatch.setattr(life, 'Docker', Mock(return_value=backend))
    monkeypatch.setattr(run_inputs, 'state_acl', Mock())
    monkeypatch.setattr(run_inputs, 'guard', lambda path: nullcontext())
    monkeypatch.setattr(run_inputs, 'pin_parents', Mock())
    monkeypatch.setattr(postgres_local_entry, 'verify_bootstrap_acl', Mock())
    monkeypatch.setattr(recovery, 'historical_cluster', Mock(return_value=CLUSTER))
    offline = Mock(side_effect=lambda b, c, name, size: b'16\n' if size == 3 else
                   int(CLUSTER.split(':')[0]).to_bytes(8, 'little') + bytes(8184))
    monkeypatch.setattr(recovery, 'read_pgdata_file', offline)

    def invoke(recovery_id='test-01', clean=True, picked_container=CID, manifest_sha=digest, action='recover'):
        return recovery.recover(RUN, 'desktop-linux', picked_container, manifest_sha,
                                recovery_id, 'historical', clean=clean, action=action)

    journal = recovery.Journal(store, RUN)
    binding = dict(run=RUN, engine=IDENTITY['engine'], container=CID, manifest_sha256=digest)
    monkeypatch.setattr(records, 'ENROLLMENTS', {records.binding_tuple(binding): 'synthetic-registration'})
    journal.enroll(binding)
    return SimpleNamespace(backend=backend, path=path, digest=digest, store=store, invoke=invoke,
                           offline=offline, journal=journal)


def test_clean_recovery_preserves_manifest_and_is_idempotent(rig):
    first = rig.invoke()
    assert first == rig.invoke() == rig.journal.load()[0]
    assert (first['phase'], first['health'], first['system_identifier'], first['control_database_oid']) == (
        'VERIFIED', 'healthy', CLUSTER.split(':')[0], 16384,
    )
    assert life.digest(rig.path) == rig.digest
    rig.backend.start.assert_called_once()
    assert all(command[0] in ('ps', 'network', 'volume', 'exec') for command in rig.backend.calls)


@pytest.mark.parametrize('fault,code', [
    ('engine', 'DOCKER_IDENTITY_CHANGED'),
    ('container', 'PG_RECOVERY_SCOPE_INVALID'),
    ('replacement', 'PG_RECOVERY_RESOURCE_SET_CHANGED'),
    ('network', 'PG_RECOVERY_RESOURCE_SET_CHANGED'),
    ('volume', 'PG_RECOVERY_RESOURCE_SET_CHANGED'),
    ('volume-created', 'PG_RECOVERY_VOLUME_CHANGED'),
    ('manifest', 'MANIFEST_DIGEST_CHANGED'),
    ('pgdata', 'PG_RECOVERY_PGDATA_UNVERIFIED'),
    ('disk-cluster', 'PG_RECOVERY_PGDATA_IDENTITY_CHANGED'),
    ('helpers', 'PG_RECOVERY_HELPER_PRESENT'),
    ('bootstrap', 'BOOTSTRAP_IDENTITY_CHANGED'),
])
def test_identity_failures_never_dispatch(rig, fault, code):
    backend = rig.backend
    kwargs = {}
    if fault == 'engine':
        backend.identity.return_value = dict(IDENTITY, engine='wrong')
    elif fault == 'container':
        kwargs['picked_container'] = '9' * 64
    elif fault == 'replacement':
        backend.container_ids = '9' * 64
    elif fault == 'network':
        backend.network_id = '9' * 64
    elif fault == 'volume':
        backend.volume = 'same-label-new-volume'
    elif fault == 'volume-created':
        backend.resources['volume']['created_at'] = 'replaced'
    elif fault == 'manifest':
        rig.path.write_bytes(rig.path.read_bytes() + b' ')
    elif fault == 'pgdata':
        rig.offline.side_effect = None
        rig.offline.return_value = b''
    elif fault == 'disk-cluster':
        rig.offline.side_effect = lambda b, c, name, size: b'16\n' if size == 3 else bytes(size)
    elif fault == 'helpers':
        backend.helpers = 'unknown-helper'
    elif fault == 'bootstrap':
        backend.secret_identities.return_value = {}
    with pytest.raises(gate.Refused, match=code):
        rig.invoke(**kwargs)
    backend.start.assert_not_called()
    assert not rig.journal.load()


def test_clean_recovery_requires_explicit_approval(rig):
    with pytest.raises(gate.Refused, match='PG_RECOVERY_APPROVAL_REQUIRED'):
        rig.invoke(clean=False)
    rig.backend.start.assert_not_called()


def test_exit_255_requires_exact_reviewed_binding(rig, monkeypatch):
    rig.backend.state['ExitCode'] = 255
    binding = (RUN, 'test-01', IDENTITY['engine'], CID, rig.digest, 255, STOP)
    wrong_stop = (*binding[:-1], BOOT)
    monkeypatch.setattr(recovery, 'ABNORMAL_APPROVALS', {wrong_stop: 'irrelevant-approval'})
    with pytest.raises(gate.Refused, match='PG_RECOVERY_ABNORMAL_NOT_APPROVED'):
        rig.invoke()
    rig.backend.start.assert_not_called()
    monkeypatch.setattr(recovery, 'ABNORMAL_APPROVALS', {binding: 'synthetic-review-01'})
    assert rig.invoke(clean=False)['authorization'] == 'synthetic-review-01'
    rig.backend.start.assert_called_once()


def test_interrupted_intent_resumes_and_case_is_blocked_until_verified(rig, monkeypatch):
    save = recovery.Journal.save

    def interrupted(journal, rows):
        save(journal, rows)
        if rows[-1]['phase'] == 'INTENT':
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(recovery.Journal, 'save', interrupted)
        with pytest.raises(KeyboardInterrupt):
            rig.invoke()
    rig.backend.start.assert_not_called()
    for operation in ('provision', 'verify', 'cleanup'):
        with pytest.raises(gate.Refused, match='POSTGRES_RUN_RECOVERY_PENDING'):
            v3_case.execute(RUN, 'testcase', operation, 'desktop-linux')
    from postgres_local_attestation import verified_run
    with pytest.raises(gate.Refused, match='POSTGRES_RUN_RECOVERY_PENDING'):
        with verified_run(RUN, 'testcase', rig.digest, (1, 2), store=rig.store):
            pytest.fail('must not release credentials')
    assert rig.invoke()['phase'] == 'VERIFIED'
    rig.backend.start.assert_called_once()


@pytest.mark.parametrize('booted', [False, True])
def test_interrupted_dispatch_is_never_repeated(rig, monkeypatch, booted):
    def crash():
        if booted:
            rig.backend.boot()
        raise KeyboardInterrupt

    rig.backend.start.side_effect = crash
    with pytest.raises(KeyboardInterrupt):
        rig.invoke()
    assert rig.journal.load()[0]['phase'] == 'DISPATCHING'
    if booted:
        with pytest.raises(gate.Refused, match='PG_RECOVERY_DISPATCH_UNCERTAIN'):
            rig.invoke()
        row, = rig.journal.load()
        key = (*records.binding_tuple(row), row['recovery_id'], row['dispatch_intent_sha256'])
        monkeypatch.setattr(records, 'REVIEWS', {key: review_approval('DISPATCH_CONFIRMED')})
        rig.invoke(action='review')
        assert rig.invoke()['phase'] == 'VERIFIED'
    else:
        with pytest.raises(gate.Refused, match='PG_RECOVERY_DISPATCH_UNCERTAIN'):
            rig.invoke()
        with pytest.raises(gate.Refused, match='POSTGRES_RUN_RECOVERY_PENDING'):
            recovery.require_ready(rig.store, RUN)
    rig.backend.start.assert_called_once()


@pytest.mark.parametrize('failure', ['health', 'cluster'])
def test_failed_verification_keeps_case_gate_closed(rig, failure):
    if failure == 'health':
        def unhealthy():
            rig.backend.boot()
            rig.backend.state['Health']['Status'] = 'unhealthy'
        rig.backend.start.side_effect = unhealthy
        expected = 'PG_RECOVERY_HEALTH_FAILED'
    else:
        rig.backend.probe.return_value = CLUSTER.split(':')[0] + ':123'
        expected = 'PG_RECOVERY_CLUSTER_CHANGED'
    with pytest.raises(gate.Refused, match=expected):
        rig.invoke()
    assert rig.journal.load()[0]['last_verification_error'] == expected
    with pytest.raises(gate.Refused, match='POSTGRES_RUN_RECOVERY_PENDING'):
        recovery.require_ready(rig.store, RUN)
    assert life.digest(rig.path) == rig.digest


def test_health_timeout_keeps_intent_pending(rig, monkeypatch):
    def starting():
        rig.backend.boot()
        rig.backend.state['Health']['Status'] = 'starting'

    rig.backend.start.side_effect = starting
    ties = iter((0, 61))
    monkeypatch.setattr(recovery, 'time', SimpleNamespace(monotonic=lambda: next(ties)))
    with pytest.raises(gate.Refused, match='PG_RECOVERY_HEALTH_FAILED'):
        rig.invoke()
    row, = rig.journal.load()
    assert row['phase'] == 'DISPATCH_RETURNED' and row['last_health'] == 'starting'
    with pytest.raises(gate.Refused, match='POSTGRES_RUN_RECOVERY_PENDING'):
        recovery.require_ready(rig.store, RUN)
    rig.backend.start.assert_called_once()


def test_completed_recovery_cannot_authorize_another_boot(rig):
    rig.invoke()
    rig.backend.state['StartedAt'] = '2026-12-20T00:00:00Z'
    with pytest.raises(gate.Refused, match='PG_RECOVERY_BOOT_NOT_VERIFIED'):
        recovery.require_ready(rig.store, RUN, backend=rig.backend, container=CID, manifest_sha256=rig.digest)
    with pytest.raises(gate.Refused, match='PG_RECOVERY_BOOT_NOT_VERIFIED'):
        rig.invoke()
    rig.backend.start.assert_called_once()


def test_baseline_comes_from_bound_historical_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(run_inputs, 'state_acl', Mock())
    monkeypatch.setattr(run_inputs, 'guard', lambda path: nullcontext())
    store, case = SimpleNamespace(root=tmp_path), Case(RUN, 'historical')
    path = tmp_path / (RUN + '.postgres.' + case.key + '.json')
    row = dict(run=RUN, case=case.case_id, container=CID, database=case.db, owner=case.owner,
               runtime=case.runtime, state='CLEANED', cluster=CLUSTER,
               receipt=dict(case=case.case_id, state='CLEANUP_COMPLETED',
                            database_oid=10, owner_oid=11, runtime_oid=12))
    path.write_text(json.dumps(row))
    assert recovery.historical_cluster(store, RUN, case.case_id, CID) == CLUSTER
    with pytest.raises(gate.Refused, match='PG_RECOVERY_BASELINE_INVALID'):
        recovery.historical_cluster(store, RUN, case.case_id, '9' * 64)


def test_cli_reports_missing_win32_dependency(monkeypatch, capsys):
    import sys

    monkeypatch.setitem(sys.modules, 'pywintypes', None)
    monkeypatch.setattr(sys, 'argv', ['lifecycle.py', 'check-state-root'])
    pin = Mock()
    monkeypatch.setattr(life, 'pin_state_root', pin)
    assert life.main() == 1
    assert 'WS01_HOST_PYWIN32_UNAVAILABLE' in capsys.readouterr().err
    pin.assert_not_called()


@pytest.mark.parametrize('kind', ['file', 'symlink', 'extra-member'])
def test_pgdata_probe_accepts_only_one_fixed_regular_file(kind, monkeypatch):
    data = BytesIO()
    with tarfile.open(fileobj=data, mode='w') as archive:
        entry = tarfile.TarInfo('PG_VERSION')
        if kind == 'symlink':
            entry.type = tarfile.SYMTYPE
            entry.linkname = '/external'
            archive.addfile(entry)
        else:
            entry.size = 3
            archive.addfile(entry, BytesIO(b'16\n'))
        if kind == 'extra-member':
            archive.addfile(tarfile.TarInfo('unexpected'))
    process = SimpleNamespace(stdout=BytesIO(data.getvalue()), wait=Mock(return_value=0))
    reader = Mock(return_value=nullcontext(process))
    monkeypatch.setattr(recovery.subprocess, 'Popen', reader)
    backend = SimpleNamespace(command=Mock(return_value=['synthetic-docker']), process_env=lambda: {})
    if kind == 'file':
        assert recovery.read_pgdata_file(backend, CID, 'PG_VERSION', 3) == b'16\n'
    else:
        with pytest.raises(gate.Refused, match='PG_RECOVERY_PGDATA_UNVERIFIED'):
            recovery.read_pgdata_file(backend, CID, 'PG_VERSION', 3)
    backend.command.assert_called_once_with('cp', f'{CID}:{recovery.DATA}/PG_VERSION', '-')


def test_concurrent_requests_are_serialized_by_run_lock(rig):
    entered, release = Event(), Event()

    def pause():
        entered.set()
        assert release.wait(5)
        rig.backend.boot()

    rig.backend.start.side_effect = pause
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(rig.invoke)
        try:
            assert entered.wait(5)
            with pytest.raises(gate.Refused, match='RUN_LOCKED_OR_INTERRUPTED'):
                pool.submit(rig.invoke).result(timeout=5)
        finally:
            release.set()
        assert first.result(timeout=5)['phase'] == 'VERIFIED'
    rig.backend.start.assert_called_once()


def pending_batch(rig, monkeypatch, *, running=False):
    save = records.Journal.save

    def terminate_after_intent(journal, rows):
        save(journal, rows)
        if rows[-1]['phase'] == 'DISPATCHING':
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(records.Journal, 'save', terminate_after_intent)
        with pytest.raises(KeyboardInterrupt):
            rig.invoke()
    if running:
        rig.backend.boot()
    row = rig.journal.load()[-1]
    return row, (*records.binding_tuple(row), row['recovery_id'], row['dispatch_intent_sha256'])


def review_approval(decision):
    return dict(decision=decision, reviewer='synthetic-reviewer', approval='synthetic-approval',
                basis='synthetic captured dispatch evidence', evidence_sha256='a' * 64, approved_at=STOP,
                observed_boot=RECOVERED if decision == 'DISPATCH_CONFIRMED' else None,
                replacement_recovery_id='test-02' if decision == 'CLOSED_NOT_DISPATCHED' else None)


@pytest.mark.parametrize('decision', sorted(records.DECISIONS))
def test_review_disposition_preserves_original_intent(rig, monkeypatch, decision):
    row, key = pending_batch(rig, monkeypatch, running=decision == 'DISPATCH_CONFIRMED')
    path = rig.journal.artifact('intent', row['recovery_id'])
    original = path.read_bytes()
    with pytest.raises(gate.Refused, match='PG_RECOVERY_REVIEW_NOT_APPROVED'):
        rig.invoke(action='review')
    monkeypatch.setattr(records, 'REVIEWS', {key: review_approval(decision)})
    assert rig.invoke(action='review') == rig.invoke(action='review') == review_approval(decision)
    assert path.read_bytes() == original
    assert rig.journal.load()[-1] == row
    if decision == 'CLOSED_NOT_DISPATCHED':
        with pytest.raises(gate.Refused, match='PG_RECOVERY_REPLACEMENT_NOT_APPROVED'):
            rig.invoke('unapproved-retry')
        assert rig.invoke('test-02')['phase'] == 'VERIFIED'
        assert rig.journal.load()[0] == row
        rig.backend.start.assert_called_once()
    elif decision == 'DISPATCH_CONFIRMED':
        assert rig.invoke()['phase'] == 'VERIFIED'
        rig.backend.start.assert_not_called()
    else:
        with pytest.raises(gate.Refused, match='PG_RECOVERY_REVIEW_BLOCKED'):
            rig.invoke()
        with pytest.raises(gate.Refused, match='POSTGRES_RUN_RECOVERY_PENDING'):
            recovery.require_ready(rig.store, RUN)
        rig.backend.start.assert_not_called()
    assert path.read_bytes() == original


@pytest.mark.parametrize('field', [0, 3])
def test_review_cannot_use_wrong_binding(rig, monkeypatch, field):
    _, key = pending_batch(rig, monkeypatch)
    wrong = list(key)
    wrong[field] = 'different-run-or-manifest'
    monkeypatch.setattr(records, 'REVIEWS', {tuple(wrong): review_approval('CLOSED_NOT_DISPATCHED')})
    with pytest.raises(gate.Refused, match='PG_RECOVERY_REVIEW_NOT_APPROVED'):
        rig.invoke(action='review')
    rig.backend.start.assert_not_called()


@pytest.mark.parametrize('fault', [
    'journal-missing', 'index-missing', 'json', 'truncated', 'unknown-version', 'duplicate-id',
    'missing-field', 'wrong-type', 'bad-time', 'empty', 'index-mismatch', 'manifest-digest', 'artifact-missing',
    'wrong-authorization', 'missing-dispatch-evidence',
])
def test_invalid_recovery_state_keeps_case_gate_closed(rig, fault):
    rig.invoke()
    index = json.loads(rig.journal.index.read_bytes())
    doc = json.loads(rig.journal.path.read_bytes())
    row = doc['rows'][0]
    if fault == 'journal-missing':
        rig.journal.path.unlink()
    elif fault == 'index-missing':
        rig.journal.index.unlink()
    elif fault in ('json', 'truncated'):
        rig.journal.path.write_bytes(b'garbage' if fault == 'json' else b'{"rows":[{')
    elif fault == 'index-mismatch':
        index['journal_sha256'] = 'f' * 64
        rig.journal.index.write_bytes(records.encoded(index))
    elif fault == 'manifest-digest':
        rig.path.write_bytes(rig.path.read_bytes() + b' ')
    elif fault == 'artifact-missing':
        rig.journal.artifact('intent', row['recovery_id']).unlink()
    else:
        if fault == 'unknown-version':
            row['version'] = 2
        elif fault == 'duplicate-id':
            doc['rows'].append(row.copy())
        elif fault == 'missing-field':
            del row['control_database_oid']
        elif fault == 'wrong-type':
            row['control_database_oid'] = '16384'
        elif fault == 'bad-time':
            row['completed_at'] = BOOT
        elif fault == 'wrong-authorization':
            row['authorization'] = 'different-approval'
        elif fault == 'missing-dispatch-evidence':
            del row['dispatch_returned_at']
        elif fault == 'empty':
            doc = {}
        rig.journal.path.write_bytes(records.encoded(doc))
        index['journal_sha256'] = records.digest(records.encoded(doc))
        rig.journal.index.write_bytes(records.encoded(index))
    with pytest.raises(gate.Refused):
        recovery.require_ready(rig.store, RUN)
    with pytest.raises(gate.Refused):
        v3_case.execute(RUN, 'fixture', 'provision', 'desktop-linux')
    rig.backend.start.assert_called_once()


def test_no_automatic_enrollment_of_historical_run(rig, monkeypatch):
    rig.journal.index.unlink()
    rig.journal.path.unlink()
    monkeypatch.setattr(records, 'ENROLLMENTS', {})
    with pytest.raises(gate.Refused, match='PG_RECOVERY_CONTROL_UNAVAILABLE'):
        rig.invoke()
    with pytest.raises(gate.Refused, match='PG_RECOVERY_ENROLLMENT_NOT_APPROVED'):
        rig.invoke(action='enroll')
    rig.backend.start.assert_not_called()


@pytest.fixture
def broker(rig, tmp_path, monkeypatch):
    from secret_broker import Registry
    from secret_broker_windows import recovery_access

    # The installed service SID is unavailable. Both test actors use the host
    # token, but contend on the real native per-Run lock.
    native_lock = coordination.lock
    monkeypatch.setattr(coordination, 'lock', lambda binding, *, role: native_lock(binding, role='host'))

    path = tmp_path / 'synthetic-broker.sqlite3'
    actor = 'synthetic-sid'
    Registry.initialize(path, bytes, '127.0.0.1')
    registry = Registry(path, bytes, {RUN: [actor]})
    fields = dict(run=RUN, case_id='case-a')
    credential = registry.dispatch(actor, 'reserve', fields)['credential_id']
    fields['credential_id'] = credential
    assert registry.dispatch(actor, 'activate', fields)['status'] == 'ACTIVE'
    old = registry.dispatch(actor, 'issue', dict(fields, container_id='7' * 64))
    registry = Registry(path, bytes, {RUN: [actor]}, recovery_access=recovery_access)

    def issue(scope=None, who=actor):
        return registry.dispatch(who, 'issue', dict(fields, container_id='7' * 64),
                                 delivery_scope=scope)

    def password(scope=None, fingerprint=old['fingerprint']):
        return registry.dispatch(fingerprint, 'password', {}, runtime=True, delivery_scope=scope)

    return SimpleNamespace(issue=issue, password=password, registry=registry, actor=actor, fields=fields)


@pytest.mark.parametrize('operation', ['issue', 'password', 'verifier', 'activate', 'reserve'])
def test_broker_denies_pending_and_damaged_state_then_allows_verified(rig, broker, monkeypatch, operation):
    def request():
        if operation in ('issue', 'password'):
            return getattr(broker, operation)()
        fields = broker.fields if operation != 'reserve' else dict(run=RUN, case_id='new-case')
        return broker.registry.dispatch(broker.actor, operation, fields)

    _, key = pending_batch(rig, monkeypatch, running=True)
    assert request() == {'status': 'DENIED'}
    monkeypatch.setattr(records, 'REVIEWS', {key: review_approval('DISPATCH_CONFIRMED')})
    rig.invoke(action='review')
    rig.invoke()
    journal = rig.journal.path.read_bytes()
    index = rig.journal.index.read_bytes()
    rig.journal.path.write_bytes(b'{')
    assert request() == {'status': 'DENIED'}
    rig.journal.path.write_bytes(journal)
    rig.journal.index.unlink()
    assert request() == {'status': 'DENIED'}
    coordination.publish(rig.journal.coordination, rig.journal.index, index, new=True)
    assert request()['status'] == ('RESERVED' if operation == 'reserve' else 'ACTIVE')


def test_broker_retains_grant_and_runtime_identity_checks(rig, broker):
    rig.invoke()
    assert broker.issue(who='unexpected-actor') == {'status': 'DENIED'}
    assert broker.password(fingerprint='f' * 64) == {'status': 'DENIED'}
    broker.registry.grants.clear()
    assert broker.password() == {'status': 'DENIED'}


@pytest.mark.parametrize('operation', ['issue', 'password'])
def test_broker_holds_recovery_lock_through_delivery(rig, broker, operation):
    rig.invoke()
    with ExitStack() as response_in_flight:
        assert getattr(broker, operation)(response_in_flight)['status'] == 'ACTIVE'
        with process(rig.journal.coordination) as child:
            assert 'RUN_LOCKED_OR_INTERRUPTED' in child.communicate(timeout=10)[0]
        with ThreadPoolExecutor(1) as pool:
            candidate = pool.submit(rig.invoke)
            with pytest.raises(gate.Refused, match='RUN_LOCKED_OR_INTERRUPTED'):
                candidate.result(timeout=5)
    assert rig.invoke()['phase'] == 'VERIFIED'
    rig.backend.start.assert_called_once()


@pytest.mark.parametrize('operation', ['issue', 'password'])
def test_broker_refuses_when_recovery_holds_run_lock(rig, broker, operation):
    entered, release = Event(), Event()

    def pause():
        entered.set()
        assert release.wait(5)
        rig.backend.boot()

    rig.backend.start.side_effect = pause
    with ThreadPoolExecutor(1) as pool:
        attempt = pool.submit(rig.invoke)
        try:
            assert entered.wait(5)
            assert getattr(broker, operation)() == {'status': 'DENIED'}
        finally:
            release.set()
        assert attempt.result(timeout=5)['phase'] == 'VERIFIED'
    assert getattr(broker, operation)()['status'] == 'ACTIVE'


@pytest.mark.parametrize('operation', ['issue', 'password'])
def test_independent_holder_closes_broker_operations(rig, broker, operation):
    rig.invoke()
    with process(rig.journal.coordination, wait=True) as holder:
        assert holder.stdout.readline().strip() == 'LOCKED'
        assert getattr(broker, operation)() == {'status': 'DENIED'}
    assert getattr(broker, operation)()['status'] == 'ACTIVE'


@pytest.mark.parametrize('failure', [False, True])
def test_host_handoff_releases_physical_lock_but_fences_recovery(rig, broker, failure):
    from postgres_case_delivery import coordinated_delivery

    rig.invoke()
    case = Case(RUN, 'case-a')
    credential = broker.fields['credential_id']

    def send(_):
        # Starting Broker's request requires its own independent native handle.
        assert broker.password()['status'] == 'ACTIVE'
        with pytest.raises(gate.Refused, match='PG_RECOVERY_HANDOFF_ACTIVE'):
            rig.invoke()
        denied = broker.registry.dispatch(broker.actor, 'issue',
                                          dict(broker.fields, container_id='8' * 64))
        assert denied == {'status': 'DENIED'}
        issue = broker.issue()
        assert issue['status'] == 'ACTIVE'
        result = broker.registry.dispatch(broker.actor, 'revoke_identity',
                                          dict(broker.fields, fingerprint=issue['fingerprint']))
        assert result['status'] == 'ACTIVE'
        if failure:
            raise RuntimeError('uncertain delivery')
        return 'revoked'

    if failure:
        with pytest.raises(RuntimeError, match='uncertain delivery'):
            coordinated_delivery(rig.store, case, credential, '7' * 64, lambda: None, send)
        with pytest.raises(gate.Refused, match='PG_RECOVERY_HANDOFF_ACTIVE'):
            rig.invoke()
    else:
        assert coordinated_delivery(rig.store, case, credential, '7' * 64, lambda: None, send) == 'revoked'
        assert rig.invoke()['phase'] == 'VERIFIED'
    rig.backend.start.assert_called_once()


@pytest.mark.parametrize('fault', ['anchor-deleted', 'both-deleted', 'rollback', 'anchor-version'])
def test_independent_anchor_fails_closed(rig, broker, fault):
    old_index, old_journal = rig.journal.index.read_bytes(), rig.journal.path.read_bytes()
    rig.invoke()
    anchor = rig.journal.anchors()[-1]
    if fault == 'anchor-deleted':
        anchor.unlink()
    elif fault == 'both-deleted':
        rig.journal.index.unlink()
        rig.journal.path.unlink()
        assert anchor.exists()
    elif fault == 'rollback':
        rig.journal.index.write_bytes(old_index)
        rig.journal.path.write_bytes(old_journal)
    else:
        document = json.loads(anchor.read_bytes())
        document['version'] = 2
        anchor.write_bytes(records.encoded(document))
    with pytest.raises(gate.Refused):
        recovery.require_ready(rig.store, RUN)
    assert broker.issue() == {'status': 'DENIED'}
    assert broker.password() == {'status': 'DENIED'}
    rig.backend.start.assert_called_once()


def test_interrupted_index_publication_cannot_dispatch_or_admit_case(rig, monkeypatch):
    publish = coordination.publish

    def fail_before_anchor(binding, path, data, *, new=False):
        if '.recovery-anchor-' in path.name:
            raise OSError('synthetic publication interruption')
        return publish(binding, path, data, new=new)

    with monkeypatch.context() as patch:
        patch.setattr(coordination, 'publish', fail_before_anchor)
        with pytest.raises(OSError, match='synthetic publication interruption'):
            rig.invoke()
    with pytest.raises(gate.Refused, match='PG_RECOVERY_ANCHOR_MISSING_OR_ROLLED_BACK'):
        recovery.require_ready(rig.store, RUN)
    with pytest.raises(gate.Refused, match='PG_RECOVERY_ANCHOR_MISSING_OR_ROLLED_BACK'):
        rig.invoke()
    rig.backend.start.assert_not_called()


def test_legacy_private_recovery_files_prevent_new_enrollment(rig):
    for path in (rig.journal.index, rig.journal.path, *rig.journal.anchors()):
        path.unlink()
    (rig.store.root / rig.journal.path.name).write_text('legacy record')
    with pytest.raises(gate.Refused, match='PG_RECOVERY_LEGACY_RECORD_REQUIRES_REVIEW'):
        rig.invoke(action='enroll')
    rig.backend.start.assert_not_called()
