"""Only simulated Docker calls; never contacts a daemon or any store."""
import copy
import hashlib
import importlib.util
import io
import json
import multiprocessing
import queue
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import yaml

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE.resolve()))
for name in ('gate', 'lifecycle'):
    spec = importlib.util.spec_from_file_location(name, BASE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
gate = sys.modules['gate']
life = sys.modules['lifecycle']
RUN = 'ws01st' + '1' * 24
IDENTITY = {'context': 'test-context', 'engine': 'test-engine', 'endpoint_sha256': '1' * 64}


def test_desktop_postgres_windows_mount_requires_local_endpoint():
    mounts = [{'Type': 'bind', 'Source': r'D:\project\bootstrap.password'}]
    identity = dict(context='desktop-linux', engine='engine', endpoint_sha256=hashlib.sha256(
        b'npipe:////./pipe/dockerDesktopLinuxEngine').hexdigest())
    backend = SimpleNamespace(identity=lambda: identity)
    with patch.object(life.os, 'name', 'nt'):
        assert life.desktop_postgres_bind('postgres', mounts, backend, identity)
        assert not life.desktop_postgres_bind('redis', mounts, backend, identity)
        identity['endpoint_sha256'] = '0' * 64
        assert not life.desktop_postgres_bind('postgres', mounts, backend, identity)


def legacy_fixture(service, context, backend_factory, store, run):
    gate.require(service in gate.SERVICES, 'SERVICE_NOT_APPROVED')
    gate.require(bool(gate.RUN.fullmatch(run)), 'RUN_ID_INVALID')
    backend = backend_factory(context, service, run)
    identity = backend.identity()
    backend.fresh()
    gate.require(not (life.ROOT / '.ws01-secrets' / run).exists(), 'SECRET_DIRECTORY_EXISTS')
    source_hashes = (life.digest(life.COMPOSE), life.digest(life.ENV_FILE))
    contracts = life.current_contracts(backend, run, service, identity)
    gate.require(source_hashes == (life.digest(life.COMPOSE), life.digest(life.ENV_FILE)), 'CONTRACT_SOURCE_CHANGED')
    manifest = {'version': 2, 'run': run, 'project': run, 'service': service, 'identity': identity, 'contracts': contracts,
                'compose_sha256': source_hashes[0], 'env_sha256': source_hashes[1], 'state': 'PREPARED', 'resources': None}
    store.write(manifest, new=True)
    return manifest


class FakeLock:
    def __init__(self):
        self.released = False

    def unlink(self, missing_ok=False):
        self.released = True


class MemoryStore:
    def __init__(self):
        self.value = None
        self.states = []
        self.fail_states = set()
        self.lock = None

    def write(self, value, new=False):
        if new and self.value is not None:
            raise gate.Refused('MANIFEST_EXISTS')
        if value['state'] in self.fail_states:
            raise OSError('simulated manifest write failure')
        self.value = copy.deepcopy(value)
        self.states.append(value['state'])

    def read(self, run):
        if self.value is None or self.value['run'] != run:
            raise gate.Refused('MANIFEST_UNKNOWN')
        return copy.deepcopy(self.value)

    def claim(self, run):
        self.lock = FakeLock()
        return self.lock


def good_config(run, service='postgres'):
    image, logical, target = gate.SERVICES[service]
    config = {'name': run, 'services': {service: {'image': image, 'networks': {'test_data': None},
                                  'volumes': [{'type': 'volume', 'source': logical, 'target': target}]}},
            'networks': {'test_data': {'name': run + '_test_data', 'internal': True}},
            'volumes': {logical: {'name': run + '_' + logical}}}
    if service == 'postgres':
        config['services'][service]['environment'] = {'POSTGRES_USER': 'ws01_bootstrap', 'POSTGRES_DB': 'ws01_test',
                                                       'POSTGRES_PASSWORD_FILE': '/run/ws01/postgres/bootstrap.password'}
        config['services'][service]['volumes'].append({'type': 'bind', 'source': str(life.ROOT / '.ws01-secrets' / run / 'postgres' / 'bootstrap.password'),
                                                      'target': '/run/ws01/postgres/bootstrap.password', 'read_only': True})
    return config


def normalized_redis_config(run):
    """Safe fixture matching the observed Compose 5.1.1 structure, not secrets."""
    config = good_config(run, 'redis')
    redis = config['services']['redis']
    redis.update({
        'entrypoint': None,
        'command': ['redis-server', '--aclfile', '/run/ws01/redis/users.acl'],
        'healthcheck': {'test': ['CMD-SHELL', 'healthcheck-placeholder']},
    })
    redis['volumes'][0]['volume'] = {}
    for name in ('users.acl', 'health.password'):
        redis['volumes'].append({
            'type': 'bind', 'source': str(life.ROOT / '.ws01-secrets' / run / 'redis' / name),
            'target': '/run/ws01/redis/' + name, 'read_only': True, 'bind': {},
        })
    config['networks']['test_data']['ipam'] = {}
    return config


def mount_fixture():
    return [
        {'Type': 'volume', 'Name': RUN + '_test_redis_data', 'Source': '/docker/volume',
         'Destination': '/data', 'Driver': 'local', 'Mode': 'rw', 'RW': True, 'Propagation': ''},
        {'Type': 'bind', 'Source': '/host/acl', 'Destination': '/run/ws01/redis/users.acl',
         'Mode': 'ro', 'RW': False, 'Propagation': 'rprivate'},
        {'Type': 'bind', 'Source': '/host/health', 'Destination': '/run/ws01/redis/health.password',
         'Mode': 'ro', 'RW': False, 'Propagation': 'rprivate'},
    ]


class MountIdentityTests(unittest.TestCase):
    def setUp(self):
        self.expected = mount_fixture()

    def changed_is_refused(self, actual):
        with self.assertRaisesRegex(gate.Refused, 'RESOURCE_IDENTITY_CHANGED'):
            life.require_same_resources({'container_id': 'c', 'image_id': 'i', 'network_id': 'n',
                                         'volume': 'v', 'mounts': self.expected, 'networks': ['n']},
                                        {'container_id': 'c', 'image_id': 'i', 'network_id': 'n',
                                         'volume': 'v', 'mounts': actual, 'networks': ['n']})

    def test_reordered_mounts_match(self):
        self.assertEqual(life.normalized_mounts(self.expected), life.normalized_mounts(list(reversed(self.expected))))

    def test_source_change_refused(self):
        actual = copy.deepcopy(self.expected); actual[1]['Source'] = '/other'; self.changed_is_refused(actual)

    def test_destination_change_refused(self):
        actual = copy.deepcopy(self.expected); actual[1]['Destination'] = '/other'; self.changed_is_refused(actual)

    def test_rw_change_refused(self):
        actual = copy.deepcopy(self.expected); actual[1]['RW'] = True; self.changed_is_refused(actual)

    def test_type_change_refused(self):
        actual = copy.deepcopy(self.expected); actual[0]['Type'] = 'bind'; self.changed_is_refused(actual)

    def test_extra_mount_refused(self):
        self.changed_is_refused(self.expected + [copy.deepcopy(self.expected[1])])

    def test_missing_mount_refused(self):
        self.changed_is_refused(self.expected[:-1])

    def test_duplicate_count_mismatch_refused(self):
        actual = copy.deepcopy(self.expected); actual[2] = copy.deepcopy(actual[1]); self.changed_is_refused(actual)

    def test_all_fields_and_absence_are_significant(self):
        for field in ('Name', 'Driver', 'Mode', 'Propagation'):
            with self.subTest(field=field):
                actual = copy.deepcopy(self.expected); actual[0][field] += 'changed'; self.changed_is_refused(actual)
        for field in ('Type', 'Source', 'Destination', 'RW', 'Mode', 'Propagation', 'Name', 'Driver'):
            with self.subTest(missing=field):
                actual = copy.deepcopy(self.expected); del actual[0][field]; self.changed_is_refused(actual)

    def test_unknown_or_unparseable_mount_refused(self):
        cases = [None, {}, [None], [dict(self.expected[0], Unknown='x')],
                 [dict(self.expected[0], RW='false')], [dict(self.expected[0], Type='unknown')]]
        for mounts in cases:
            with self.subTest(mounts=mounts):
                with self.assertRaisesRegex(gate.Refused, 'RESOURCE_IDENTITY_CHANGED'):
                    life.normalized_mounts(mounts)


class RedisVerificationArgsTests(unittest.TestCase):
    def test_client_uses_tmpfs_and_automatic_removal(self):
        with patch.object(life.subprocess, 'run', side_effect=AssertionError('real Docker forbidden')):
            args = life.redis_verification_client_args('desktop-linux', RUN, 'health', ['PING'])
        self.assertIn('--rm', args)
        self.assertIn('type=tmpfs,destination=/data,tmpfs-size=1048576', args)
        self.assertIn('ws01.verification=' + RUN, args)
        self.assertEqual(args[args.index('--network') + 1], RUN + '_test_data')
        self.assertIn('--pull=never', args)
        self.assertNotIn('--volume', args)
        self.assertEqual(args[-2:], ['ws01-health', 'PING'])
        self.assertIn('redis:7-alpine', args)
        self.assertIn('REDISCLI_AUTH', args[args.index('-c') + 1])
        self.assertNotIn('-a', args)
        self.assertNotIn('--pass', args)

    def test_each_authentication_mode_uses_only_its_own_credential(self):
        for identity, expected_file, username in [
                ('health', 'health.password', 'ws01-health'),
                ('runtime', 'runtime.password', 'ws01-runtime'),
                ('no_password', None, 'ws01-health'),
                ('wrong_password', None, 'ws01-health'),
                ('unknown_user', 'health.password', 'ws01-unknown')]:
            with self.subTest(identity=identity):
                args = life.redis_verification_client_args('desktop-linux', RUN, identity, ['PING'])
                mounts = [args[i + 1] for i, arg in enumerate(args) if arg == '--mount']
                self.assertEqual(len(mounts), 2 if expected_file else 1)
                if expected_file:
                    self.assertIn(expected_file, mounts[1])
                    self.assertTrue(mounts[1].endswith(',readonly'))
                self.assertEqual(args[-2], username)
                self.assertIn('type=tmpfs,destination=/data,tmpfs-size=1048576', mounts)

    def test_main_redis_named_volume_is_not_replaced(self):
        cfg = normalized_redis_config(RUN)
        data = cfg['services']['redis']['volumes'][0]
        self.assertEqual((data['type'], data['source'], data['target']), ('volume', 'test_redis_data', '/data'))
        self.assertEqual(cfg['volumes']['test_redis_data']['name'], RUN + '_test_redis_data')
        self.assertNotIn(RUN + '_test_redis_data', life.redis_verification_client_args('desktop-linux', RUN, 'runtime', ['PING']))

    def test_verifier_query_is_run_scoped_and_never_deletes(self):
        other = 'ws01st' + '2' * 24
        with patch.object(life.subprocess, 'run', side_effect=AssertionError('real Docker forbidden')):
            args = life.redis_verification_client_query_args('desktop-linux', RUN)
        self.assertEqual(args[-1], 'label=ws01.verification=' + RUN)
        self.assertNotIn(other, ' '.join(args))
        self.assertNotIn('rm', args)
        self.assertNotEqual(args, life.redis_verification_client_query_args('desktop-linux', other))

    def test_client_rejects_unknown_run_and_context(self):
        for context, run in [('bad context', RUN), ('desktop-linux', 'omni-commerce-ai')]:
            with self.subTest(context=context, run=run):
                with self.assertRaises(gate.Refused): life.redis_verification_client_args(context, run, 'health', ['PING'])
                with self.assertRaises(gate.Refused): life.redis_verification_client_query_args(context, run)

    def test_client_rejects_unknown_identity_and_command(self):
        with self.assertRaisesRegex(gate.Refused, 'VERIFIER_IDENTITY_INVALID'):
            life.redis_verification_client_args('desktop-linux', RUN, 'other', ['PING'])
        with self.assertRaisesRegex(gate.Refused, 'VERIFIER_COMMAND_INVALID'):
            life.redis_verification_client_args('desktop-linux', RUN, 'health', ['FLUSHALL'])


class FakeDocker:
    def __init__(self, context, service, run):
        self.context, self.service, self.run = context, service, run
        self.events = []
        self.fail = None
        self.started = False
        self.ever_started = False
        self.change_after = False
        self.context_changes = False
        self.identity_calls = 0
        self.start_failure = None
        self.stop_failure = False
        self.stop_failure_after_stopping = False
        self.stop_keeps_running = False
        self.target_project = run
        self.target_id = 'a' * 64
        self.snapshot_id = 'a' * 64
        self.snapshot_overrides = {}
        self.inspected = []
        self.config_override = None
        self.image_value = 'sha256:' + 'b' * 64
        self.secret_value = {'bootstrap.password': {'device': 1, 'inode': 2}} if service == 'postgres' else {}
        self.status_override = None
        self.networks_after_failure = {run + '_test_data': {}}
        self.stopped_ids = []

    def _event(self, name):
        self.events.append(name)
        if self.fail == name:
            raise gate.Refused('SIMULATED_FAILURE')

    def identity(self):
        self._event('identity')
        self.identity_calls += 1
        value = dict(IDENTITY)
        if self.context_changes and self.identity_calls > 1:
            value['engine'] = 'other-engine'
        if self.context != IDENTITY['context']:
            raise gate.Refused('CONTEXT_MISMATCH')
        return value

    def fresh(self): self._event('fresh')
    def credentials(self): self._event('credentials')
    def config(self, *, raw=False):
        self._event('config')
        return copy.deepcopy(self.config_override if self.config_override is not None else good_config(self.run, self.service))
    def image_id(self): self._event('image_id'); return self.image_value
    def secret_identities(self): self._event('secret_identities'); return copy.deepcopy(self.secret_value)
    def mutation(self, container_id=None):
        def dispatch(mark):
            mark()
            return self.create() if container_id is None else self.start(container_id)
        return dispatch

    def create(self): self._event('create')
    def start(self, container):
        self._event('start')
        if self.start_failure == 'before':
            raise gate.Refused('START_FAILED')
        self.started = True
        self.ever_started = True
        if self.start_failure == 'after':
            raise gate.Refused('START_FAILED')

    def stop(self, container):
        self._event('stop')
        self.stopped_ids.append(container)
        if self.stop_failure:
            if self.stop_failure_after_stopping:
                self.started = False
            raise gate.Refused('STOP_FAILED')
        if not self.stop_keeps_running:
            self.started = False

    def target_state(self, container):
        self._event('target_state')
        return {'id': self.target_id, 'project': self.target_project, 'service': self.service,
                'running': self.started, 'status': self.status_override or ('running' if self.started else ('exited' if self.ever_started else 'created')),
                'paused': False, 'restarting': False}

    def target_networks(self, container):
        self._event('target_networks')
        return self.networks_after_failure

    def image_defaults(self, image_id):
        self._event('image_defaults')
        return dict(Image=image_id, Cmd=['image-default'], Entrypoint=['entry'], Env=['FIXTURE_SECRET=private-fixture'],
                    Healthcheck=None, User='', WorkingDir='')

    def volume_source(self, name):
        return '/fixture/' + name

    def runtime_mounts(self):
        _, logical, target = gate.SERVICES[self.service]
        name = self.run + '_' + logical
        mounts = [dict(Type='volume', Name=name, Driver='local', Source='/fixture/' + name,
                       Destination=target, Mode='rw', RW=True, Propagation='')]
        names = ['bootstrap.password'] if self.service == 'postgres' else ['users.acl', 'health.password']
        for filename in names:
            mounts.append(dict(Type='bind', Source='/fixture/' + filename,
                               Destination='/run/ws01/' + self.service + '/' + filename,
                               Mode='ro', RW=False, Propagation='rprivate'))
        return mounts

    def runtime_config(self, cid):
        self._event('runtime_config')
        self.inspected.append(cid)
        redis = self.service == 'redis'
        env = ['FIXTURE_SECRET=private-fixture']
        if not redis:
            env.extend(['POSTGRES_USER=ws01_bootstrap', 'POSTGRES_DB=ws01_test',
                        'POSTGRES_PASSWORD_FILE=/run/ws01/postgres/bootstrap.password'])
        return dict(Id=cid, Image='sha256:' + 'b' * 64, ImageRef=gate.SERVICES[self.service][0],
                    Cmd=['redis-server', '--aclfile', '/run/ws01/redis/users.acl'] if redis else ['image-default'],
                    Entrypoint=['entry'], Env=env, User='', WorkingDir='', CapAdd=None, CapDrop=None,
                    Healthcheck={'Test': ['CMD-SHELL', 'healthcheck-placeholder']} if redis else None,
                    Privileged=False, RestartPolicy={'Name': 'no', 'MaximumRetryCount': 0},
                    NetworkMode=self.run + '_test_data', PortBindings=None, Mounts=self.runtime_mounts(),
                    ReadonlyRootfs=False, SecurityOpt=None)

    def snapshot(self):
        self._event('snapshot')
        result = {'container_id': self.snapshot_id, 'image_id': 'sha256:' + 'b' * 64, 'network_id': 'c' * 64,
                'volume': {'id_kind': 'docker-volume-name', 'id': 'changed' if self.started and self.change_after else self.run + '_test_postgres_data'},
                'state': 'running' if self.started else 'created',
                'network_phase': 'NETWORK_CONNECTED' if self.started else 'NETWORK_CONFIGURED_PENDING_START',
                'mounts': [], 'networks': [self.run + '_test_data']}
        if getattr(self, 'inputs', None) is not None:
            result['mounts'] = self.runtime_mounts()
            result['volume']['id'] = self.run + '_' + gate.SERVICES[self.service][1]
        result.update(self.snapshot_overrides)
        return result


class V3RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = life.ManifestStore(Path(tmp.name).resolve())
        for obj, attr in [(life.run_inputs, 'acl'), (life.run_inputs, 'state_acl'), (gate, 'same_path')]:
            mock = patch.object(obj, attr, return_value=True)
            mock.start()
            self.addCleanup(mock.stop)
        self.fake = FakeDocker('test-context', 'postgres', RUN)
        self.factory = lambda *args: self.fake
        life.prepare('postgres', 'test-context', self.factory, self.store, RUN)

    def create(self):
        return life.create_only(RUN, 'test-context', self.factory, self.store)

    def start(self):
        return life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)

    def outcome(self, state, creates, starts, stops, inspections):
        self.assertEqual(self.store.read(RUN)['state'], state)
        self.assertFalse((self.store.root / (RUN + '.lock')).exists())
        for name, count in [('create', creates), ('start', starts), ('stop', stops), ('runtime_config', inspections)]:
            self.assertEqual(self.fake.events.count(name), count, name)
        self.assertEqual(self.fake.stopped_ids, [self.fake.snapshot_id] * stops)
        self.assertNotIn('private-fixture', self.store.path(RUN).read_text())

    def test_registered_id_all_three_observations(self):
        original = self.fake.runtime_config
        def inspect(cid):
            self.assertEqual(self.store.read(RUN)['resources']['container_id'], cid)
            return original(cid)
        self.fake.runtime_config = inspect
        self.create()
        self.start()
        self.assertEqual(self.fake.inspected, [self.fake.snapshot_id] * 3)
        self.outcome('RUN_READY', 1, 1, 0, 3)

    def test_image_drift_before_create(self):
        self.fake.image_value = 'sha256:' + 'f' * 64
        with self.assertRaises(gate.Refused):
            self.create()
        self.outcome('PREPARED', 0, 0, 0, 0)

    def test_created_mismatch_never_verified(self):
        original = self.fake.runtime_config
        self.fake.runtime_config = lambda cid: dict(original(cid), Image='sha256:' + 'e' * 64)
        with self.assertRaises(gate.Refused):
            self.create()
        self.outcome('FAILED_UNKNOWN', 1, 0, 0, 1)

    def test_pre_start_wrong_ref_preserves_manifest(self):
        self.create()
        before = self.store.path(RUN).read_bytes()
        original = self.fake.runtime_config
        self.fake.runtime_config = lambda cid: dict(original(cid), ImageRef='other')
        with self.assertRaises(gate.Refused):
            self.start()
        self.assertEqual(self.store.path(RUN).read_bytes(), before)
        self.outcome('CREATED_VERIFIED', 1, 0, 0, 2)

    def test_post_verify_env_failure_contains_exact_id_without_value(self):
        self.create()
        original = self.fake.runtime_config
        def inspect(cid):
            result = original(cid)
            if self.fake.started:
                result['Env'][0] = 'FIXTURE_SECRET=changed-private-fixture'
            return result
        self.fake.runtime_config = inspect
        with patch.object(life.sys, 'stderr', new_callable=io.StringIO) as log:
            with self.assertRaisesRegex(gate.Refused, 'RUNTIME_ENV_MISMATCH') as exc:
                self.start()
        self.assertNotIn('private-fixture', str(exc.exception) + log.getvalue())
        self.outcome('FAILED_STOPPED', 1, 1, 1, 3)

    def test_inspect_failure_after_create(self):
        self.fake.fail = 'runtime_config'
        with self.assertRaises(gate.Refused):
            self.create()
        self.outcome('FAILED_UNKNOWN', 1, 0, 0, 1)

    def test_missing_field_before_start_does_not_submit(self):
        self.create()
        original = self.fake.runtime_config
        def incomplete(cid):
            raw = original(cid)
            del raw['SecurityOpt']
            return raw
        self.fake.runtime_config = incomplete
        with self.assertRaisesRegex(gate.Refused, 'RUNTIME_CONFIG_UNKNOWN'):
            self.start()
        self.outcome('CREATED_VERIFIED', 1, 0, 0, 2)

    def test_post_start_inspect_error_compensates(self):
        self.create()
        original = self.fake.start
        def start(cid):
            original(cid)
            self.fake.fail = 'runtime_config'
        self.fake.start = start
        with self.assertRaises(gate.Refused):
            self.start()
        self.outcome('FAILED_STOPPED', 1, 1, 1, 3)

    def test_wrong_volume_mountpoint_rejected(self):
        self.fake.volume_source = lambda name: '/different'
        with self.assertRaisesRegex(gate.Refused, 'RUNTIME_VOLUME_SOURCE_MISMATCH'):
            self.create()
        self.outcome('FAILED_UNKNOWN', 1, 0, 0, 1)

    def test_image_changes_after_intent_before_submission(self):
        write = self.store.write
        def drift(data):
            write(data)
            if data['state'] == 'CREATING':
                self.fake.image_value = 'sha256:' + 'e' * 64
        with patch.object(self.store, 'write', side_effect=drift):
            with self.assertRaisesRegex(gate.Refused, 'RUNTIME_IMAGE_CHANGED'):
                self.create()
        self.outcome('FAILED_UNKNOWN', 0, 0, 0, 0)

    def test_image_and_container_inspect_transport(self):
        docker = life.Docker('test-context', 'postgres', RUN)
        image_id = self.fake.image_value
        defaults = self.fake.image_defaults(image_id)
        del defaults['Image']
        raw = self.fake.runtime_config(self.fake.snapshot_id)
        with patch.object(life.subprocess, 'run') as call:
            call.return_value.returncode = 0
            call.return_value.stdout = json.dumps(dict(Image=image_id, Defaults=defaults))
            self.assertEqual(docker.image_defaults(image_id)['Image'], image_id)
            self.assertEqual(call.call_args.args[0][-1], image_id)
            call.return_value.stdout = json.dumps(raw)
            self.assertEqual(docker.runtime_config(self.fake.snapshot_id), raw)
            self.assertEqual(call.call_args.args[0][-1], self.fake.snapshot_id)
            call.return_value.returncode = 1
            call.return_value.stderr = 'private-fixture'
            with self.assertRaisesRegex(gate.Refused, 'RUNTIME_INSPECT_UNKNOWN') as failure:
                docker.runtime_config(self.fake.snapshot_id)
            self.assertIsNone(failure.exception.__context__)
            self.assertEqual(call.call_count, 3)

    def test_inspect_adapter_exact_id_and_redacted_failure(self):
        docker = life.Docker('test-context', 'postgres', RUN)
        with patch.object(docker, 'call', return_value='private-fixture') as call:
            with self.assertRaisesRegex(gate.Refused, 'RUNTIME_INSPECT_UNKNOWN') as exc:
                docker.runtime_config(self.fake.snapshot_id)
            self.assertEqual(call.call_args.args[-1], self.fake.snapshot_id)
            self.assertNotIn('private-fixture', str(exc.exception))
            with self.assertRaises(gate.Refused):
                docker.runtime_config('short')
            self.assertEqual(call.call_count, 1)


