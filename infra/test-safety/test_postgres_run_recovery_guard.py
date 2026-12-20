"""Pure stopped-state checks: never contact Docker or PostgreSQL."""
import copy
import pytest
import gate
import postgres_run_recovery as r


def fixture():
    identity = {'context': 'desktop-linux', 'engine': r.ENGINE}
    mounts = [{'Type': 'volume', 'Name': r.VOLUME, 'Source': '/v', 'Destination': '/var/lib/postgresql/data',
               'Driver': 'local', 'Mode': 'rw', 'RW': True, 'Propagation': ''}]
    name = r.RUN + '_test_data'
    image = 'sha256:' + 'a' * 64
    resources = {'container_id': r.CONTAINER, 'image_id': image, 'network_id': r.NETWORK,
                 'volume': {'id': r.VOLUME, 'created_at': 'stamp'}, 'mounts': mounts, 'networks': [name]}
    manifest = {'run': r.RUN, 'project': r.RUN, 'service': 'postgres', 'version': 3,
                'state': 'RUN_READY', 'postgres_local_cases': True, 'identity': identity, 'resources': resources}
    observed = {'container': {'id': r.CONTAINER, 'project': r.RUN, 'service': 'postgres',
                'state': 'exited', 'running': False, 'image': image, 'mode': name, 'privileged': False,
                'host_ports': {}, 'ports': {}, 'networks': {name: {'NetworkID': r.NETWORK, 'EndpointID': ''}},
                'mounts': mounts},
                'network': {'id': r.NETWORK, 'name': name, 'project': r.RUN, 'logical': 'test_data',
                            'internal': True, 'driver': 'bridge', 'containers': {}},
                'volume': {'name': r.VOLUME, 'project': r.RUN, 'logical': 'test_postgres_data', 'driver': 'local'},
                'image_id': image, 'volume_created': 'stamp',
                'container_set': [r.CONTAINER], 'network_set': [r.NETWORK], 'volume_set': [r.VOLUME]}
    state = {'Status': 'exited', 'Running': False, 'ExitCode': 0, 'OOMKilled': False, 'Dead': False,
             'Error': '', 'StartedAt': 'start', 'FinishedAt': 'finish'}
    return dict(run=r.RUN, case=r.CASE, container=r.CONTAINER, identity=identity,
                manifest=manifest, observed=observed, state=state)


def test_clean_stopped_guard():
    assert r.validate_stopped(**fixture()) == {'started_at': 'start', 'finished_at': 'finish'}


@pytest.mark.parametrize('path,value', [
    (('case',), 'wrong'), (('container',), 'b'*64), (('run',), 'bad'),
    (('identity','engine'), 'other'), (('manifest','resources','image_id'), 'sha256:'+'b'*64),
    (('observed','network','id'), 'a'*64), (('observed','volume','name'), 'other'),
    (('observed','volume_created'), 'other'), (('state','ExitCode'), 1),
    (('state','OOMKilled'), True), (('state','Error'), 'failure'),
    (('observed','network','containers'), {'other': {}}),
    (('observed','container_set'), [r.CONTAINER, 'b'*64]),
])
def test_drift_rejected(path, value):
    data = copy.deepcopy(fixture())
    target = data
    for part in path[:-1]: target = target[part]
    target[path[-1]] = value
    with pytest.raises(gate.Refused): r.validate_stopped(**data)


def test_resume_intent_reconciles_stopped_and_running():
    intent = {'run': r.RUN, 'case': r.CASE, 'container': r.CONTAINER, 'phase': 'START_INTENT',
              'started_at': 'start', 'finished_at': 'finish'}
    state = fixture()['state']
    assert r.decide_resume(intent, state) == 'START'
    state.update(Status='running', Running=True, StartedAt='next', FinishedAt='0001-01-01T00:00:00Z')
    assert r.decide_resume(intent, state) == 'VERIFY'
    state.update(Status='exited', Running=False, FinishedAt='new-finish', ExitCode=0)
    with pytest.raises(gate.Refused, match='RECOVERY_STATE_AMBIGUOUS'): r.decide_resume(intent, state)


@pytest.mark.parametrize('interrupt', [None, 'persist', 'dispatch', 'verify'])
def test_recovery_reconciles_interruptions_without_resource_replacement(interrupt):
    data = fixture()
    saved = {}
    calls = []

    class Store:
        def write(self, manifest):
            saved.update(copy.deepcopy(manifest))
            if interrupt == 'persist' and not calls:
                calls.append('persist-interrupted')
                raise OSError('interrupted')

    def check_stopped(state):
        return r.validate_stopped(**dict(data, state=state))

    def start():
        assert saved[r.RECOVERY]['intent']['phase'] == 'START_INTENT'
        calls.append('start')
        data['state'].update(Status='running', Running=True, StartedAt='next', FinishedAt='0001-01-01T00:00:00Z')
        if interrupt == 'dispatch':
            raise OSError('interrupted after start')

    def verify():
        calls.append('verify')
        if interrupt == 'verify' and calls.count('verify') == 1:
            raise OSError('interrupted during verify')
        return {'started_at': 'next', **r.OIDS}

    def recover(manifest):
        return r.advance(manifest, Store(), lambda: dict(data['state']), check_stopped, start, verify)

    if interrupt:
        with pytest.raises(OSError):
            recover(data['manifest'])
        assert 'completed' not in saved[r.RECOVERY]
    result = recover(copy.deepcopy(saved or data['manifest']))
    assert {key: result[key] for key in r.OIDS} == r.OIDS
    assert recover(copy.deepcopy(saved)) == result
    assert calls.count('start') == 1


def test_rejected_recovery_never_dispatches_or_changes_durable_state():
    data = fixture()
    data['state']['OOMKilled'] = True
    calls = []
    with pytest.raises(gate.Refused, match='RECOVERY_EXIT_NOT_CLEAN'):
        r.advance(data['manifest'], type('Store', (), {'write': lambda *_: calls.append('write')})(),
                  lambda: data['state'], lambda _: r.validate_stopped(**data),
                  lambda: calls.append('start'), lambda: calls.append('verify'))
    assert calls == [] and r.RECOVERY not in data['manifest']
