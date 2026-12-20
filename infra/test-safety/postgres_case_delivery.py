"""Deliver a single short-lived Runtime identity to an attested Docker process."""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from ipaddress import IPv4Address
import json
from pathlib import Path
import subprocess
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes

from postgres_case import Case, Refused, require
from postgres_case_credentials import IDENTIFIER
from postgres_case_runtime import MATERIAL, decode_packet
from secret_broker import HEX, encoded


RUNTIME_COMMAND = ('python', '-I', '-B', '-c',
                   'import sys;sys.path.insert(0,"/opt/ws01");'
                   'from postgres_case_runtime import main;raise SystemExit(main())')
IDLE_COMMAND = ['python', '-I', '-B', '-c', 'import time; time.sleep(3600)']
USER = '65532:65532'
ACCEPTANCE_RUN = 'ws01st7b2cfa0d90f8480ba130f717'
BROKER_SID = 'S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336'
FORWARDER_IMAGE = 'sha256:233de06753d30d120b1a3ce359d8d3be8bda78524cd8f520c99883bfe33964cf'


@dataclass(frozen=True)
class BrokerPath:
    network_id: str
    uplink_id: str
    relay_id: str
    listen_ip: IPv4Address
    host_ip: IPv4Address

    def check(self, docker, case, runtime_id, database_network):
        name = case.run + '_broker_' + case.case_id
        require(all(HEX.fullmatch(i) for i in (self.network_id, self.uplink_id, self.relay_id))
                and len({self.network_id, self.uplink_id, database_network}) == 3
                and self.relay_id != runtime_id, 'RUNTIME_BROKER_PATH_INVALID')
        private, = json.loads(docker(('network', 'inspect', self.network_id)).stdout)
        uplink, = json.loads(docker(('network', 'inspect', self.uplink_id)).stdout)
        labels = {'ws01.run': case.run, 'ws01.case': case.case_id}
        require(private['Id'] == self.network_id and private['Name'] == name and private['Internal'] is True
                and set(private['Containers']) == {runtime_id, self.relay_id}
                and uplink['Id'] == self.uplink_id and uplink['Internal'] is False
                and set(uplink['Containers']) == {self.relay_id}
                and all(net['Driver'] == 'bridge' and all(net['Labels'].get(k) == v for k, v in labels.items())
                        for net in (private, uplink)), 'RUNTIME_BROKER_PATH_MISMATCH')
        relay, = json.loads(docker(('container', 'inspect', self.relay_id)).stdout)
        config, host, state = relay['Config'], relay['HostConfig'], relay['State']
        attachments = relay['NetworkSettings']['Networks']
        source = Path(__file__).with_name('postgres_broker_forward.py').read_text(encoding='utf-8')
        command = ('import sys;sys.argv=["forward","' + str(self.listen_ip) + '","' + str(self.host_ip)
                   + '"];exec(' + repr(source) + ')')
        require(relay['Id'] == self.relay_id and relay['Image'] == FORWARDER_IMAGE
                and all(config['Labels'].get(k) == v for k, v in labels.items())
                and config['Labels'].get('ws01.role') == 'broker-forwarder'
                and not config['Entrypoint'] and config['Cmd'] == ['python', '-I', '-B', '-c', command]
                and config['User'] == USER and not config['Tty'] and not config['OpenStdin']
                and host['NetworkMode'] == self.network_id and host['ReadonlyRootfs'] is True
                and host['Privileged'] is False and not host['PortBindings'] and not host['CapAdd']
                and not host.get('Devices') and not host.get('PidMode') and host.get('IpcMode') != 'host'
                and set(host['CapDrop'] or ()) == {'ALL'} and not relay['Mounts']
                and set(host['SecurityOpt'] or ()) in ({'no-new-privileges'}, {'no-new-privileges:true'})
                and {net['NetworkID'] for net in attachments.values()} == {self.network_id, self.uplink_id}
                and attachments[name]['IPAddress'] == str(self.listen_ip)
                and 'host.docker.internal' in attachments[name]['Aliases']
                and state['Running'] is True and not state['Restarting'] and not state['Paused']
                and state['Pid'] > 0 and state['StartedAt'], 'RUNTIME_BROKER_FORWARDER_MISMATCH')
        defaults, = json.loads(docker(('image', 'inspect', FORWARDER_IMAGE)).stdout)
        require(defaults['Id'] == FORWARDER_IMAGE and config['Env'] == defaults['Config']['Env'],
                'RUNTIME_BROKER_FORWARDER_MISMATCH')
        return name, (state['Pid'], state['StartedAt'], relay['RestartCount'])

    def probe(self, docker, runtime_id):
        # A Runtime TCP connect alone proves only the local forwarder listener.
        runtime = ('import socket; from pathlib import Path; '
                   'assert not any(x.split()[1]=="00000000" for x in '
                   'Path("/proc/net/route").read_text().splitlines()[1:]); '
                   f'assert socket.gethostbyname("host.docker.internal")=="{self.listen_ip}"; '
                   'socket.create_connection(("host.docker.internal",54947),2).close()')
        upstream = ('import socket; '
                    f'socket.create_connection(("{self.host_ip}",54947),2).close()')
        for container, command in ((runtime_id, runtime), (self.relay_id, upstream)):
            result = docker(('exec', '--user', USER, container, 'python', '-I', '-B', '-c', command))
            require(not result.stdout and not result.stderr, 'RUNTIME_BROKER_PROBE_FAILED')


