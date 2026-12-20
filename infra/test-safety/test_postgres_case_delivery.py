import copy
from ipaddress import IPv4Address
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives import hashes

from postgres_case import Case, Refused
from postgres_case_delivery import BrokerPath, FORWARDER_IMAGE, IDLE_COMMAND, RUNTIME_COMMAND, deliver, target_snapshot
from postgres_case_runtime import decode_packet, verify_database
from secret_broker import certificate, encoded, pem_cert, pem_key


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.case = Case('ws01st' + '1' * 24, 'case-a')
        self.credential = '2' * 32
        self.cid, self.nid, self.image = '3' * 64, '4' * 64, 'sha256:' + '5' * 64
        name = self.case.run + '_test_data'
        self.network = dict(Id=self.nid, Name=name, Internal=True,
                            Labels={'com.docker.compose.project': self.case.run})
        self.target = dict(Id=self.cid, Image=self.image, RestartCount=0, Mounts=[],
                           NetworkSettings={'Networks': {name: {'NetworkID': self.nid, 'EndpointID': '7'}}},
                           State=dict(Running=True, Restarting=False, Paused=False, Pid=61, StartedAt='start'),
                           Config=dict(Labels={'ws01.run': self.case.run, 'ws01.case': self.case.case_id,
                                               'ws01.role': 'postgres-runtime'},
                                       User='65532:65532', Tty=False, OpenStdin=False,
                                       Entrypoint=None, Cmd=IDLE_COMMAND, Env=['LANG=C.UTF-8']),
                           HostConfig=dict(NetworkMode=name, ReadonlyRootfs=True, Privileged=False,
                                           CapDrop=['ALL'], CapAdd=None, SecurityOpt=['no-new-privileges'],
                                           PortBindings={}, Devices=[], PidMode='', IpcMode='private'))
        ca, key = certificate('fixture CA')
        leaf, private = certificate('fixture leaf', issuer=ca, signing_key=key)
        self.fields = dict(run=self.case.run, case_id=self.case.case_id, credential_id=self.credential)
        self.issue = dict(self.fields, status='ACTIVE', generation=1, container_id=self.cid,
                          fingerprint=leaf.fingerprint(hashes.SHA256()).hex(),
                          certificate=pem_cert(leaf), private_key=pem_key(private), trust=pem_cert(ca))
        self.calls, self.execs = [], []
        self.fail_exec = self.fail_revoke = self.drift_at_issue = False

    def provisioner(self, op, body):
        self.calls.append(op)
        if op == 'issue':
            self.assertEqual(body, dict(self.fields, container_id=self.cid))
            if self.drift_at_issue:
                self.target['State']['StartedAt'] = 'changed'
            return self.issue
        self.assertEqual(body, dict(self.fields, fingerprint=self.issue['fingerprint']))
        return dict(self.fields, status='DENIED' if self.fail_revoke else 'ACTIVE')

    def docker(self, args, *, data=None):
        if args[0] == 'exec':
            self.execs.append(args)
            case, packet = decode_packet(data)
            self.assertEqual(case, self.case)
            self.assertTrue(packet['private_key'] == self.issue['private_key'])
            self.assertEqual(packet['container_id'], self.cid)
            self.assertEqual(args, ('exec', '-i', '--user', '65532:65532', self.cid, *RUNTIME_COMMAND))
            return SimpleNamespace(stdout=b'', stderr=b'fixture') if self.fail_exec else SimpleNamespace(
                stdout=b'WS01_RUNTIME_SQL_IDENTITY_OK\n', stderr=b'')
        self.assertIsNone(data)
        if args[0] == 'info':
            return SimpleNamespace(stdout=b'engine')
        data = {'image': {'Id': self.image, 'Config': {'Env': ['LANG=C.UTF-8']}},
                'network': self.network, 'container': self.target}
        return SimpleNamespace(stdout=json.dumps([data[args[0]]]).encode())

    def run_delivery(self):
        return deliver(self.case, self.credential, self.cid, self.image, self.nid, 'engine',
                       self.provisioner, self.docker)

    def test_fixed_target_and_binary_stdin_only(self):
        self.assertEqual(self.run_delivery(), {'generation': 1, 'fingerprint': self.issue['fingerprint']})
        self.assertEqual(self.calls, ['issue', 'revoke_identity'])
        self.assertEqual(len(self.execs), 1)

    def test_drift_before_issuance_denies_without_side_effect(self):
        original = copy.deepcopy(self.target)
        for label, value in [('ws01.case', 'case-b'), ('ws01.run', 'ws01st' + '8' * 24)]:
            self.target = copy.deepcopy(original)
            self.target['Config']['Labels'][label] = value
            with self.assertRaisesRegex(Refused, 'RUNTIME_TARGET_IDENTITY_CHANGED'):
                self.run_delivery()
        self.target = original
        self.target['Config']['Env'] = ['LANG=override']
        with self.assertRaisesRegex(Refused, 'RUNTIME_ENVIRONMENT_INVALID'):
            self.run_delivery()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.execs, [])

    def test_restart_between_issue_and_exec_revokes_without_delivery(self):
        self.drift_at_issue = True
        with self.assertRaisesRegex(Refused, 'RUNTIME_TARGET_IDENTITY_CHANGED'):
            self.run_delivery()
        self.assertEqual(self.calls, ['issue', 'revoke_identity'])
        self.assertEqual(self.execs, [])

    def test_exec_failure_revokes_and_reports_unknown_revocation(self):
        self.fail_exec = self.fail_revoke = True
        with self.assertRaisesRegex(Refused, 'RUNTIME_REVOCATION_UNKNOWN'):
            self.run_delivery()
        self.assertEqual(self.calls, ['issue', 'revoke_identity'])


    def test_only_registered_runtime_and_forwarder_can_share_the_path(self):
        path = BrokerPath('a' * 64, 'b' * 64, 'c' * 64,
                          IPv4Address('10.231.39.2'), IPv4Address('192.168.65.254'))
        name = self.case.run + '_broker_' + self.case.case_id
        tags = {'ws01.run': self.case.run, 'ws01.case': self.case.case_id}
        self.target['NetworkSettings']['Networks'][name] = dict(NetworkID=path.network_id, EndpointID='8')
        private = dict(Id=path.network_id, Name=name, Driver='bridge', Internal=True, Labels=tags,
                       Containers={self.cid: {}, path.relay_id: {}})
        uplink = dict(Id=path.uplink_id, Name='uplink', Driver='bridge', Internal=False, Labels=tags,
                      Containers={path.relay_id: {}})
        relay = copy.deepcopy(self.target)
        relay['Id'], relay['Image'] = path.relay_id, FORWARDER_IMAGE
        source = Path(__file__).with_name('postgres_broker_forward.py').read_text(encoding='utf-8')
        relay['Config']['Cmd'] = ['python', '-I', '-B', '-c',
                                 'import sys;sys.argv=["forward","10.231.39.2","192.168.65.254"];exec('
                                 + repr(source) + ')']
        relay['Config']['Labels']['ws01.role'] = 'broker-forwarder'
        relay['HostConfig']['NetworkMode'] = path.network_id
        relay['NetworkSettings']['Networks'] = {
            name: dict(NetworkID=path.network_id, IPAddress='10.231.39.2', Aliases=['host.docker.internal']),
            'uplink': dict(NetworkID=path.uplink_id),
        }
        items = {path.network_id: private, path.uplink_id: uplink, path.relay_id: relay,
                 FORWARDER_IMAGE: {'Id': FORWARDER_IMAGE, 'Config': {'Env': ['LANG=C.UTF-8']}}}

        def inspect(args):
            return SimpleNamespace(stdout=json.dumps([items[args[-1]]]).encode())

        self.assertEqual(path.check(inspect, self.case, self.cid, self.nid)[0], name)
        target_snapshot(self.target, self.case, self.cid, self.image, self.nid, (name, path.network_id))
        private['Containers']['unexpected'] = {}
        with self.assertRaisesRegex(Refused, 'RUNTIME_BROKER_PATH_MISMATCH'):
            path.check(inspect, self.case, self.cid, self.nid)
        self.target['NetworkSettings']['Networks']['uplink'] = dict(NetworkID=path.uplink_id, EndpointID='9')
        with self.assertRaisesRegex(Refused, 'RUNTIME_NETWORK_MISMATCH'):
            target_snapshot(self.target, self.case, self.cid, self.image, self.nid, (name, path.network_id))


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_connection_for_bad_packet_or_broker_identity(self):
        packet = encoded(dict(run='ws01st' + '1' * 24, case_id='case-a', credential_id='1' * 32,
                              container_id='3' * 64, certificate='placeholder', private_key='fixture',
                              trust='placeholder')) + b'\n'
        with patch('postgres_case_runtime.asyncpg.connect', new_callable=AsyncMock) as connect:
            with self.assertRaisesRegex(Refused, 'RUNTIME_PACKET_INVALID'):
                await verify_database(packet + b'\n')
            with patch('postgres_case_runtime.RuntimeTransport'), patch(
                'postgres_case_runtime.RuntimeCredentials.password', new_callable=AsyncMock,
                side_effect=Refused('CASE_BROKER_BINDING_MISMATCH'),
            ):
                with self.assertRaisesRegex(Refused, 'CASE_BROKER_BINDING_MISMATCH'):
                    await verify_database(packet)
            connect.assert_not_called()