class RacingManifestStore(life.ManifestStore):
    """Use the real filesystem lock, synchronizing only its acquisition."""
    def __init__(self, root, barrier, rejected, acquired, transitions):
        super().__init__(root)
        self.barrier, self.rejected, self.acquired, self.transitions = barrier, rejected, acquired, transitions

    def write(self, value, new=False):
        super().write(value, new=new)
        self.transitions.put(value['state'])

    def claim(self, run):
        self.barrier.wait(timeout=15)
        try:
            lock = super().claim(run)
        except gate.Refused as exc:
            if str(exc) == 'RUN_LOCKED_OR_INTERRUPTED':
                self.rejected.set()
            raise
        with self.acquired.get_lock():
            self.acquired.value += 1
        return lock


class RacingFakeDocker(FakeDocker):
    def __init__(self, context, service, run, rejected, starts, stops, creates=None):
        super().__init__(context, service, run)
        self.rejected, self.starts, self.stops = rejected, starts, stops
        self.creates = creates

    def identity(self):
        if self.identity_calls == 0 and not self.rejected.wait(timeout=15):
            raise RuntimeError('competing process did not attempt the lock')
        return super().identity()

    def start(self, container):
        with self.starts.get_lock():
            self.starts.value += 1
        return super().start(container)

    def create(self):
        if self.creates is not None:
            with self.creates.get_lock():
                self.creates.value += 1
        return super().create()

    def stop(self, container):
        with self.stops.get_lock():
            self.stops.value += 1
        return super().stop(container)