def target_snapshot(raw, case, container, image, network, broker_network=None):
    config, host, state = raw['Config'], raw['HostConfig'], raw['State']
    networks = raw['NetworkSettings']['Networks']
    labels = config['Labels']
    name = case.run + '_test_data'
    require(raw['Id'] == container and raw['Image'] == image
            and labels.get('ws01.run') == case.run and labels.get('ws01.case') == case.case_id
            and labels.get('ws01.role') == 'postgres-runtime', 'RUNTIME_TARGET_IDENTITY_CHANGED')
    expected = {name: network}
    if broker_network:
        expected[broker_network[0]] = broker_network[1]
    require(host['NetworkMode'] == name and set(networks) == set(expected)
            and all(networks[key]['NetworkID'] == value and networks[key]['EndpointID']
                    for key, value in expected.items())
            and networks[name]['NetworkID'] == network and networks[name]['EndpointID'],
            'RUNTIME_NETWORK_MISMATCH')
    require(config['User'] == USER and config['Tty'] is False and config['OpenStdin'] is False
            and not config['Entrypoint'] and config['Cmd'] == IDLE_COMMAND
            and host['ReadonlyRootfs'] is True and host['Privileged'] is False
            and set(host['CapDrop'] or ()) == {'ALL'} and not host['CapAdd']
            and set(host['SecurityOpt'] or ()) in ({'no-new-privileges'}, {'no-new-privileges:true'})
            and not host['PortBindings'] and not host['Devices'] and not raw['Mounts']
            and not host.get('ExtraHosts') and not host.get('Dns')
            and not host['PidMode'] and host['IpcMode'] != 'host',
            'RUNTIME_SECURITY_CONFIG_MISMATCH')
    require(state['Running'] is True and not state['Restarting'] and not state['Paused']
            and state['Pid'] > 0 and state['StartedAt'], 'RUNTIME_TARGET_UNAVAILABLE')
    require(all(item.split('=', 1)[0] in {
        'PATH', 'LANG', 'PYTHON_VERSION', 'PYTHON_SHA256', 'PYTHON_PIP_VERSION',
        'PYTHON_GET_PIP_URL', 'PYTHON_GET_PIP_SHA256', 'GPG_KEY'
    } for item in config['Env'] or ()), 'RUNTIME_ENVIRONMENT_INVALID')
    return state['Pid'], state['StartedAt'], raw['RestartCount'], tuple(
        networks[key]['EndpointID'] for key in sorted(expected))


