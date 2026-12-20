"""Guard regression checks: no Docker mutations and no application imports."""
import importlib.util
import copy
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("gate", Path(__file__).with_name("gate.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

RUN = "ws01st" + "1" * 24
IMAGE = "sha256:" + "a" * 64


def fixture(service="postgres"):
    _, logical, dest = gate.SERVICES[service]
    vol = RUN + "_" + logical
    net = RUN + "_test_data"
    cid, nid, eid = 'b' * 64, 'c' * 64, 'd' * 64
    container = {"id": cid, "project": RUN, "service": service, "state": "running", "running": True, "image": IMAGE,
                 "mode": net, "privileged": False, "host_ports": {}, "ports": {"5432/tcp": None},
                 "networks": {net: {"NetworkID": nid, "EndpointID": eid}}, "mounts": [{"Destination": dest, "Type": "volume", "Name": vol, "RW": True}]}
    if service == 'postgres':
        container['mounts'].append({'Type': 'bind', 'Source': 'fixture', 'Destination': '/run/ws01/postgres/bootstrap.password', 'RW': False})
    volume = {"name": vol, "project": RUN, "logical": logical, "driver": "local"}
    network = {"id": nid, "name": net, "project": RUN, "logical": "test_data", "internal": True,
               "driver": "bridge", "containers": {cid: {"EndpointID": eid}}}
    return container, volume, network


class GateTests(unittest.TestCase):
    def setUp(self):
        self.container, self.volume, self.network = fixture()
        self.path_patch = patch.object(gate, 'same_path', return_value=True)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)

    def test_postgres_secret_mount_requires_readonly_exact_identity(self):
        self.check()
        self.container['mounts'][1]['RW'] = True
        self.check('SECRET_MOUNT_MISMATCH')
        self.container['mounts'][1]['RW'] = False
        with patch.object(gate, 'same_path', return_value=False):
            self.check('SECRET_MOUNT_MISMATCH')
        self.container['mounts'].pop()
        self.check('MOUNT_SET_MISMATCH')

    def check(self, expected=None):
        if expected:
            with self.assertRaisesRegex(gate.Refused, expected):
                gate.validate(RUN, "postgres", self.container, IMAGE, self.network, self.volume)
        else:
            self.assertTrue(gate.validate(RUN, "postgres", self.container, IMAGE, self.network, self.volume))

    def test_correct_metadata_passes(self):
        self.check()

    def test_each_non_redis_service_has_its_own_contract(self):
        for service in ("postgres", "qdrant", "minio"):
            container, volume, network = fixture(service)
            self.assertTrue(gate.validate(RUN, service, container, IMAGE, network, volume))

    def test_existing_project_resource_refuses_fresh_run(self):
        with patch.object(gate, "lines", return_value=["occupied"]):
            with self.assertRaisesRegex(gate.Refused, "PROJECT_CONTAINERS_EXIST"):
                gate.verify_fresh(RUN)

    def test_compose_config_uses_only_explicit_inputs(self):
        with patch.dict(gate.os.environ, {"WS01_FAKE_SECRET": "must_not_propagate", "COMPOSE_FILE": "bad"}):
            with patch.object(gate.subprocess, "run") as run:
                run.return_value.returncode = 0
                gate.verify_compose_config(RUN)
                args, kwargs = run.call_args
                self.assertIn("--env-file", args[0])
                self.assertIn("-f", args[0])
                self.assertEqual(kwargs["env"]["COMPOSE_DISABLE_ENV_FILE"], "1")
                self.assertNotIn("WS01_FAKE_SECRET", kwargs["env"])
                self.assertNotIn("COMPOSE_FILE", kwargs["env"])

    def test_metadata_alone_never_authorizes_start(self):
        with patch.object(gate, "inspect"), patch.object(sys, "argv", ["gate.py", "verify", RUN, "postgres"]):
            self.assertEqual(gate.main(), 2)

    def test_development_project_is_refused(self):
        self.container["project"] = "omni-commerce-ai"
        self.check("CONTAINER_IDENTITY_MISMATCH")

    def test_wrong_service_is_refused(self):
        self.container["service"] = "redis"
        self.check("CONTAINER_IDENTITY_MISMATCH")

    def test_wrong_image_is_refused(self):
        self.container["image"] = "sha256:" + "b" * 64
        self.check("IMAGE_MISMATCH")

    def test_development_volume_and_wrong_volume_owner_are_refused(self):
        self.container["mounts"][0]["Name"] = "omni-commerce-ai_omni_postgres_data"
        self.check("DATA_VOLUME_MISMATCH")
        self.container["mounts"][0]["Name"] = RUN + "_test_postgres_data"
        self.volume["project"] = "omni-commerce-ai"
        self.check("VOLUME_IDENTITY_MISMATCH")

    def test_wrong_or_extra_network_is_refused(self):
        self.container["networks"]["omni-commerce-ai_default"] = {}
        self.check("NETWORK_ATTACHMENT_MISMATCH")
        del self.container["networks"]["omni-commerce-ai_default"]
        self.network["project"] = "omni-commerce-ai"
        self.check("NETWORK_IDENTITY_MISMATCH")

    def test_published_or_unknown_ports_are_refused(self):
        self.container["host_ports"] = {"5432/tcp": [{"HostPort": "5432"}]}
        self.check("HOST_PORT_PUBLISHED")
        self.container["host_ports"] = {}
        self.container["ports"] = None
        self.check("HOST_PORT_UNKNOWN_OR_PUBLISHED")

    def test_extra_socket_mount_is_refused(self):
        self.container["mounts"].append({"Type": "bind", "Destination": "/var/run/docker.sock"})
        self.check("MOUNT_SET_MISMATCH")

    def test_privileged_is_refused(self):
        self.container["privileged"] = True
        self.check("NETWORK_OR_PRIVILEGE_INVALID")

    def test_redis_requires_both_read_only_secret_mounts(self):
        container, volume, network = fixture("redis")
        for name in ("users.acl", "health.password"):
            container["mounts"].append({"Destination": "/run/ws01/redis/" + name, "Type": "bind", "Source": "unused", "RW": False})
        with patch.object(gate, "same_path", return_value=True):
            self.assertTrue(gate.validate(RUN, "redis", container, IMAGE, network, volume))
            container["mounts"][-1]["RW"] = True
            with self.assertRaisesRegex(gate.Refused, "SECRET_MOUNT_MISMATCH"):
                gate.validate(RUN, "redis", container, IMAGE, network, volume)

    def test_project_name_alone_is_not_approval(self):
        with self.assertRaisesRegex(gate.Refused, "TARGET_NOT_APPROVED"):
            gate.validate("omni-commerce-ai", "postgres", self.container, IMAGE, self.network, self.volume)


class RuntimeContractTests(unittest.TestCase):
    def setUp(self):
        self.expected = {
            'Image': 'sha256:' + 'a' * 64, 'Cmd': ['redis-server'], 'Entrypoint': ['/entrypoint'],
            'Env': ['SAFE=yes', 'TEST_SECRET=fake-sensitive-value'],
            'Healthcheck': {'Test': ['CMD', 'check'], 'Interval': 100, 'Timeout': 50, 'StartPeriod': 0, 'Retries': 3}, 'User': '1000',
            'WorkingDir': '/work', 'CapAdd': [], 'CapDrop': ['ALL'], 'Privileged': False,
            'RestartPolicy': {'Name': 'no', 'MaximumRetryCount': 0}, 'NetworkMode': RUN + '_test_data',
            'PortBindings': {}, 'ReadonlyRootfs': True, 'SecurityOpt': ['no-new-privileges'],
            'Mounts': [{'Type': 'volume', 'Name': RUN + '_data', 'Source': '/volume', 'Destination': '/data',
                        'Driver': 'local', 'Mode': 'rw', 'RW': True, 'Propagation': ''},
                       {'Type': 'bind', 'Source': '/secret', 'Destination': '/run/secret', 'Mode': 'ro',
                        'RW': False, 'Propagation': 'rprivate'}],
        }

    def test_equal_and_mount_order(self):
        actual = copy.deepcopy(self.expected)
        actual['Mounts'].reverse()
        self.assertIsNone(gate.validate_runtime_config(self.expected, actual))

    def test_each_security_field_mismatch_is_refused(self):
        changes = {
            'Image': 'sha256:' + 'b' * 64, 'Cmd': ['other'], 'Entrypoint': ['/other'],
            'Env': ['SAFE=yes', 'TEST_SECRET=other-fake-secret'],
            'Healthcheck': {'Test': ['CMD', 'other'], 'Interval': 100, 'Timeout': 50, 'StartPeriod': 0, 'Retries': 3},
            'User': '2000', 'WorkingDir': '/other', 'CapAdd': ['SYS_ADMIN'], 'CapDrop': [],
            'Privileged': True, 'RestartPolicy': {'Name': 'always', 'MaximumRetryCount': 0},
            'NetworkMode': 'host', 'PortBindings': {'6379/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '6379'}]},
            'ReadonlyRootfs': False, 'SecurityOpt': [],
        }
        for field, changed in changes.items():
            with self.subTest(field=field):
                actual = copy.deepcopy(self.expected); actual[field] = changed
                with self.assertRaises(gate.Refused) as error:
                    gate.validate_runtime_config(self.expected, actual)
                self.assertNotIn('fake-sensitive-value', str(error.exception))
                self.assertNotIn('other-fake-secret', str(error.exception))
        actual = copy.deepcopy(self.expected); actual['Mounts'][1]['RW'] = True
        with self.assertRaisesRegex(gate.Refused, 'RUNTIME_MOUNTS_MISMATCH'):
            gate.validate_runtime_config(self.expected, actual)

    def test_unknown_missing_duplicate_or_malformed_data_is_refused(self):
        cases = []
        actual = copy.deepcopy(self.expected); actual['UnknownField'] = 'value'; cases.append(actual)
        actual = copy.deepcopy(self.expected); del actual['User']; cases.append(actual)
        actual = copy.deepcopy(self.expected); actual['Env'].append('SAFE=other'); cases.append(actual)
        actual = copy.deepcopy(self.expected); actual['Env'].append('malformed'); cases.append(actual)
        actual = copy.deepcopy(self.expected); actual['Mounts'][0]['Unexpected'] = True; cases.append(actual)
        actual = copy.deepcopy(self.expected); actual['Healthcheck']['Unexpected'] = True; cases.append(actual)
        actual = copy.deepcopy(self.expected); actual['Privileged'] = 0; cases.append(actual)
        actual = copy.deepcopy(self.expected); actual['PortBindings'] = None; cases.append(actual)
        for index, actual in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(gate.Refused): gate.validate_runtime_config(self.expected, actual)

    def test_duplicate_mount_not_erased(self):
        actual = copy.deepcopy(self.expected)
        actual['Mounts'][1] = copy.deepcopy(actual['Mounts'][0])
        with self.assertRaisesRegex(gate.Refused, 'RUNTIME_MOUNTS_MISMATCH'):
            gate.validate_runtime_config(self.expected, actual)


class EffectiveConfigTests(unittest.TestCase):
    def setUp(self):
        self.image = gate.image_defaults(dict(Image=IMAGE, Defaults=dict(
            Cmd=['default'], Entrypoint=['entry'], Env=['A=image', 'B=keep'], User='1000', WorkingDir='/work',
            Healthcheck={'Test': ['CMD', 'probe'], 'Timeout': 77, 'Retries': 2})))
        self.item = dict(image='redis:7-alpine', volumes=[], environment={'A': 'override'})

    def plan(self, **changes):
        return gate.effective_config(dict(self.item, **changes), self.image, IMAGE, RUN, 'redis')

    def test_image_inheritance_and_environment_precedence(self):
        result = self.plan()
        self.assertEqual(result, self.plan(command=None, entrypoint=None, healthcheck=None))
        self.assertEqual(result['Cmd'], ['default'])
        self.assertEqual(result['Entrypoint'], ['entry'])
        self.assertEqual(result['User'], '1000')
        self.assertEqual(result['WorkingDir'], '/work')
        self.assertCountEqual(result['Env'], ['A=override', 'B=keep'])
        self.assertEqual(result['Healthcheck']['Test'], ['CMD', 'probe'])

    def test_command_and_entrypoint_semantics(self):
        self.assertEqual(self.plan(command=['other'])['Entrypoint'], ['entry'])
        self.assertEqual(self.plan(entrypoint=['other'])['Cmd'], None)
        self.assertEqual(self.plan(entrypoint=['other'], command=['arg'])['Cmd'], ['arg'])
        for kwargs in (dict(command=[]), dict(entrypoint=[]), dict(command=''), dict(unapproved=True)):
            with self.assertRaises(gate.Refused):
                self.plan(**kwargs)

    def test_health_merge_duration_and_compose_dollar_round_trip(self):
        result = self.plan(healthcheck=dict(test=['CMD-SHELL', 'echo $$NAME $$$$'], interval='1m2.5s',
                                          start_period='250ms', retries=4))['Healthcheck']
        self.assertEqual(result, dict(Test=['CMD-SHELL', 'echo $NAME $$'], Interval=62500000000,
                                      Timeout=77, StartPeriod=250000000, StartInterval=0, Retries=4))
        self.assertEqual(self.plan(healthcheck={'disable': True})['Healthcheck']['Test'], ['NONE'])
        for override in ({'interval': 'bad'}, {'test': []}, {'unknown': True}):
            with self.assertRaises(gate.Refused):
                self.plan(healthcheck=override)

    def test_unknown_image_or_observation_refused(self):
        with self.assertRaises(gate.Refused):
            gate.image_defaults(dict(Image=IMAGE, Defaults={'Cmd': ['missing-fields']}))
        with self.assertRaises(gate.Refused):
            gate.image_defaults(dict(Image=IMAGE, Defaults=dict(self.image, Unknown=True)))
        expected = self.plan()
        raw = dict(expected, Id='a'*64, ImageRef=self.item['image'])
        for key in list(raw) + ['Unknown']:
            changed = dict(raw)
            if key in changed:
                del changed[key]
            else:
                changed[key] = True
            with self.subTest(key=key), self.assertRaises(gate.Refused):
                gate.observed_config(changed, 'a'*64, self.item['image'], expected, '/data', [])

    def test_engine_null_collections_and_zero_health_defaults(self):
        expected = self.plan()
        raw = dict(expected, Id='a'*64, ImageRef=self.item['image'], CapAdd=None, CapDrop=None,
                   SecurityOpt=None, PortBindings=None, RestartPolicy={'Name': '', 'MaximumRetryCount': 0},
                   Healthcheck=self.image['Healthcheck'])
        actual = gate.observed_config(raw, 'a'*64, self.item['image'], expected, '/data', [])
        gate.validate_runtime_config(expected, actual)


class DesktopPathTests(unittest.TestCase):
    def setUp(self):
        self.expected = gate.ROOT / '.ws01-secrets' / RUN / 'redis' / 'users.acl'
        self.source = '/run/desktop/mnt/host/d/' + '/'.join(self.expected.parts[1:])
        self.clean = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0)

    def evaluate(self, source=None, *, file_exists=True, samefile=True, entry=None):
        with patch.object(gate.Path, 'lstat', return_value=entry or self.clean), \
             patch.object(gate.Path, 'is_file', return_value=file_exists), \
             patch.object(gate.os.path, 'samefile', return_value=samefile):
            return gate.same_path(self.source if source is None else source, self.expected, engine_source=True)

    def test_observed_d_drive_maps_to_same_file(self):
        self.assertTrue(self.evaluate())

    def test_unknown_drive_is_refused(self):
        self.assertFalse(self.evaluate(self.source.replace('/host/d/', '/host/c/')))

    def test_unknown_linux_prefix_is_refused(self):
        self.assertFalse(self.evaluate(self.source.replace('/run/desktop/', '/other/desktop/')))

    def test_engine_host_windows_path_is_refused(self):
        self.assertFalse(self.evaluate(str(self.expected)))

    def test_attested_desktop_postgres_mount_requires_same_file(self):
        container, volume, network = fixture()
        source = gate.ROOT / '.ws01-secrets' / RUN / 'postgres' / 'bootstrap.password'
        container['mounts'][1]['Source'] = str(source)
        with patch.object(gate.Path, 'lstat', return_value=self.clean), \
             patch.object(gate.Path, 'is_file', return_value=True), \
             patch.object(gate.os.path, 'samefile', return_value=True) as samefile:
            with self.assertRaisesRegex(gate.Refused, 'SECRET_MOUNT_MISMATCH'):
                gate.validate(RUN, 'postgres', container, IMAGE, network, volume)
            gate.validate(RUN, 'postgres', container, IMAGE, network, volume, desktop_postgres=True)
            samefile.return_value = False
            with self.assertRaisesRegex(gate.Refused, 'SECRET_MOUNT_MISMATCH'):
                gate.validate(RUN, 'postgres', container, IMAGE, network, volume, desktop_postgres=True)

    def test_parent_traversal_is_refused(self):
        self.assertFalse(self.evaluate(self.source.replace('/redis/', '/redis/../redis/')))

    def test_symlink_is_refused(self):
        self.assertFalse(self.evaluate(entry=SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)))

    def test_windows_reparse_point_is_refused(self):
        self.assertFalse(self.evaluate(entry=SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)))

    def test_missing_file_is_refused(self):
        self.assertFalse(self.evaluate(file_exists=False))

    def test_stat_failure_is_refused(self):
        with patch.object(gate.Path, 'lstat', side_effect=FileNotFoundError):
            self.assertFalse(gate.same_path(self.source, self.expected))

    def test_samefile_mismatch_is_refused(self):
        self.assertFalse(self.evaluate(samefile=False))

    def test_wrong_destination_is_refused(self):
        container, volume, network = fixture('redis')
        container['mounts'] += [{'Type': 'bind', 'Destination': '/run/ws01/redis/users.acl', 'RW': False},
                                {'Type': 'bind', 'Destination': '/unexpected/health.password', 'RW': False}]
        with self.assertRaisesRegex(gate.Refused, 'MOUNT_SET_MISMATCH'):
            gate.validate(RUN, 'redis', container, IMAGE, network, volume)

    def test_writable_secret_mount_is_refused(self):
        container, volume, network = fixture('redis')
        container['mounts'] += [{'Type': 'bind', 'Destination': '/run/ws01/redis/users.acl', 'RW': True},
                                {'Type': 'bind', 'Destination': '/run/ws01/redis/health.password', 'RW': False}]
        with patch.object(gate, 'same_path', return_value=True):
            with self.assertRaisesRegex(gate.Refused, 'SECRET_MOUNT_MISMATCH'):
                gate.validate(RUN, 'redis', container, IMAGE, network, volume)