def concurrent_start_worker(root, compose, env_file, barrier, rejected, finished,
                            acquired, starts, stops, results, transitions):
    """Spawn-safe worker: both invocations use a real ManifestStore lock."""
    store = RacingManifestStore(Path(root), barrier, rejected, acquired, transitions)
    factory = lambda context, service, run: RacingFakeDocker(context, service, run, rejected, starts, stops)
    with patch.object(gate, 'same_path', return_value=True), patch.object(life.run_inputs, 'state_acl'), patch.object(life, 'COMPOSE', Path(compose)), patch.object(life, 'ENV_FILE', Path(env_file)), \
         patch.object(life.subprocess, 'run', side_effect=AssertionError('real subprocess forbidden')):
        try:
            value = life.start_run(RUN, 'test-context', authorized=True, backend_factory=factory, store=store)
        except gate.Refused as exc:
            results.put(('first_refused', str(exc)))
            if str(exc) != 'RUN_LOCKED_OR_INTERRUPTED':
                finished.set()
                return
            if not finished.wait(timeout=15):
                results.put(('retry_error', 'WINNER_TIMEOUT'))
                return
            try:
                life.start_run(RUN, 'test-context', authorized=True,
                               backend_factory=factory, store=life.ManifestStore(Path(root)))
            except gate.Refused as retry:
                results.put(('retry_refused', str(retry)))
            except BaseException as retry:
                results.put(('retry_error', type(retry).__name__))
            else:
                results.put(('retry_error', 'UNEXPECTED_SUCCESS'))
        except BaseException as exc:
            results.put(('worker_error', type(exc).__name__))
            finished.set()
        else:
            results.put(('success', value['state']))
            finished.set()