def deliver(case, credential_id, container, image, network, engine, provisioner, docker, broker_path=None):
    """Use a trusted provisioner and a Docker runner pinned to the approved context."""
    require(IDENTIFIER.fullmatch(credential_id) and HEX.fullmatch(container) and HEX.fullmatch(network)
            and image.startswith('sha256:') and HEX.fullmatch(image[7:]) and engine,
            'RUNTIME_BINDING_INVALID')
    fields = dict(run=case.run, case_id=case.case_id, credential_id=credential_id)

    def observe():
        require(docker(('info', '--format', '{{.ID}}')).stdout.decode().strip() == engine,
                'DOCKER_IDENTITY_CHANGED')
        net, = json.loads(docker(('network', 'inspect', network)).stdout)
        require(net['Id'] == network and net['Name'] == case.run + '_test_data' and net['Internal'] is True
                and net['Labels'].get('com.docker.compose.project') == case.run, 'RUNTIME_NETWORK_MISMATCH')
        target, = json.loads(docker(('container', 'inspect', container)).stdout)
        defaults, = json.loads(docker(('image', 'inspect', image)).stdout)
        require(defaults['Id'] == image and target['Config']['Env'] == defaults['Config']['Env'],
                'RUNTIME_ENVIRONMENT_INVALID')
        if broker_path:
            name, relay = broker_path.check(docker, case, container, network)
            return target_snapshot(target, case, container, image, network, (name, broker_path.network_id)), relay
        return target_snapshot(target, case, container, image, network)

    fingerprint = None
    issuance_attempted = False
    revocation_attempted = False

    def revoke():
        reply = provisioner('revoke_identity', dict(fields, fingerprint=fingerprint))
        require(reply.get('status') == 'ACTIVE'
                and all(reply.get(k) == v for k, v in fields.items()), 'RUNTIME_REVOCATION_UNKNOWN')

    try:
        initial = observe()
        if broker_path:
            broker_path.probe(docker, container)
            require(observe() == initial, 'RUNTIME_TARGET_IDENTITY_CHANGED')
        issuance_attempted = True
        issued = provisioner('issue', dict(fields, container_id=container))
        # Capture the exact revocation handle even when the rest of the reply is invalid.
        candidate = issued.get('fingerprint')
        if isinstance(candidate, str) and HEX.fullmatch(candidate):
            fingerprint = candidate
        require(fingerprint and all(issued.get(field) == value for field, value in fields.items())
                and issued.get('container_id') == container and issued.get('status') == 'ACTIVE'
                and type(issued.get('generation')) is int and issued['generation'] > 0,
                'RUNTIME_CERTIFICATE_BINDING_MISMATCH')
        cert = x509.load_pem_x509_certificate(issued['certificate'].encode())
        require(cert.fingerprint(hashes.SHA256()).hex() == fingerprint, 'RUNTIME_CERTIFICATE_BINDING_MISMATCH')
        packet = encoded(dict(fields, container_id=container, **{key: issued[key] for key in MATERIAL})) + b'\n'
        decode_packet(packet)
        require(observe() == initial, 'RUNTIME_TARGET_IDENTITY_CHANGED')
        result = docker(('exec', '-i', '--user', USER, container, *RUNTIME_COMMAND), data=packet)
        require(result.stdout.strip() == b'WS01_RUNTIME_SQL_IDENTITY_OK' and not result.stderr,
                'RUNTIME_PROCESS_REFUSED')
        require(observe() == initial, 'RUNTIME_TARGET_IDENTITY_CHANGED')
        revocation_attempted = True
        revoke()
        return {'fingerprint': fingerprint, 'generation': issued['generation']}
    except (Exception, KeyboardInterrupt) as exc:
        code = str(exc) if isinstance(exc, Refused) else 'RUNTIME_DELIVERY_FAILED'
        if revocation_attempted:
            raise Refused('RUNTIME_REVOCATION_UNKNOWN') from None
        if fingerprint:
            try:
                revoke()
            except Exception:
                raise Refused('RUNTIME_REVOCATION_UNKNOWN') from None
        elif issuance_attempted:
            raise Refused('RUNTIME_ISSUANCE_UNKNOWN') from None
        raise Refused(code) from None


def docker_command(executable, env, args, *, data=None):
    """Binary stdin is used only by the fixed Runtime exec command."""
    try:
        result = subprocess.run([executable, '--context', 'desktop-linux', *args], input=data, env=env,
                                capture_output=True, timeout=25, check=False)
    except (OSError, subprocess.SubprocessError):
        raise Refused('RUNTIME_DOCKER_COMMAND_FAILED') from None
    require(result.returncode == 0, 'RUNTIME_DOCKER_COMMAND_FAILED')
    return result


def coordinated_delivery(store, case, credential, container, prepare, send):
    """Fence Host work while the Broker owns its own per-request Run lock."""
    from postgres_local_lock import run_lock
    from postgres_recovery_records import Journal

    with run_lock(store, case.run):
        prepared = prepare()
        reservation = Journal(store, case.run).begin_handoff(case.case_id, credential, container)
    # The reservation excludes recovery and Case operations without making
    # the Host a lock owner while it waits for either Broker transport.
    result = send(prepared)
    with run_lock(store, case.run):
        Journal(store, case.run).finish_handoff(reservation)
    # send() only returns after positively confirmed Runtime revocation.
    # Ambiguous failures retain the reservation for review.
    return result