class NetworkPhaseTests(unittest.TestCase):
    def setUp(self):
        self.container, self.volume, self.network = fixture()
        self.net = RUN + '_test_data'
        self.path_patch = patch.object(gate, 'same_path', return_value=True)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)

    def created(self):
        self.container['state'] = 'created'
        self.container['running'] = False
        self.container['networks'][self.net] = {'NetworkID': '', 'EndpointID': ''}
        self.network['containers'] = {}

    def test_created_pending_is_accepted(self):
        self.created()
        self.assertEqual(gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume),
                         'NETWORK_CONFIGURED_PENDING_START')

    def test_created_missing_networks_is_refused(self):
        self.created(); self.container['networks'] = None
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_ATTACHMENT_MISMATCH'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_created_extra_network_is_refused(self):
        self.created(); self.container['networks']['other'] = {}
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_ATTACHMENT_MISMATCH'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_created_network_mode_mismatch_is_refused(self):
        self.created(); self.container['mode'] = 'host'
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_OR_PRIVILEGE_INVALID'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_network_project_mismatch_is_refused(self):
        self.created(); self.network['project'] = 'omni-commerce-ai'
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_IDENTITY_MISMATCH'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_created_nonempty_members_is_refused(self):
        self.created(); self.network['containers'] = {'other': {}}
        with self.assertRaisesRegex(gate.Refused, 'CREATED_NETWORK_NOT_PENDING'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_created_missing_endpoint_field_is_refused(self):
        self.created(); del self.container['networks'][self.net]['EndpointID']
        with self.assertRaisesRegex(gate.Refused, 'CREATED_NETWORK_NOT_PENDING'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_driver_mismatch_is_refused(self):
        self.created(); self.network['driver'] = 'overlay'
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_IDENTITY_MISMATCH'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_running_is_accepted(self):
        self.assertEqual(gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume), 'NETWORK_CONNECTED')

    def test_running_network_id_mismatch_is_refused(self):
        self.container['networks'][self.net]['NetworkID'] = 'e' * 64
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_ID_MISMATCH'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_running_boolean_missing_or_contradictory_is_refused(self):
        for value in (None, False):
            with self.subTest(value=value):
                self.container['running'] = value
                with self.assertRaisesRegex(gate.Refused, 'CONTAINER_RUNNING_STATE_UNKNOWN'):
                    gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_running_empty_endpoint_is_refused(self):
        self.container['networks'][self.net]['EndpointID'] = ''
        with self.assertRaisesRegex(gate.Refused, 'ENDPOINT_ID_UNKNOWN'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_running_container_absent_from_network_is_refused(self):
        self.network['containers'] = {}
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_CONTAINER_MISSING'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_running_extra_network_is_refused(self):
        self.container['networks']['other'] = {}
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_ATTACHMENT_MISMATCH'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)

    def test_network_endpoint_mismatch_is_refused(self):
        self.network['containers'][self.container['id']]['EndpointID'] = 'e' * 64
        with self.assertRaisesRegex(gate.Refused, 'NETWORK_ENDPOINT_MISMATCH'):
            gate.validate(RUN, 'postgres', self.container, IMAGE, self.network, self.volume)


if __name__ == "__main__":
    unittest.main(verbosity=2)