def concurrent_create_worker(root, compose, env_file, barrier, rejected, finished,
                             acquired, starts, stops, creates, results, transitions):
    store = RacingManifestStore(Path(root), barrier, rejected, acquired, transitions)
    factory = lambda context, service, run: RacingFakeDocker(context, service, run, rejected, starts, stops, creates)
    with patch.object(gate, 'same_path', return_value=True), patch.object(life.run_inputs, 'state_acl'), patch.object(life, 'COMPOSE', Path(compose)), patch.object(life, 'ENV_FILE', Path(env_file)), \
         patch.object(life.subprocess, 'run', side_effect=AssertionError('real subprocess forbidden')):
        try:
            value = life.create_only(RUN, 'test-context', factory, store)
        except gate.Refused as exc:
            results.put(('first_refused', str(exc)))
            if str(exc) != 'RUN_LOCKED_OR_INTERRUPTED':
                finished.set(); return
            if not finished.wait(timeout=15):
                results.put(('retry_error', 'WINNER_TIMEOUT')); return
            try:
                life.create_only(RUN, 'test-context', factory, life.ManifestStore(Path(root)))
            except gate.Refused as retry:
                results.put(('retry_refused', str(retry)))
            else:
                results.put(('retry_error', 'UNEXPECTED_SUCCESS'))
        except BaseException as exc:
            results.put(('worker_error', type(exc).__name__)); finished.set()
        else:
            results.put(('success', value['state'])); finished.set()


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        state = patch.object(life.run_inputs, 'state_acl')
        state.start()
        self.addCleanup(state.stop)
        path_patch = patch.object(gate, 'same_path', return_value=True)
        path_patch.start()
        self.addCleanup(path_patch.stop)
        self.store = MemoryStore()
        self.fake = FakeDocker('test-context', 'postgres', RUN)
        self.factory = lambda context, service, run: self.fake
        legacy_fixture('postgres', 'test-context', self.factory, self.store, RUN)

    def execute(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        return life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)

    def test_config_without_entrypoint_is_accepted(self):
        life.validate_config(good_config(RUN), RUN, 'postgres')

    def test_postgres_compose_requires_file_secret_not_password_environment(self):
        for mutation in ('password', 'path', 'writable', 'missing'):
            with self.subTest(mutation=mutation):
                config = good_config(RUN); item = config['services']['postgres']
                if mutation == 'password': item['environment']['POSTGRES_PASSWORD'] = 'fixture'
                if mutation == 'path': item['environment']['POSTGRES_PASSWORD_FILE'] = '/unexpected'
                if mutation == 'writable': item['volumes'][1]['read_only'] = False
                if mutation == 'missing': item['volumes'].pop()
                with self.assertRaises(gate.Refused): life.validate_config(config, RUN, 'postgres')

    def test_postgres_healthcheck_requires_scram_over_the_private_network(self):
        document = yaml.safe_load(life.COMPOSE.read_bytes())
        health = gate.effective_health(None, document['services']['postgres']['healthcheck'])
        kind, command = gate.compose_value(health['Test'])
        self.assertEqual(kind, 'CMD-SHELL')
        self.assertIn('cat /run/ws01/postgres/bootstrap.password', command)
        self.assertIn('test -n "$password" &&', command)
        self.assertIn('PGPASSWORD="$password" PGREQUIREAUTH=scram-sha-256', command)
        self.assertIn('psql -X -w -h postgres -p 5432', command)
        self.assertIn("-v ON_ERROR_STOP=1 -Atq -c 'SELECT 1')\" && test \"$result\" = 1", command)
        self.assertNotIn('pg_isready', command)
        self.assertEqual(life.run_inputs.policy.interpolation_names(health['Test'][1]), frozenset())

    def test_replacing_authenticated_postgres_healthcheck_changes_service_contract(self):
        config = good_config(RUN)
        item = config['services']['postgres']
        item['healthcheck'] = yaml.safe_load(life.COMPOSE.read_bytes())['services']['postgres']['healthcheck']
        image = 'sha256:' + 'b' * 64
        approved = life.v2_contracts(config, None, RUN, 'postgres', IDENTITY, image)
        item['healthcheck']['test'] = ['CMD-SHELL', 'pg_isready -h postgres']
        drifted = life.v2_contracts(config, None, RUN, 'postgres', IDENTITY, image)
        self.assertNotEqual(approved, drifted)

    def test_postgres_null_command_normalization_only(self):
        config = good_config(RUN)
        config['services']['postgres']['command'] = None
        life.validate_config(config, RUN, 'postgres')
        for override in ([], '', ['postgres', '-c', 'test=1'], 'postgres'):
            with self.subTest(command=override):
                config['services']['postgres']['command'] = override
                with self.assertRaisesRegex(gate.Refused, 'POSTGRES_COMMAND_INVALID'):
                    life.validate_config(config, RUN, 'postgres')

    def test_config_with_null_entrypoint_is_accepted(self):
        config = good_config(RUN)
        config['services']['postgres']['entrypoint'] = None
        life.validate_config(config, RUN, 'postgres')

    def test_config_nonempty_string_entrypoint_is_rejected(self):
        config = good_config(RUN)
        config['services']['postgres']['entrypoint'] = '/bin/sh'
        with self.assertRaisesRegex(gate.Refused, 'ENTRYPOINT_NOT_APPROVED'):
            life.validate_config(config, RUN, 'postgres')

    def test_config_nonempty_array_entrypoint_is_rejected(self):
        config = good_config(RUN)
        config['services']['postgres']['entrypoint'] = ['/bin/sh', '-c']
        with self.assertRaisesRegex(gate.Refused, 'ENTRYPOINT_NOT_APPROVED'):
            life.validate_config(config, RUN, 'postgres')

    def test_config_empty_overrides_are_also_rejected(self):
        for override in ('', []):
            with self.subTest(override=override):
                config = good_config(RUN)
                config['services']['postgres']['entrypoint'] = override
                with self.assertRaisesRegex(gate.Refused, 'ENTRYPOINT_NOT_APPROVED'):
                    life.validate_config(config, RUN, 'postgres')

    def test_config_unknown_field_remains_rejected(self):
        config = good_config(RUN)
        config['services']['postgres']['entrypoint'] = None
        config['services']['postgres']['unknown_field'] = None
        with self.assertRaisesRegex(gate.Refused, 'SERVICE_CONFIG_INVALID'):
            life.validate_config(config, RUN, 'postgres')

    def test_compose_511_normalized_redis_structure(self):
        config = normalized_redis_config(RUN)
        with patch.object(gate, 'same_path', return_value=True):
            life.validate_config(config, RUN, 'redis')

    def test_null_entrypoint_does_not_bypass_other_safety_checks(self):
        config = normalized_redis_config(RUN)
        config['services']['redis']['volumes'][1]['read_only'] = False
        with patch.object(gate, 'same_path', return_value=True):
            with self.assertRaisesRegex(gate.Refused, 'MOUNT_CONFIG_INVALID'):
                life.validate_config(config, RUN, 'redis')

    def test_full_state_sequence_and_order(self):
        result = self.execute()
        self.assertEqual(result['state'], 'RUN_READY')
        self.assertEqual(self.store.states, ['PREPARED', 'CREATING', 'CREATED', 'CREATED_VERIFIED', 'STARTING', 'RUN_READY'])
        self.assertLess(self.fake.events.index('create'), self.fake.events.index('snapshot'))
        self.assertLess(self.fake.events.index('snapshot'), self.fake.events.index('start'))
        self.assertEqual(self.fake.events.count('snapshot'), 3)
        self.assertNotIn('stop', self.fake.events)

    def test_v2_prepare_records_layered_hashes_and_no_secret(self):
        self.assertEqual(self.store.value['version'], 2)
        self.assertEqual(set(self.store.value['contracts']), {'contract_version', 'image_id', 'service_sha256', 'shared_sha256'})
        for key in ('compose_sha256', 'env_sha256'):
            self.assertEqual(len(self.store.value[key]), 64)
        self.assertNotIn('bootstrap.password contents', json.dumps(self.store.value))

    def test_v2_contract_excludes_other_service_and_checks_own(self):
        postgres = good_config(RUN)
        redis = normalized_redis_config(RUN)
        config = copy.deepcopy(postgres)
        config['services'].update(copy.deepcopy(redis['services']))
        config['volumes'].update(copy.deepcopy(redis['volumes']))
        def compute(service):
            return life.v2_contracts(config, None, RUN, service, IDENTITY, 'sha256:' + 'b' * 64)
        pg, rd = compute('postgres'), compute('redis')
        config['services']['redis']['healthcheck']['test'] = ['CMD', 'changed']
        self.assertEqual(compute('postgres'), pg)
        self.assertNotEqual(compute('redis'), rd)
        rd = compute('redis')
        config['services']['postgres']['healthcheck'] = {'test': ['CMD', 'changed']}
        self.assertEqual(compute('redis'), rd)
        self.assertNotEqual(compute('postgres'), pg)

    def test_v2_shared_or_image_changes_refuse(self):
        base = good_config(RUN)
        original = life.v2_contracts(base, None, RUN, 'postgres', IDENTITY, 'sha256:' + 'b' * 64)
        cases = ('internal', 'volume_label', 'secret_path', 'secret_rw', 'project', 'image')
        for case in cases:
            with self.subTest(case=case):
                cfg = copy.deepcopy(base); image = 'sha256:' + 'b' * 64
                if case == 'internal': cfg['networks']['test_data']['internal'] = False
                if case == 'volume_label': cfg['volumes']['test_postgres_data']['labels'] = {'com.docker.compose.project': 'other'}
                if case == 'secret_path': cfg['services']['postgres']['volumes'][1]['source'] += '.other'
                if case == 'secret_rw': cfg['services']['postgres']['volumes'][1]['read_only'] = False
                if case == 'project': cfg['name'] = 'other'
                if case == 'image': image = 'sha256:' + 'c' * 64
                try: current = life.v2_contracts(cfg, None, RUN, 'postgres', IDENTITY, image)
                except gate.Refused: continue
                self.assertNotEqual(current, original)

    def test_v2_unknown_fields_and_version_refused(self):
        for location in ('service', 'network', 'volume', 'mount', 'health'):
            with self.subTest(location=location):
                cfg = good_config(RUN)
                target = {'service': cfg['services']['postgres'], 'network': cfg['networks']['test_data'],
                          'volume': cfg['volumes']['test_postgres_data'], 'mount': cfg['services']['postgres']['volumes'][0]}
                if location == 'health': cfg['services']['postgres']['healthcheck'] = {'unknown': True}
                else: target[location]['unknown'] = True
                with self.assertRaises(gate.Refused): life.v2_contracts(cfg, None, RUN, 'postgres', IDENTITY, 'sha256:' + 'b' * 64)
        self.store.value['version'] = 999
        with self.assertRaisesRegex(gate.Refused, 'RUN_STATE_INVALID'):
            life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertNotIn('create', self.fake.events)

    def test_v2_nested_unknown_or_wrong_types_are_refused(self):
        cases = ('network_options', 'mount_options', 'healthcheck', 'labels')
        for case in cases:
            with self.subTest(case=case):
                cfg = good_config(RUN)
                if case == 'network_options': cfg['services']['postgres']['networks']['test_data'] = {'aliases': {'unknown': True}}
                if case == 'mount_options': cfg['services']['postgres']['volumes'][1]['bind'] = {'unknown': True}
                if case == 'healthcheck': cfg['services']['postgres']['healthcheck'] = {'retries': {'unknown': True}}
                if case == 'labels': cfg['volumes']['test_postgres_data']['labels'] = []
                with self.assertRaises(gate.Refused):
                    life.v2_contracts(cfg, None, RUN, 'postgres', IDENTITY, 'sha256:' + 'b' * 64)

    def test_v2_source_hash_change_alone_does_not_block(self):
        old = self.store.value['compose_sha256']
        with patch.object(life, 'digest', return_value='f' * 64):
            result = life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertEqual(result['state'], 'CREATED_VERIFIED')
        self.assertEqual(result['compose_sha256'], old)

    def test_v2_source_changes_during_contract_sampling_are_refused(self):
        with patch.object(life, 'digest', side_effect=['a', 'b', 'changed', 'b']):
            with self.assertRaisesRegex(gate.Refused, 'CONTRACT_SOURCE_CHANGED'):
                life.current_contracts(self.fake, RUN, 'postgres', IDENTITY)

    def test_v2_prepare_validates_contract_before_writing(self):
        store = MemoryStore(); fake = FakeDocker('test-context', 'postgres', RUN)
        with patch.object(life, 'current_contracts', wraps=life.current_contracts) as checked:
            result = legacy_fixture('postgres', 'test-context', lambda c, s, r: fake, store, RUN)
        self.assertEqual(checked.call_count, 1)
        self.assertEqual(result['version'], 2)
        self.assertEqual(store.states, ['PREPARED'])

    def test_v2_config_drift_before_create_preserves_manifest(self):
        before = copy.deepcopy(self.store.value)
        cfg = good_config(RUN); cfg['services']['postgres']['healthcheck'] = {'test': ['CMD', 'changed']}
        self.fake.config_override = cfg; self.fake.events.clear()
        with patch.object(life.sys, 'stderr', new_callable=io.StringIO) as error:
            with self.assertRaisesRegex(gate.Refused, 'CONFIG_CONTRACT_CHANGED'):
                life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertEqual(self.store.value, before)
        self.assertTrue(self.store.lock.released)
        self.assertIn('CONFIG_DRIFT', error.getvalue())
        self.assertNotIn('create', self.fake.events)
        self.assertNotIn('start', self.fake.events)
        self.assertNotIn('stop', self.fake.events)

    def test_v2_unknown_service_field_before_create_preserves_manifest(self):
        before = copy.deepcopy(self.store.value)
        cfg = good_config(RUN); cfg['services']['postgres']['unknown'] = True
        self.fake.config_override = cfg; self.fake.events.clear()
        with patch.object(life.sys, 'stderr', new_callable=io.StringIO):
            with self.assertRaisesRegex(gate.Refused, 'SERVICE_CONFIG_INVALID'):
                life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertEqual(self.store.value, before)
        self.assertNotIn('create', self.fake.events)

    def test_v2_malformed_config_before_create_preserves_manifest(self):
        before = copy.deepcopy(self.store.value)
        cfg = good_config(RUN); cfg['networks'] = 'invalid'
        self.fake.config_override = cfg; self.fake.events.clear()
        with patch.object(life.sys, 'stderr', new_callable=io.StringIO):
            with self.assertRaisesRegex(gate.Refused, 'CONTRACT_INVALID'):
                life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertEqual(self.store.value, before)
        self.assertNotIn('create', self.fake.events)

    def test_v2_config_drift_before_start_preserves_manifest(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        before = copy.deepcopy(self.store.value)
        self.fake.image_value = 'sha256:' + 'c' * 64; self.fake.events.clear()
        with patch.object(life.sys, 'stderr', new_callable=io.StringIO):
            with self.assertRaisesRegex(gate.Refused, 'CONFIG_CONTRACT_CHANGED'):
                life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value, before)
        self.assertNotIn('start', self.fake.events)
        self.assertNotIn('stop', self.fake.events)

    def test_v2_replaced_secret_before_start_is_refused_without_state_change(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        before = copy.deepcopy(self.store.value)
        self.fake.secret_value['bootstrap.password']['inode'] = 3
        self.fake.events.clear()
        with patch.object(life.sys, 'stderr', new_callable=io.StringIO):
            with self.assertRaisesRegex(gate.Refused, 'SECRET_FILE_IDENTITY_CHANGED'):
                life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value, before)
        self.assertNotIn('start', self.fake.events)
        self.assertNotIn('stop', self.fake.events)

    def test_v2_replaced_secret_after_start_triggers_containment(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        original = self.fake.start
        def start_and_replace(cid):
            original(cid); self.fake.secret_value['bootstrap.password']['inode'] = 3
        with patch.object(self.fake, 'start', side_effect=start_and_replace):
            with self.assertRaisesRegex(gate.Refused, 'SECRET_FILE_IDENTITY_CHANGED'):
                life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])

    def test_v2_drift_after_create_records_unknown(self):
        original = self.fake.create
        def create_and_drift():
            original(); self.fake.image_value = 'sha256:' + 'c' * 64
        with patch.object(self.fake, 'create', side_effect=create_and_drift):
            with self.assertRaisesRegex(gate.Refused, 'CONFIG_CONTRACT_CHANGED'):
                life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertNotIn('start', self.fake.events)

    def test_v2_drift_after_start_stops_exact_container(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        original = self.fake.start
        def start_and_drift(cid):
            original(cid); self.fake.image_value = 'sha256:' + 'c' * 64
        with patch.object(self.fake, 'start', side_effect=start_and_drift):
            with self.assertRaisesRegex(gate.Refused, 'CONFIG_CONTRACT_CHANGED'):
                life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])

    def test_v2_contract_rechecked_all_phases(self):
        with patch.object(life, 'current_contracts', wraps=life.current_contracts) as checked:
            self.execute()
        self.assertEqual(checked.call_count, 5)

    def test_v2_secret_environment_uses_reference_never_value(self):
        for service, env, raw_env in [
            ('qdrant', {'QDRANT__SERVICE__API_KEY': 'fake-low-secret', 'QDRANT__SERVICE__JWT_RBAC': 'true'},
             {'QDRANT__SERVICE__API_KEY': '${WS01_TEST_QDRANT_API_KEY:?required}'}),
            ('minio', {'MINIO_ROOT_USER': 'fake-user-secret', 'MINIO_ROOT_PASSWORD': 'fake-low-secret'},
             {'MINIO_ROOT_USER': '${WS01_TEST_MINIO_ROOT_USER:?required}',
              'MINIO_ROOT_PASSWORD': '${WS01_TEST_MINIO_ROOT_PASSWORD:?required}'})]:
            with self.subTest(service=service):
                config = good_config(RUN, service); config['services'][service]['environment'] = env
                if service == 'minio': config['services'][service]['command'] = 'server /data'
                raw = {'services': {service: {'environment': raw_env}}}
                with patch.object(life, 'contract_hash', wraps=life.contract_hash) as hashed:
                    result = life.v2_contracts(config, raw, RUN, service, IDENTITY, 'sha256:' + 'b' * 64)
                values = json.dumps([call.args for call in hashed.call_args_list])
                self.assertNotIn('fake-low-secret', values)
                self.assertNotIn('fake-user-secret', values)
                self.assertNotIn('fake-low-secret', json.dumps(result))
                raw['services'][service]['environment'][next(iter(raw_env))] = '${OTHER_SECRET}'
                with self.assertRaisesRegex(gate.Refused, 'CONTRACT_SECRET_REFERENCE_UNKNOWN'):
                    life.v2_contracts(config, raw, RUN, service, IDENTITY, 'sha256:' + 'b' * 64)

    def test_v2_secret_in_healthcheck_is_rejected_before_hashing(self):
        cfg = good_config(RUN, 'qdrant')
        secret = 'fake"secret'
        cfg['services']['qdrant']['environment'] = {'QDRANT__SERVICE__API_KEY': secret, 'QDRANT__SERVICE__JWT_RBAC': 'true'}
        cfg['services']['qdrant']['healthcheck'] = {'test': ['CMD', secret]}
        raw = {'services': {'qdrant': {'environment': {'QDRANT__SERVICE__API_KEY': '${WS01_TEST_QDRANT_API_KEY:?required}'}}}}
        with patch.object(life, 'contract_hash', wraps=life.contract_hash) as hashed:
            with self.assertRaisesRegex(gate.Refused, 'CONTRACT_SECRET_EXPOSURE'):
                life.v2_contracts(cfg, raw, RUN, 'qdrant', IDENTITY, 'sha256:' + 'b' * 64)
        hashed.assert_not_called()

    def test_v1_remains_strict_and_is_never_migrated(self):
        self.store.value['version'] = 1; self.store.value.pop('contracts')
        before = copy.deepcopy(self.store.value)
        with patch.object(life, 'digest', return_value='f' * 64), patch.object(life.sys, 'stderr', new_callable=io.StringIO):
            with self.assertRaisesRegex(gate.Refused, 'COMPOSE_CHANGED'):
                life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertEqual(self.store.value, before)
        self.assertNotIn('create', self.fake.events)

    def test_reordered_mounts_pass_pre_and_post_verify(self):
        self.fake.snapshot_overrides['mounts'] = mount_fixture()
        life.create_only(RUN, 'test-context', self.factory, self.store)
        original = self.fake.snapshot
        def reordered_snapshot():
            result = original()
            result['mounts'] = list(reversed(result['mounts']))
            return result
        with patch.object(self.fake, 'snapshot', side_effect=reordered_snapshot):
            result = life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(result['state'], 'RUN_READY')
        self.assertEqual(self.fake.events.count('start'), 1)
        self.assertNotIn('stop', self.fake.events)

    def test_post_verify_mount_change_still_stops(self):
        self.fake.snapshot_overrides['mounts'] = mount_fixture()
        life.create_only(RUN, 'test-context', self.factory, self.store)
        original = self.fake.snapshot
        def changed_snapshot():
            result = original()
            result['mounts'] = copy.deepcopy(result['mounts'])
            if self.fake.started: result['mounts'][1]['Source'] = '/other'
            return result
        with patch.object(self.fake, 'snapshot', side_effect=changed_snapshot):
            with self.assertRaisesRegex(gate.Refused, 'RESOURCE_IDENTITY_CHANGED'):
                life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])

    def test_create_only_persists_verified_and_never_starts(self):
        result = life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertEqual(result['state'], 'CREATED_VERIFIED')
        self.assertEqual(self.store.states, ['PREPARED', 'CREATING', 'CREATED', 'CREATED_VERIFIED'])
        self.assertEqual(self.store.value['resources']['container_id'], 'a' * 64)
        self.assertNotIn('start', self.fake.events)
        self.assertFalse(hasattr(life, 'execute'))

    def test_create_only_manifest_write_failure_never_starts(self):
        self.store.fail_states = {'CREATED_VERIFIED'}
        with self.assertRaises(OSError):
            life.create_only(RUN, 'test-context', self.factory, self.store)
        self.assertNotIn('start', self.fake.events)
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')

    def test_start_without_explicit_authorization_is_refused(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        self.fake.events.clear()
        with self.assertRaisesRegex(gate.Refused, 'START_AUTHORIZATION_REQUIRED'):
            life.start_run(RUN, 'test-context', backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value['state'], 'CREATED_VERIFIED')
        self.assertNotIn('start', self.fake.events)
        self.assertNotIn('snapshot', self.fake.events)

    def test_start_cli_requires_explicit_authorization_flag(self):
        arguments = ['lifecycle.py', 'start', '--context', 'test-context', '--run', RUN]
        with patch.object(sys, 'argv', arguments), patch.object(life, 'start_run', side_effect=gate.Refused('START_AUTHORIZATION_REQUIRED')) as start, \
             patch.object(life.sys, 'stderr', new_callable=io.StringIO):
            self.assertEqual(life.main(), 1)
            self.assertIs(start.call_args.kwargs['authorized'], False)
        with patch.object(sys, 'argv', arguments + ['--authorize-start']), \
             patch.object(life, 'start_run', return_value={'run': RUN, 'state': 'RUN_READY'}) as start, \
             patch.object(life.sys, 'stdout', new_callable=io.StringIO):
            self.assertEqual(life.main(), 0)
            self.assertIs(start.call_args.kwargs['authorized'], True)

    def test_start_wrong_run_is_refused(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        self.fake.events.clear()
        with self.assertRaisesRegex(gate.Refused, 'MANIFEST_UNKNOWN'):
            life.start_run('ws01st' + '2' * 24, 'test-context', authorized=True,
                           backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value['state'], 'CREATED_VERIFIED')
        self.assertNotIn('start', self.fake.events)

    def test_start_wrong_context_is_refused(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        self.fake.events.clear()
        with self.assertRaisesRegex(gate.Refused, 'CONTEXT_MISMATCH'):
            life.start_run(RUN, 'other-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value['state'], 'CREATED_VERIFIED')
        self.assertNotIn('start', self.fake.events)

    def test_start_changed_engine_is_refused(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        self.fake.events.clear(); self.fake.context_changes = True
        with self.assertRaisesRegex(gate.Refused, 'DOCKER_IDENTITY_CHANGED'):
            life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertNotIn('start', self.fake.events)
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')

    def test_start_changed_config_hash_is_refused(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        self.store.value['version'] = 1
        self.store.value.pop('contracts')
        self.fake.events.clear(); self.store.value['compose_sha256'] = '0' * 64
        with self.assertRaisesRegex(gate.Refused, 'COMPOSE_CHANGED'):
            life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertNotIn('start', self.fake.events)

    def test_start_changed_container_id_is_refused(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        self.fake.events.clear(); self.fake.snapshot_id = 'd' * 64
        with self.assertRaisesRegex(gate.Refused, 'RESOURCE_IDENTITY_CHANGED'):
            life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertNotIn('start', self.fake.events)
        self.assertNotIn('stop', self.fake.events)

    def test_start_changed_image_network_volume_or_mount_is_refused(self):
        changes = {'image_id': 'sha256:' + 'e' * 64, 'network_id': 'd' * 64,
                   'volume': {'id': 'other'}, 'mounts': [{'Destination': '/unexpected'}],
                   'networks': ['omni-commerce-ai_default']}
        for key, value in changes.items():
            with self.subTest(field=key):
                fake = FakeDocker('test-context', 'postgres', RUN)
                store = MemoryStore()
                factory = lambda context, service, run: fake
                legacy_fixture('postgres', 'test-context', factory, store, RUN)
                life.create_only(RUN, 'test-context', factory, store)
                fake.events.clear(); fake.snapshot_overrides[key] = value
                with self.assertRaisesRegex(gate.Refused, 'RESOURCE_IDENTITY_CHANGED'):
                    life.start_run(RUN, 'test-context', authorized=True, backend_factory=factory, store=store)
                self.assertNotIn('start', fake.events)

    def test_start_invalid_recorded_container_id_is_refused(self):
        life.create_only(RUN, 'test-context', self.factory, self.store)
        self.fake.events.clear(); self.store.value['resources']['container_id'] = 'short-id'
        with self.assertRaisesRegex(gate.Refused, 'CONTAINER_ID_INVALID'):
            life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertNotIn('start', self.fake.events)

    def test_repeated_start_is_refused_without_changes(self):
        self.execute(); self.fake.events.clear()
        with self.assertRaisesRegex(gate.Refused, 'RUN_STATE_INVALID'):
            life.start_run(RUN, 'test-context', authorized=True, backend_factory=self.factory, store=self.store)
        self.assertEqual(self.store.value['state'], 'RUN_READY')
        self.assertEqual(self.fake.events, [])

    def test_verify_failure_never_starts(self):
        self.fake.fail = 'snapshot'
        with self.assertRaises(gate.Refused): self.execute()
        self.assertNotIn('start', self.fake.events)
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')

    def test_create_failure_never_starts_or_retries(self):
        self.fake.fail = 'create'
        with self.assertRaises(gate.Refused): self.execute()
        self.assertNotIn('start', self.fake.events)
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        with self.assertRaises(gate.Refused): self.execute()

    def test_unknown_context_and_freshness_fail_before_create(self):
        self.fake.context_changes = True
        with self.assertRaises(gate.Refused): self.execute()
        self.assertNotIn('create', self.fake.events)

    def test_post_verify_detects_changed_volume(self):
        self.fake.change_after = True
        with self.assertRaisesRegex(gate.Refused, 'RESOURCE_IDENTITY_CHANGED'): self.execute()
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])
        self.assertEqual(self.store.value['diagnostics'][-1]['failure'], 'RESOURCE_IDENTITY_CHANGED')

    def test_start_failure_before_running_records_stopped_without_stop(self):
        self.fake.start_failure = 'before'
        with self.assertRaisesRegex(gate.Refused, 'START_FAILED'): self.execute()
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(diagnostic['phase'], 'START')
        self.assertFalse(diagnostic['before_stop']['running'])
        self.assertEqual(diagnostic['before_stop']['status'], 'created')
        self.assertFalse(diagnostic['stop_attempted'])
        self.assertNotIn('stop', self.fake.events)

    def test_start_failure_after_running_stops_exact_container_and_rechecks(self):
        self.fake.start_failure = 'after'
        with self.assertRaisesRegex(gate.Refused, 'START_FAILED'): self.execute()
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])
        self.assertTrue(diagnostic['before_stop']['running'])
        self.assertFalse(diagnostic['after_stop']['running'])
        self.assertEqual(self.fake.events.count('target_state'), 2)

    def test_failed_start_with_empty_networks_records_anomaly_and_never_retries(self):
        self.fake.start_failure = 'after'; self.fake.networks_after_failure = {}
        with self.assertRaisesRegex(gate.Refused, 'START_FAILED'): self.execute()
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(diagnostic['start_failure_network'], 'NETWORKS_EMPTY')
        self.assertEqual(diagnostic['start_failure_network_keys'], [])
        self.assertLess(self.fake.events.index('target_networks'), self.fake.events.index('stop'))
        self.assertEqual(self.fake.events.count('start'), 1)
        self.assertEqual(self.fake.events.count('create'), 1)
        with self.assertRaises(gate.Refused): self.execute()
        self.assertEqual(self.fake.events.count('start'), 1)

    def test_failed_start_network_inspection_failure_still_contains_container(self):
        self.fake.start_failure = 'after'; self.fake.fail = 'target_networks'
        with self.assertRaisesRegex(gate.Refused, 'START_FAILED'): self.execute()
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(diagnostic['start_failure_network'], 'NETWORKS_UNKNOWN')
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])

    def test_stop_failure_is_unknown_and_preserves_diagnostics(self):
        self.fake.start_failure = 'after'; self.fake.stop_failure = True
        with self.assertRaises(gate.Refused): self.execute()
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertEqual(diagnostic['stop_command'], 'FAILED')
        self.assertEqual(diagnostic['stop_failure'], 'STOP_FAILED')
        self.assertTrue(diagnostic['after_stop']['running'])
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])

    def test_stop_success_but_still_running_is_unknown(self):
        self.fake.start_failure = 'after'; self.fake.stop_keeps_running = True
        with self.assertRaises(gate.Refused): self.execute()
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertEqual(diagnostic['stop_command'], 'SUCCEEDED')
        self.assertTrue(diagnostic['after_stop']['running'])

    def test_stop_failure_even_if_stopped_remains_unknown(self):
        self.fake.start_failure = 'after'; self.fake.stop_failure = True
        self.fake.stop_failure_after_stopping = True
        with self.assertRaises(gate.Refused): self.execute()
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertEqual(diagnostic['stop_command'], 'FAILED')
        self.assertFalse(diagnostic['after_stop']['running'])

    def test_post_verify_failure_stops_and_rechecks(self):
        self.fake.change_after = True
        with self.assertRaisesRegex(gate.Refused, 'RESOURCE_IDENTITY_CHANGED'): self.execute()
        diagnostic = self.store.value['diagnostics'][-1]
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(diagnostic['phase'], 'POST_VERIFY')
        self.assertTrue(diagnostic['stop_attempted'])
        self.assertFalse(diagnostic['after_stop']['running'])

    def test_other_run_project_is_never_stopped(self):
        self.fake.start_failure = 'after'
        self.fake.target_project = 'ws01st' + '2' * 24
        with self.assertRaises(gate.Refused): self.execute()
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertEqual(self.store.value['diagnostics'][-1]['containment_failure'], 'TARGET_IDENTITY_MISMATCH')
        self.assertEqual(self.fake.stopped_ids, [])

    def test_unrecognized_container_id_is_never_stopped(self):
        self.fake.start_failure = 'after'; self.fake.target_id = 'b' * 64
        with self.assertRaises(gate.Refused): self.execute()
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertEqual(self.fake.stopped_ids, [])

    def test_unknown_target_state_is_never_stopped(self):
        self.fake.start_failure = 'after'; self.fake.status_override = 'unknown'
        with self.assertRaises(gate.Refused): self.execute()
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertEqual(self.store.value['diagnostics'][-1]['containment_failure'], 'TARGET_STATE_UNKNOWN')
        self.assertEqual(self.fake.stopped_ids, [])

    def test_other_backend_run_is_never_stopped(self):
        manifest = copy.deepcopy(self.store.value)
        manifest['resources'] = {'container_id': 'a' * 64}
        self.fake.run = 'ws01st' + '2' * 24
        state, diagnostic = life.contain_started_container(manifest, self.fake, 'START', gate.Refused('START_FAILED'))
        self.assertEqual(state, 'FAILED_UNKNOWN')
        self.assertEqual(diagnostic['containment_failure'], 'TARGET_RUN_MISMATCH')
        self.assertNotIn('stop', self.fake.events)

    def test_docker_failure_diagnostics_do_not_store_stderr(self):
        error = life.DockerFailure('stop', 'NONZERO_EXIT', 1, 'sensitive example output')
        details = life.diagnostic_error(error)
        self.assertEqual(details['docker']['returncode'], 1)
        self.assertEqual(len(details['docker']['stderr_sha256']), 64)
        self.assertNotIn('sensitive example output', json.dumps(details))

    def test_stop_subprocess_failure_keeps_sanitized_metadata(self):
        backend = life.Docker('test-context', 'postgres', RUN)
        failure = type('Result', (), {'returncode': 7, 'stderr': 'sensitive example output'})()
        with patch.object(life.subprocess, 'run', return_value=failure):
            with self.assertRaises(life.DockerFailure) as raised:
                backend.stop('a' * 64)
        detail = raised.exception.details
        self.assertEqual((detail['operation'], detail['returncode']), ('stop', 7))
        self.assertNotIn('sensitive example output', json.dumps(detail))

    def test_repeated_compensation_does_not_stop_already_stopped_container(self):
        self.fake.start_failure = 'after'
        with self.assertRaises(gate.Refused): self.execute()
        state, diagnostic = life.contain_started_container(self.store.value, self.fake, 'RETRY', gate.Refused('RECHECK'))
        self.assertEqual(state, 'FAILED_STOPPED')
        self.assertFalse(diagnostic['stop_attempted'])
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])

    def test_manifest_failure_after_start_still_stops_and_records_failure(self):
        self.store.fail_states = {'RUN_READY'}
        with self.assertRaises(OSError): self.execute()
        self.assertEqual(self.store.value['state'], 'FAILED_STOPPED')
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])
        self.assertEqual(self.store.value['diagnostics'][-1]['failure'], 'OSError')
        self.assertTrue(self.store.lock.released)

    def test_manifest_failure_when_recording_containment_retains_lock(self):
        self.fake.start_failure = 'after'
        self.store.fail_states = {'FAILED_STOPPED'}
        with patch.object(life.sys, 'stderr') as stderr:
            with self.assertRaisesRegex(gate.Refused, 'FAILURE_MANIFEST_PERSISTENCE_FAILED'): self.execute()
        self.assertEqual(self.fake.stopped_ids, ['a' * 64])
        self.assertEqual(self.store.value['state'], 'STARTING')
        self.assertFalse(self.store.lock.released)
        output = ''.join(c.args[0] for c in stderr.write.call_args_list)
        self.assertIn('MANIFEST_WRITE_FAILED', output)
        self.assertIn('"stop_command": "SUCCEEDED"', output)
        self.assertIn('a' * 64, output)

    def test_manifest_failure_before_start_does_not_start_or_stop(self):
        self.store.fail_states = {'STARTING'}
        with self.assertRaises(OSError): self.execute()
        self.assertEqual(self.store.value['state'], 'FAILED_UNKNOWN')
        self.assertNotIn('start', self.fake.events)
        self.assertNotIn('stop', self.fake.events)

    def test_modified_compose_refuses_before_create(self):
        self.store.value['version'] = 1
        self.store.value.pop('contracts')
        self.store.value['compose_sha256'] = '0' * 64
        with self.assertRaisesRegex(gate.Refused, 'COMPOSE_CHANGED'): self.execute()
        self.assertNotIn('create', self.fake.events)

    def test_config_rejects_dev_volume_network_and_ports(self):
        config = good_config(RUN)
        config['services']['postgres']['volumes'][0]['source'] = 'omni-commerce-ai_omni_postgres_data'
        with self.assertRaises(gate.Refused): life.validate_config(config, RUN, 'postgres')
        config = good_config(RUN); config['networks']['test_data']['external'] = True
        with self.assertRaises(gate.Refused): life.validate_config(config, RUN, 'postgres')
        config = good_config(RUN); config['services']['postgres']['ports'] = ['5432:5432']
        with self.assertRaises(gate.Refused): life.validate_config(config, RUN, 'postgres')
        config = good_config(RUN); config['services']['postgres']['depends_on'] = {'redis': {}}
        with self.assertRaises(gate.Refused): life.validate_config(config, RUN, 'postgres')
        config = good_config(RUN); config['services']['postgres']['links'] = ['redis']
        with self.assertRaises(gate.Refused): life.validate_config(config, RUN, 'postgres')

    def test_docker_commands_are_explicit_and_scoped(self):
        backend = life.Docker('test-context', 'postgres', RUN)
        with patch.object(backend, 'call') as call:
            backend.create(); backend.start('a' * 64); backend.stop('a' * 64)
        create = call.call_args_list[0].args
        self.assertIn('--env-file', create); self.assertIn('-f', create); self.assertIn('--no-build', create)
        self.assertNotIn('--no-deps', create)
        self.assertEqual(create[-1], 'postgres')
        self.assertEqual(call.call_args_list[1].args, ('start', 'a' * 64))
        self.assertEqual(call.call_args_list[2].args, ('stop', 'a' * 64))

    def test_snapshot_checks_network_id_against_container(self):
        backend = life.Docker('test-context', 'postgres', RUN)
        cid, nid = 'a' * 64, 'c' * 64
        vol = RUN + '_test_postgres_data'; net = RUN + '_test_data'
        container = {'id': cid, 'project': RUN, 'service': 'postgres', 'state': 'created', 'running': False,
                     'image': 'sha256:' + 'b' * 64, 'mode': net, 'privileged': False,
                     'host_ports': {}, 'ports': {'5432/tcp': None}, 'networks': {net: {'NetworkID': '', 'EndpointID': ''}},
                     'mounts': [{'Destination': '/var/lib/postgresql/data', 'Type': 'volume', 'Name': vol, 'RW': True}]}
        container['mounts'].append({'Type': 'bind', 'Source': 'fixture', 'Destination': '/run/ws01/postgres/bootstrap.password', 'RW': False})
        network = {'id': nid, 'name': net, 'project': RUN, 'logical': 'test_data', 'internal': True,
                   'driver': 'bridge', 'containers': {}}
        volume = {'name': vol, 'project': RUN, 'logical': 'test_postgres_data', 'driver': 'local'}

        def simulated(*args, **kwargs):
            if args[:2] == ('ps', '-aq'): return cid
            if args[:3] == ('volume', 'ls', '-q'): return vol
            if args[:3] == ('network', 'ls', '-q'): return nid
            if args[:3] == ('inspect', '--type', 'container'): return json.dumps(container)
            if args[:2] == ('network', 'inspect'):
                return nid if '{{.Id}}' in args else json.dumps(network)
            if args[:2] == ('volume', 'inspect'):
                return '2026-01-01T00:00:00Z' if '{{.CreatedAt}}' in args else json.dumps(volume)
            if args[:2] == ('image', 'inspect'): return 'sha256:' + 'b' * 64
            raise AssertionError('unexpected mock Docker command')

        with patch.object(backend, 'call', side_effect=simulated):
            snapshot = backend.snapshot()
            self.assertEqual(snapshot['network_id'], nid)
            self.assertEqual(snapshot['network_phase'], 'NETWORK_CONFIGURED_PENDING_START')
            container['state'] = 'running'
            container['running'] = True
            container['networks'][net]['NetworkID'] = 'd' * 64
            with self.assertRaisesRegex(gate.Refused, 'NETWORK_ID_MISMATCH'): backend.snapshot()
            container['networks'][net] = {'NetworkID': nid, 'EndpointID': 'e' * 64}
            network['containers'] = {cid: {'EndpointID': 'e' * 64}}
            self.assertEqual(backend.snapshot()['network_phase'], 'NETWORK_CONNECTED')

    def test_container_port_unknown_is_refused_before_start(self):
        container, volume, network = {}, {}, {}
        # A missing port map must not be treated as an empty, safe map.
        container.update({'project': RUN, 'service': 'postgres', 'state': 'created', 'running': False, 'image': 'sha256:'+'b'*64,
                          'mode': RUN+'_test_data', 'privileged': False, 'host_ports': {}, 'ports': None})
        with self.assertRaisesRegex(gate.Refused, 'HOST_PORT_UNKNOWN_OR_PUBLISHED'):
            gate.validate(RUN, 'postgres', container, 'sha256:'+'b'*64, network, volume)

    def test_manifest_atomic_replacement_and_run_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = life.ManifestStore(Path(tmp))
            record = {'run': RUN, 'project': RUN, 'state': 'PREPARED'}
            store.write(record, new=True)
            record['state'] = 'CREATING'; store.write(record)
            self.assertEqual(store.read(RUN)['state'], 'CREATING')
            with self.assertRaises(gate.Refused): store.read('ws01st' + '2' * 24)
            self.assertEqual(len(list(Path(tmp).glob('*.tmp'))), 0)
            lock = store.claim(RUN)
            with self.assertRaisesRegex(gate.Refused, 'RUN_LOCKED_OR_INTERRUPTED'): store.claim(RUN)
            lock.unlink()

    def test_two_processes_compete_for_one_run_start(self):
        """Real filesystem lock; Docker behavior is exclusively fake in both processes."""
        ctx = multiprocessing.get_context('spawn')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compose, env_file = root / 'fixture-compose.txt', root / 'fixture-env.txt'
            compose.write_text('non-secret compose fixture\n', encoding='utf-8')
            env_file.write_text('non-secret environment fixture\n', encoding='utf-8')
            store = life.ManifestStore(root)
            before = FakeDocker('test-context', 'postgres', RUN).snapshot()
            contracts = life.v2_contracts(good_config(RUN), None, RUN, 'postgres', IDENTITY, 'sha256:' + 'b' * 64)
            manifest = {'version': 2, 'run': RUN, 'project': RUN, 'service': 'postgres', 'contracts': contracts,
                        'secret_identities': {'bootstrap.password': {'device': 1, 'inode': 2}},
                        'secret_binding_sha256': life.contract_hash({'shared_sha256': contracts['shared_sha256'],
                                                                    'secret_identities': {'bootstrap.password': {'device': 1, 'inode': 2}}}),
                        'identity': dict(IDENTITY), 'compose_sha256': life.digest(compose),
                        'env_sha256': life.digest(env_file), 'state': 'CREATED_VERIFIED', 'resources': before}
            store.write(manifest, new=True)
            barrier, rejected, finished = ctx.Barrier(2), ctx.Event(), ctx.Event()
            acquired, starts, stops = ctx.Value('i', 0), ctx.Value('i', 0), ctx.Value('i', 0)
            results, transitions = ctx.Queue(), ctx.Queue()
            args = (str(root), str(compose), str(env_file), barrier, rejected, finished,
                    acquired, starts, stops, results, transitions)
            workers = [ctx.Process(target=concurrent_start_worker, args=args) for _ in range(2)]
            try:
                for worker in workers:
                    worker.start()
                self.assertEqual(len({worker.pid for worker in workers}), 2)
                for worker in workers:
                    worker.join(timeout=20)
                self.assertTrue(all(not worker.is_alive() for worker in workers), 'worker timeout')
                self.assertEqual([worker.exitcode for worker in workers], [0, 0])
                outcomes = [results.get(timeout=5) for _ in range(3)]
                self.assertCountEqual(outcomes, [('first_refused', 'RUN_LOCKED_OR_INTERRUPTED'),
                                                ('success', 'RUN_READY'), ('retry_refused', 'RUN_STATE_INVALID')])
                self.assertEqual(acquired.value, 1)
                self.assertEqual(starts.value, 1)
                self.assertEqual(stops.value, 0)
                self.assertEqual([transitions.get(timeout=5), transitions.get(timeout=5)], ['STARTING', 'RUN_READY'])
                with self.assertRaises(queue.Empty):
                    transitions.get(timeout=0.5)
                self.assertEqual(store.read(RUN)['state'], 'RUN_READY')
                self.assertFalse((root / (RUN + '.lock')).exists())
                print('MULTIPROCESS_LOCK_EVIDENCE acquired=1 start=1 stop=0 final=RUN_READY retry=RUN_STATE_INVALID')
            finally:
                for worker in workers:
                    if worker.is_alive():
                        worker.terminate()
                    if worker.pid is not None:
                        worker.join(timeout=5)
                results.close(); results.join_thread()
                transitions.close(); transitions.join_thread()

    def test_two_processes_compete_for_one_run_create(self):
        ctx = multiprocessing.get_context('spawn')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); compose = root / 'compose.fixture'; env = root / 'env.fixture'
            compose.write_text('fixture', encoding='utf-8'); env.write_text('fixture', encoding='utf-8')
            store = life.ManifestStore(root)
            contracts = life.v2_contracts(good_config(RUN), None, RUN, 'postgres', IDENTITY, 'sha256:' + 'b' * 64)
            store.write({'version': 2, 'run': RUN, 'project': RUN, 'service': 'postgres', 'contracts': contracts,
                         'identity': dict(IDENTITY), 'compose_sha256': life.digest(compose),
                         'env_sha256': life.digest(env), 'state': 'PREPARED', 'resources': None}, new=True)
            barrier, rejected, finished = ctx.Barrier(2), ctx.Event(), ctx.Event()
            acquired, starts, stops, creates = ctx.Value('i', 0), ctx.Value('i', 0), ctx.Value('i', 0), ctx.Value('i', 0)
            results, transitions = ctx.Queue(), ctx.Queue()
            args = (str(root), str(compose), str(env), barrier, rejected, finished,
                    acquired, starts, stops, creates, results, transitions)
            workers = [ctx.Process(target=concurrent_create_worker, args=args) for _ in range(2)]
            try:
                for worker in workers: worker.start()
                for worker in workers: worker.join(timeout=20)
                self.assertTrue(all(not worker.is_alive() for worker in workers))
                self.assertEqual([worker.exitcode for worker in workers], [0, 0])
                self.assertCountEqual([results.get(timeout=5) for _ in range(3)],
                                      [('first_refused', 'RUN_LOCKED_OR_INTERRUPTED'),
                                       ('success', 'CREATED_VERIFIED'), ('retry_refused', 'RUN_STATE_INVALID')])
                self.assertEqual(acquired.value, 1)
                self.assertEqual(creates.value, 1)
                self.assertEqual((starts.value, stops.value), (0, 0))
                self.assertEqual([transitions.get(timeout=5) for _ in range(3)],
                                 ['CREATING', 'CREATED', 'CREATED_VERIFIED'])
                self.assertEqual(store.read(RUN)['state'], 'CREATED_VERIFIED')
                self.assertFalse((root / (RUN + '.lock')).exists())
            finally:
                for worker in workers:
                    if worker.is_alive(): worker.terminate()
                    if worker.pid is not None: worker.join(timeout=5)
                results.close(); results.join_thread(); transitions.close(); transitions.join_thread()

    def test_late_create_and_start_do_not_overwrite_success(self):
        for phase in ('create', 'start'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); compose = root / 'compose.fixture'; env = root / 'env.fixture'
                compose.write_text('fixture', encoding='utf-8'); env.write_text('fixture', encoding='utf-8')
                store = life.ManifestStore(root)
                store.write({'version': 1, 'run': RUN, 'project': RUN, 'service': 'postgres',
                             'identity': dict(IDENTITY), 'compose_sha256': life.digest(compose),
                             'env_sha256': life.digest(env), 'state': 'PREPARED', 'resources': None}, new=True)
                read_done, winner_done = threading.Event(), threading.Event()
                class DelayedStore(life.ManifestStore):
                    def __init__(self, directory): super().__init__(directory); self.read_count = 0
                    def read(self, run):
                        value = super().read(run); self.read_count += 1
                        if self.read_count == 1:
                            read_done.set()
                            if not winner_done.wait(10): raise RuntimeError('winner timeout')
                        return value
                late_store = DelayedStore(root); first = FakeDocker('test-context', 'postgres', RUN)
                late = FakeDocker('test-context', 'postgres', RUN); outcome = []
                with patch.object(life, 'COMPOSE', compose), patch.object(life, 'ENV_FILE', env), \
                     patch.object(life.subprocess, 'run', side_effect=AssertionError('real subprocess forbidden')):
                    if phase == 'start': life.create_only(RUN, 'test-context', lambda c,s,r:first, store)
                    def invoke_late():
                        try:
                            if phase == 'create': life.create_only(RUN, 'test-context', lambda c,s,r:late, late_store)
                            else: life.start_run(RUN, 'test-context', authorized=True, backend_factory=lambda c,s,r:late, store=late_store)
                        except BaseException as exc: outcome.append(str(exc))
                        else: outcome.append('UNEXPECTED_SUCCESS')
                    worker = threading.Thread(target=invoke_late); worker.start()
                    try:
                        self.assertTrue(read_done.wait(10))
                        if phase == 'create': life.create_only(RUN, 'test-context', lambda c,s,r:first, store)
                        else: life.start_run(RUN, 'test-context', authorized=True, backend_factory=lambda c,s,r:first, store=store)
                    finally:
                        winner_done.set(); worker.join(timeout=10)
                    self.assertFalse(worker.is_alive())
                    self.assertEqual(outcome, ['RUN_STATE_INVALID'])
                    self.assertEqual(store.read(RUN)['state'], 'CREATED_VERIFIED' if phase == 'create' else 'RUN_READY')
                    self.assertEqual(late.events, [])
                    self.assertFalse((root / (RUN + '.lock')).exists())

    def test_unreliable_locked_read_retains_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); store=life.ManifestStore(root)
            store.write({'version':1,'run':RUN,'project':RUN,'service':'postgres','identity':dict(IDENTITY),
                         'state':'PREPARED','resources':None},new=True)
            class ReadFailStore(life.ManifestStore):
                def __init__(self, directory): super().__init__(directory); self.read_count=0
                def read(self, run):
                    self.read_count+=1
                    if self.read_count==2: raise OSError('injected read failure')
                    return super().read(run)
            fake=FakeDocker('test-context','postgres',RUN)
            with self.assertRaises(OSError): life.create_only(RUN,'test-context',lambda c,s,r:fake,ReadFailStore(root))
            self.assertEqual(store.read(RUN)['state'],'PREPARED')
            self.assertTrue((root/(RUN+'.lock')).exists())
            self.assertEqual(fake.events,[])

    def test_failed_unknown_persisted_releases_lock_but_rejects_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); compose=root/'compose.fixture'; env=root/'env.fixture'
            compose.write_text('fixture'); env.write_text('fixture'); store=life.ManifestStore(root)
            store.write({'version':1,'run':RUN,'project':RUN,'service':'postgres','identity':dict(IDENTITY),
                         'compose_sha256':life.digest(compose),'env_sha256':life.digest(env),
                         'state':'PREPARED','resources':None},new=True)
            fake=FakeDocker('test-context','postgres',RUN); fake.fail='snapshot'
            with patch.object(life,'COMPOSE',compose),patch.object(life,'ENV_FILE',env):
                with self.assertRaisesRegex(gate.Refused,'SIMULATED_FAILURE'):
                    life.create_only(RUN,'test-context',lambda c,s,r:fake,store)
                self.assertEqual(store.read(RUN)['state'],'FAILED_UNKNOWN')
                self.assertFalse((root/(RUN+'.lock')).exists())
                with self.assertRaisesRegex(gate.Refused,'RUN_STATE_INVALID'):
                    life.create_only(RUN,'test-context',lambda c,s,r:fake,store)
            self.assertEqual(fake.events.count('create'),1)

    def test_failed_unknown_write_failure_retains_real_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); compose=root/'compose.fixture'; env=root/'env.fixture'
            compose.write_text('fixture'); env.write_text('fixture'); base=life.ManifestStore(root)
            base.write({'version':1,'run':RUN,'project':RUN,'service':'postgres','identity':dict(IDENTITY),
                        'compose_sha256':life.digest(compose),'env_sha256':life.digest(env),
                        'state':'PREPARED','resources':None},new=True)
            class WriteFailStore(life.ManifestStore):
                def write(self, value, new=False):
                    if value['state']=='FAILED_UNKNOWN': raise OSError('injected write failure')
                    return super().write(value,new=new)
            fake=FakeDocker('test-context','postgres',RUN); fake.fail='snapshot'
            with patch.object(life,'COMPOSE',compose),patch.object(life,'ENV_FILE',env), \
                 patch.object(life.sys,'stderr',new_callable=io.StringIO):
                with self.assertRaisesRegex(gate.Refused,'FAILURE_MANIFEST_PERSISTENCE_FAILED'):
                    life.create_only(RUN,'test-context',lambda c,s,r:fake,WriteFailStore(root))
            self.assertEqual(base.read(RUN)['state'],'CREATED')
            self.assertTrue((root/(RUN+'.lock')).exists())
            self.assertNotIn('start',fake.events)

    def test_successful_create_lock_release_failure_preserves_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); compose=root/'compose.fixture'; env=root/'env.fixture'
            compose.write_text('fixture'); env.write_text('fixture'); base=life.ManifestStore(root)
            base.write({'version':1,'run':RUN,'project':RUN,'service':'postgres','identity':dict(IDENTITY),
                        'compose_sha256':life.digest(compose),'env_sha256':life.digest(env),
                        'state':'PREPARED','resources':None},new=True)
            class StuckLock:
                def unlink(self, missing_ok=False): raise PermissionError('injected')
            class StuckStore(life.ManifestStore):
                def claim(self, run): super().claim(run); return StuckLock()
            fake=FakeDocker('test-context','postgres',RUN)
            with patch.object(life,'COMPOSE',compose),patch.object(life,'ENV_FILE',env), \
                 patch.object(life.sys,'stderr',new_callable=io.StringIO) as stderr:
                with self.assertRaisesRegex(gate.Refused,'RUN_LOCK_RELEASE_FAILED'):
                    life.create_only(RUN,'test-context',lambda c,s,r:fake,StuckStore(root))
            self.assertIn('RUN_LOCK_RELEASE_FAILED',stderr.getvalue())
            self.assertEqual(base.read(RUN)['state'],'CREATED_VERIFIED')
            self.assertTrue((root/(RUN+'.lock')).exists())
            self.assertNotIn('start',fake.events)


if __name__ == '__main__':
    unittest.main(verbosity=2)