def main():
    # Windows is the only approved Provisioner host.
    from functools import partial

    import lifecycle
    import run_inputs
    from postgres_recovery import require_ready
    from postgres_coordination import required
    from secret_broker_windows import PIPE, PipeTransport

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('case-a', 'case-b'), required=True)
    parser.add_argument('--credential-id', required=True)
    parser.add_argument('--container-id', required=True)
    parser.add_argument('--runtime-image-id', required=True)
    parser.add_argument('--broker-path', nargs=5, required=True,
                        metavar=('PRIVATE_NET_ID', 'UPLINK_ID', 'FORWARDER_ID', 'LISTEN_IP', 'HOST_IP'))
    parser.add_argument('--authorize-delivery', action='store_true')
    args = parser.parse_args()
    if not args.authorize_delivery:
        parser.error('explicit delivery authorization is required')
    case = Case(ACCEPTANCE_RUN, args.case)
    store = lifecycle.ManifestStore()
    try:
        n, u, relay, listen, host = args.broker_path
        broker_path = BrokerPath(n, u, relay, IPv4Address(listen), IPv4Address(host))
        with ExitStack() as root:
            lifecycle.pin_state_root(root, store)
            if required(case.run):
                with ExitStack() as guards:
                    def prepare():
                        path = store.path(case.run)
                        guards.enter_context(run_inputs.guard(path.absolute()))
                        manifest = store.read(case.run)
                        lifecycle.require_manifest(manifest, case.run, 'desktop-linux', 'RUN_READY')
                        require(manifest['version'] == 3 and manifest['service'] == 'postgres',
                                'RUNTIME_MANIFEST_INVALID')
                        backend = lifecycle.Docker('desktop-linux', 'postgres', case.run)
                        lifecycle.bind_inputs(guards, store, manifest, backend)
                        require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
                        actual = backend.snapshot()
                        lifecycle.require_same_resources(manifest['resources'], actual)
                        lifecycle.verify_runtime(manifest, backend, actual)
                        require(actual['state'] == 'running' and
                                backend.secret_identities() == manifest['secret_identities'],
                                'RUNTIME_POSTGRES_NOT_ATTESTED')
                        require_ready(store, case.run, backend=backend, container=actual['container_id'],
                                      manifest_sha256=lifecycle.digest(path))
                        return backend, actual, manifest

                    def send(prepared):
                        backend, actual, manifest = prepared
                        docker = partial(docker_command, backend.command('info')[0], backend.env)
                        provisioner = PipeTransport(PIPE, BROKER_SID)
                        return deliver(case, args.credential_id, args.container_id, args.runtime_image_id,
                                       actual['network_id'], manifest['identity']['engine'],
                                       provisioner.exchange, docker, broker_path)

                    result = coordinated_delivery(store, case, args.credential_id, args.container_id, prepare, send)
                print(json.dumps(result, sort_keys=True))
                return 0
            lock = store.claim(case.run)
            retain_lock = False
            try:
                with ExitStack() as guards:
                    guards.enter_context(run_inputs.guard(lock.absolute()))
                    guards.enter_context(run_inputs.guard(store.path(case.run).absolute()))
                    manifest = store.read(case.run)
                    lifecycle.require_manifest(manifest, case.run, 'desktop-linux', 'RUN_READY')
                    require(manifest['version'] == 3 and manifest['service'] == 'postgres', 'RUNTIME_MANIFEST_INVALID')
                    backend = lifecycle.Docker('desktop-linux', 'postgres', case.run)
                    lifecycle.bind_inputs(guards, store, manifest, backend)
                    require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
                    actual = backend.snapshot()
                    lifecycle.require_same_resources(manifest['resources'], actual)
                    lifecycle.verify_runtime(manifest, backend, actual)
                    require(actual['state'] == 'running', 'RUNTIME_POSTGRES_NOT_RUNNING')
                    docker = partial(docker_command, backend.command('info')[0], backend.env)
                    provisioner = PipeTransport(PIPE, BROKER_SID)
                    result = deliver(case, args.credential_id, args.container_id, args.runtime_image_id,
                                     actual['network_id'], manifest['identity']['engine'],
                                     provisioner.exchange, docker, broker_path)
            except Refused as exc:
                retain_lock = str(exc) in ('RUNTIME_ISSUANCE_UNKNOWN', 'RUNTIME_REVOCATION_UNKNOWN')
                raise
            finally:
                if not retain_lock:
                    lifecycle.release_run_lock(lock)
    except Refused as err:
        print(str(err), file=sys.stderr)
        return 1
    except Exception:
        print('RUNTIME_PREFLIGHT_FAILED', file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
