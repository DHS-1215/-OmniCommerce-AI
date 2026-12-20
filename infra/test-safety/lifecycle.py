"""Single-service Compose lifecycle. Never invoke without separate run approval.

The entry point accepts no Compose path or arbitrary Docker arguments. Docker
mutations only occur in create_only() and start_run(); tests use a simulator.
"""
from contextlib import ExitStack
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

import gate
import run_inputs

ROOT = gate.ROOT
MANIFEST_DIR = Path(r'C:\Users\2534\AppData\Local\OmniCommerceAI\WS01\.ws01-runs')
# Recorded from the approved NTFS provisioning, deliberately independent of
# environment variables and of the old repository-relative state directory.
MANIFEST_DIR_ID = (341642491, 41376821577565590)
COMPOSE = ROOT / 'docker-compose.test.yml'
ENV_FILE = ROOT / 'docker-compose.test.env.example'
HEX64 = re.compile(r'[0-9a-f]{64}\Z')


class DockerFailure(gate.Refused):
    """Keep command failure metadata without persisting potentially secret stderr."""
    def __init__(self, operation, reason, returncode=None, stderr=''):
        super().__init__('DOCKER_COMMAND_FAILED')
        self.details = {'operation': operation, 'reason': reason}
        if returncode is not None:
            self.details['returncode'] = returncode
        if stderr:
            data = stderr.encode('utf-8', errors='replace')
            self.details.update({'stderr_bytes': len(data), 'stderr_sha256': hashlib.sha256(data).hexdigest()})


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized_mounts(mounts):
    """Keep every reported field and duplicate while ignoring list order."""
    allowed = {'Type', 'Name', 'Source', 'Destination', 'Driver', 'Mode', 'RW', 'Propagation'}
    required = {'Type', 'Source', 'Destination', 'Mode', 'RW', 'Propagation'}
    gate.require(isinstance(mounts, list), 'RESOURCE_IDENTITY_CHANGED')
    result = []
    for mount in mounts:
        gate.require(isinstance(mount, dict) and required <= mount.keys() and
                     mount.keys() <= allowed, 'RESOURCE_IDENTITY_CHANGED')
        gate.require(mount['Type'] in ('bind', 'volume') and type(mount['RW']) is bool and
                     all(isinstance(mount[k], str) for k in ('Source', 'Destination', 'Mode', 'Propagation')) and
                     bool(mount['Source']) and bool(mount['Destination']), 'RESOURCE_IDENTITY_CHANGED')
        for key in ('Name', 'Driver'):
            gate.require(key not in mount or isinstance(mount[key], str), 'RESOURCE_IDENTITY_CHANGED')
        if mount['Type'] == 'volume':
            gate.require(bool(mount.get('Name')) and bool(mount.get('Driver')), 'RESOURCE_IDENTITY_CHANGED')
        result.append(json.dumps(mount, sort_keys=True, separators=(',', ':'), ensure_ascii=True))
    return sorted(result)


def require_same_resources(expected, actual):
    for key in ('container_id', 'image_id', 'network_id', 'volume', 'mounts', 'networks'):
        gate.require(key in expected and key in actual, 'RESOURCE_IDENTITY_CHANGED')
        if key == 'mounts':
            gate.require(normalized_mounts(expected[key]) == normalized_mounts(actual[key]), 'RESOURCE_IDENTITY_CHANGED')
        else:
            gate.require(expected[key] == actual[key], 'RESOURCE_IDENTITY_CHANGED')


def redis_verification_client_args(context, run, identity, redis_command):
    """Build, but never execute, an isolated Redis verification client."""
    gate.require(isinstance(context, str) and bool(re.fullmatch(r'[A-Za-z0-9_.-]+', context)), 'CONTEXT_INVALID')
    gate.require(isinstance(run, str) and bool(gate.RUN.fullmatch(run)), 'RUN_ID_INVALID')
    profiles = {'health': ('health.password', 'ws01-health'),
                'runtime': ('runtime.password', 'ws01-runtime'),
                'no_password': (None, 'ws01-health'),
                'wrong_password': (None, 'ws01-health'),
                'unknown_user': ('health.password', 'ws01-unknown')}
    gate.require(isinstance(identity, str) and identity in profiles, 'VERIFIER_IDENTITY_INVALID')
    gate.require(isinstance(redis_command, list) and bool(redis_command) and
                 all(isinstance(arg, str) and '\0' not in arg for arg in redis_command) and
                 redis_command[0] in ('PING', 'GET', 'SET', 'CONFIG', 'ACL', 'PUBLISH', 'EVAL'),
                 'VERIFIER_COMMAND_INVALID')
    filename, username = profiles[identity]
    args = ['docker', '--context', context, 'run', '--rm', '--pull=never',
            '--network', run + '_test_data', '--read-only', '--cap-drop', 'ALL',
            '--security-opt', 'no-new-privileges', '--label', 'ws01.verification=' + run,
            '--mount', 'type=tmpfs,destination=/data,tmpfs-size=1048576']
    if filename:
        source = ROOT / '.ws01-secrets' / run / 'redis' / filename
        gate.require(',' not in str(source), 'VERIFIER_PATH_INVALID')
        args += ['--mount', 'type=bind,source=' + str(source) + ',target=/run/ws01/credential,readonly']
        auth = 'export REDISCLI_AUTH="$(cat /run/ws01/credential)"; '
    elif identity == 'wrong_password':
        auth = 'export REDISCLI_AUTH="$(cat /proc/sys/kernel/random/uuid)"; '
    else:
        auth = 'unset REDISCLI_AUTH; '
    script = auth + 'user="$1"; shift; exec redis-cli --raw -h redis --user "$user" "$@"'
    return args + ['--entrypoint', 'sh', 'redis:7-alpine', '-c', script, 'ws01-client', username] + redis_command


def redis_verification_client_query_args(context, run):
    """Query only this run's verifier containers; never issue a cleanup."""
    gate.require(isinstance(context, str) and bool(re.fullmatch(r'[A-Za-z0-9_.-]+', context)), 'CONTEXT_INVALID')
    gate.require(isinstance(run, str) and bool(gate.RUN.fullmatch(run)), 'RUN_ID_INVALID')
    return ['docker', '--context', context, 'ps', '-a', '-q', '--filter', 'label=ws01.verification=' + run]


class ManifestStore:
    def __init__(self, root=None):
        self.root = MANIFEST_DIR if root is None else Path(root)
        self.fixed_root = root is None

    def path(self, run):
        gate.require(bool(gate.RUN.fullmatch(run)), 'RUN_ID_INVALID')
        return self.root / (run + '.json')

    def write(self, data, new=False):
        path = self.path(data['run'])
        run_inputs.state_acl(self.root, path if path.exists() else None, create=new)
        lock = self.root / (data['run'] + '.lock')
        if lock.exists():
            run_inputs.state_acl(self.root, lock)
        gate.require(not self.root.is_symlink(), 'MANIFEST_DIRECTORY_INVALID')
        gate.require(not path.is_symlink(), 'MANIFEST_PATH_INVALID')
        if new:
            gate.require(not path.exists(), 'MANIFEST_EXISTS')
        temp = self.root / ('.' + data['run'] + '.' + secrets.token_hex(12) + '.tmp')
        try:
            with temp.open('x', encoding='utf-8', newline='\n') as stream:
                json.dump(data, stream, sort_keys=True, separators=(',', ':'))
                stream.flush()
                os.fsync(stream.fileno())
            run_inputs.state_acl(self.root, temp)
            if new:
                # An exclusive claim prevents a second prepare for the same run.
                with path.open('x', encoding='utf-8'):
                    pass
            os.replace(temp, path)
            run_inputs.state_acl(self.root, path)
        finally:
            if temp.exists():
                temp.unlink()

    def read(self, run):
        path = self.path(run)
        run_inputs.state_acl(self.root, path)
        gate.require(path.is_file() and not path.is_symlink(), 'MANIFEST_UNKNOWN')
        try:
            obj = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise gate.Refused('MANIFEST_INVALID') from exc
        gate.require(isinstance(obj, dict) and obj.get('run') == run and obj.get('project') == run, 'MANIFEST_IDENTITY_INVALID')
        return obj

    def claim(self, run):
        run_inputs.state_acl(self.root)
        lock = self.root / (run + '.lock')
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            run_inputs.state_acl(self.root, lock)
        except FileExistsError as exc:
            raise gate.Refused('RUN_LOCKED_OR_INTERRUPTED') from exc
        return lock


class Docker:
    def __init__(self, context, service, run):
        gate.require(bool(context) and bool(re.fullmatch(r'[A-Za-z0-9_.-]+', context)), 'CONTEXT_INVALID')
        self.context, self.service, self.run = context, service, run
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('COMPOSE_', 'WS01_', 'DOCKER_HOST', 'DOCKER_CONTEXT'))}
        self.env.update({'COMPOSE_DISABLE_ENV_FILE': '1', 'WS01_TEST_RUN_ID': run, 'WS01_OPENSEARCH_RUN_ID': 'ws01os000000000000'})
        defaults = ('WS01_TEST_POSTGRES_USER', 'WS01_TEST_POSTGRES_PASSWORD', 'WS01_TEST_QDRANT_API_KEY', 'WS01_TEST_MINIO_ROOT_USER', 'WS01_TEST_MINIO_ROOT_PASSWORD')
        self.env.update({k: 'not-used-for-selected-service' for k in defaults})

    def credentials(self):
        if self.service == 'minio' and getattr(self, 'inputs', None) is not None:
            gate.require(getattr(self, 'minio_bootstrap_bound', False), 'MINIO_BOOTSTRAP_UNBOUND')
            return
        if self.service == 'qdrant' and getattr(self, 'inputs', None) is not None:
            gate.require(getattr(self, 'qdrant_key_bound', False), 'QDRANT_BOOTSTRAP_UNBOUND')
            return
        if self.service == 'opensearch':
            gate.require(hasattr(self, 'opensearch_files'), 'OPENSEARCH_BOOTSTRAP_UNBOUND')
            return
        required = {'postgres': (),
                    'qdrant': ('WS01_TEST_QDRANT_API_KEY',),
                    'minio': ('WS01_TEST_MINIO_ROOT_USER', 'WS01_TEST_MINIO_ROOT_PASSWORD'),
                    'redis': ()}[self.service]
        for key in required:
            value = os.environ.get(key)
            gate.require(bool(value) and value != 'not-used-for-selected-service', 'TEST_CREDENTIAL_MISSING')
            self.env[key] = value

    def command(self, *args, pinned=True):
        exe = 'docker'
        if getattr(self, 'inputs', None) is not None or getattr(self, 'pinned_executable', False):
            exe = str(Path(self.env['PROGRAMFILES']) / 'Docker/Docker/resources/bin/docker.exe')
            gate.require(Path(exe).is_absolute(), 'DOCKER_PATH_INVALID')
        return [exe] + (['--context', self.context] if pinned else []) + list(args)

    def call(self, *args, pinned=True):
        return self.submit(self.command(*args, pinned=pinned), args[0], lambda: None)

    def process_env(self):
        # Docker Desktop's Windows CLI otherwise sizes its Go worker pool to the
        # host CPU count. Keep the OpenSearch test subprocesses bounded too.
        return dict(self.env, GOMAXPROCS='2') if self.service == 'opensearch' else self.env

    def submit(self, command, operation, mark):
        sensitive = gate.RUNTIME_FORMAT in command or gate.IMAGE_FORMAT in command
        decoding = {'encoding': 'utf-8'} if sensitive else {}
        try:
            mark()
            result = subprocess.run(command, cwd=ROOT, env=self.process_env(), capture_output=True,
                                    text=True, timeout=60, check=False, **decoding)
        except (OSError, subprocess.SubprocessError) as exc:
            raise DockerFailure(operation, type(exc).__name__) from exc
        if result.returncode != 0:
            raise DockerFailure(operation, 'NONZERO_EXIT', result.returncode, '' if sensitive else result.stderr or '')
        return result.stdout.strip()

    def identity(self):
        current = self.call('context', 'show', pinned=False)
        gate.require(current == self.context, 'CONTEXT_MISMATCH')
        engine = self.call('info', '--format', '{{.ID}}')
        gate.require(bool(engine) and len(engine) < 256, 'ENGINE_ID_UNKNOWN')
        endpoint = self.call('context', 'inspect', '--format', '{{.Endpoints.docker.Host}}', self.context, pinned=False)
        gate.require(bool(endpoint), 'CONTEXT_ENDPOINT_UNKNOWN')
        return {'context': current, 'engine': engine, 'endpoint_sha256': hashlib.sha256(endpoint.encode()).hexdigest()}

    def fresh(self):
        run = self.run
        for kind, args in [('containers', ('ps', '-aq')), ('networks', ('network', 'ls', '-q')), ('volumes', ('volume', 'ls', '-q'))]:
            gate.require(not self.call(*args, '--filter', f'label=com.docker.compose.project={run}'), 'PROJECT_RESOURCE_EXISTS')
        containers = self.call('ps', '-a', '--format', '{{.Names}}').splitlines()
        networks = self.call('network', 'ls', '--format', '{{.Name}}').splitlines()
        volumes = self.call('volume', 'ls', '--format', '{{.Name}}').splitlines()
        gate.require(not any(x.startswith(run + '-') or x.startswith(run + '_') for x in containers), 'CONTAINER_NAME_EXISTS')
        gate.require(run + '_test_data' not in networks, 'NETWORK_NAME_EXISTS')
        gate.require(not any(run + '_' + x[1] in volumes for x in gate.SERVICES.values()), 'VOLUME_NAME_EXISTS')

    def compose_args(self):
        if getattr(self, 'inputs', None) is not None:
            self.verify_inputs()
            return self.inputs.args()
        return ('compose', '--env-file', str(ENV_FILE), '-f', str(COMPOSE), '-p', self.run)

    def config(self, *, raw=False):
        try:
            extra = ('--no-interpolate',) if raw else ()
            return json.loads(self.call(*self.compose_args(), 'config', *extra, '--format', 'json'))
        except (ValueError, TypeError) as exc:
            raise gate.Refused('COMPOSE_CONFIG_INVALID') from exc

    def image_id(self):
        value = self.call('image', 'inspect', '--format', '{{.Id}}', gate.SERVICES[self.service][0])
        gate.require(bool(re.fullmatch(r'sha256:[0-9a-f]{64}', value)), 'IMAGE_ID_UNKNOWN')
        return value

    def secret_identities(self):
        names = {'postgres': ('bootstrap.password',), 'redis': ('users.acl', 'health.password'),
                 'qdrant': (), 'minio': (), 'opensearch': ()}[self.service]
        result = {}
        if self.service == 'opensearch':
            return {key: {'device': value[0], 'inode': value[1]}
                    for key, value in self.opensearch_files.items()}
        for name in names:
            path = ROOT / '.ws01-secrets' / self.run / self.service / name
            gate.require(gate.same_path(str(path), path), 'SECRET_FILE_IDENTITY_UNKNOWN')
            info = path.stat()
            gate.require(isinstance(info.st_dev, int) and isinstance(info.st_ino, int) and info.st_ino != 0,
                         'SECRET_FILE_IDENTITY_UNKNOWN')
            result[name] = {'device': info.st_dev, 'inode': info.st_ino}
        return result

    def mutation(self, container_id=None):
        # Build and validate before writing intent. The callback runs at dispatch.
        if container_id is None:
            args = self.create_args()
        else:
            gate.require(bool(HEX64.fullmatch(container_id)), 'CONTAINER_ID_INVALID')
            if getattr(self, 'inputs', None) is not None:
                self.verify_inputs()
            args = ('start', container_id)
        command = self.command(*args)
        def dispatch(mark):
            if getattr(self, 'inputs', None) is not None:
                self.verify_inputs()
            return self.submit(command, args[0], mark)
        return dispatch

    def create_args(self):
        # compose create has no --no-deps; validate_config refuses depends_on.
        return (*self.compose_args(), 'create', '--no-build', '--pull', 'never', self.service)

    def create(self):
        self.call(*self.create_args())

    def start(self, container_id):
        gate.require(bool(HEX64.fullmatch(container_id)), 'CONTAINER_ID_INVALID')
        if getattr(self, 'inputs', None) is not None:
            self.verify_inputs()
        self.call('start', container_id)

    def stop(self, container_id):
        gate.require(bool(HEX64.fullmatch(container_id)), 'CONTAINER_ID_INVALID')
        self.call('stop', container_id)

    def target_state(self, container_id):
        gate.require(bool(HEX64.fullmatch(container_id)), 'CONTAINER_ID_INVALID')
        fmt = ('{"id":{{json .Id}},"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
               '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
               '"running":{{json .State.Running}},"status":{{json .State.Status}},'
               '"paused":{{json .State.Paused}},"restarting":{{json .State.Restarting}}}')
        try:
            return json.loads(self.call('inspect', '--type', 'container', '--format', fmt, container_id))
        except (ValueError, TypeError) as exc:
            raise gate.Refused('TARGET_STATE_INVALID') from exc

    def target_networks(self, container_id):
        gate.require(bool(HEX64.fullmatch(container_id)), 'CONTAINER_ID_INVALID')
        try:
            return json.loads(self.call('inspect', '--type', 'container', '--format',
                                        '{{json .NetworkSettings.Networks}}', container_id))
        except (ValueError, TypeError) as exc:
            raise gate.Refused('TARGET_NETWORKS_INVALID') from exc

    def inspect_contract(self, kind, target, fmt):
        # Never persist inspect output, decoder exceptions or stderr digests.
        def unique(pairs):
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError()
            return result

        try:
            args = ('image', 'inspect') if kind == 'image' else ('inspect', '--type', 'container')
            return json.loads(self.call(*args, '--format', fmt, target), object_pairs_hook=unique)
        except Exception:
            pass
        raise gate.Refused('RUNTIME_INSPECT_UNKNOWN')

    def image_defaults(self, image_id):
        gate.require(re.fullmatch(r'sha256:[0-9a-f]{64}', image_id), 'RUNTIME_IMAGE_UNKNOWN')
        return gate.image_defaults(self.inspect_contract('image', image_id, gate.IMAGE_FORMAT))

    def runtime_config(self, cid):
        gate.require(isinstance(cid, str) and HEX64.fullmatch(cid), 'CONTAINER_ID_INVALID')
        return self.inspect_contract('container', cid, gate.RUNTIME_FORMAT)

    def volume_source(self, name):
        return self.call('volume', 'inspect', '--format', '{{.Mountpoint}}', name)

    def snapshot(self):
        run, service = self.run, self.service
        image, logical, _ = gate.SERVICES[service]
        ids = self.call('ps', '-aq', '--no-trunc', '--filter', f'label=com.docker.compose.project={run}').splitlines()
        gate.require(len(ids) == 1 and bool(HEX64.fullmatch(ids[0])), 'PROJECT_CONTAINER_SET_INVALID')
        volume_names = self.call('volume', 'ls', '-q', '--filter', f'label=com.docker.compose.project={run}').splitlines()
        network_ids = self.call('network', 'ls', '-q', '--no-trunc', '--filter', f'label=com.docker.compose.project={run}').splitlines()
        gate.require(volume_names == [run + '_' + logical] and len(network_ids) == 1 and bool(HEX64.fullmatch(network_ids[0])), 'PROJECT_RESOURCE_SET_INVALID')
        try:
            c = json.loads(self.call('inspect', '--type', 'container', '--format', gate.CONTAINER_FORMAT, ids[0]))
            n = json.loads(self.call('network', 'inspect', '--format', gate.NETWORK_FORMAT, network_ids[0]))
            v = json.loads(self.call('volume', 'inspect', '--format', gate.VOLUME_FORMAT, volume_names[0]))
            network_id = self.call('network', 'inspect', '--format', '{{.Id}}', network_ids[0])
            volume_created = self.call('volume', 'inspect', '--format', '{{.CreatedAt}}', volume_names[0])
        except (ValueError, TypeError) as exc:
            raise gate.Refused('METADATA_INVALID') from exc
        image_id = self.call('image', 'inspect', '--format', '{{.Id}}', image)
        gate.require(c.get('id') == ids[0], 'CONTAINER_ID_MISMATCH')
        desktop_postgres = desktop_postgres_bind(service, c.get('mounts'), self)
        network_phase = gate.validate(run, service, c, image_id, n, v, desktop_postgres=desktop_postgres)
        gate.require(network_id == network_ids[0] and n.get('id') == network_id, 'NETWORK_ID_MISMATCH')
        gate.require(bool(volume_created) and volume_created != '<no value>', 'VOLUME_CREATION_TIME_UNKNOWN')
        return {'container_id': ids[0], 'image_id': image_id, 'network_id': network_id,
                'volume': {'id_kind': 'docker-volume-name', 'id': v['name'], 'driver': v['driver'], 'created_at': volume_created,
                           'project': v['project'], 'logical': v['logical']},
                'state': c['state'], 'network_phase': network_phase,
                'mounts': c['mounts'], 'networks': sorted(c['networks'])}


def validate_config(config, run, service, *, require_secret_files=True):
    gate.require(isinstance(config, dict), 'COMPOSE_CONFIG_INVALID')
    services = config.get('services')
    gate.require(isinstance(services, dict) and service in services, 'SERVICE_NOT_CONFIGURED')
    item = services[service]
    image, logical, dest = gate.SERVICES[service]
    allowed_keys = {'image', 'environment', 'networks', 'volumes', 'healthcheck', 'entrypoint'}
    if service in ('redis', 'minio', 'postgres', 'qdrant', 'opensearch'):
        allowed_keys.add('command')
    gate.require(isinstance(item, dict) and set(item).issubset(allowed_keys), 'SERVICE_CONFIG_INVALID')
    # Compose may normalize an unspecified entrypoint to null. No service has
    # an approved explicit override; even empty strings or arrays are refused.
    gate.require(item.get('entrypoint') is None, 'ENTRYPOINT_NOT_APPROVED')
    gate.require(item.get('image') == image and not item.get('build') and not item.get('depends_on'), 'SERVICE_CONFIG_INVALID')
    for key in ('ports', 'container_name', 'network_mode', 'privileged', 'devices'):
        gate.require(not item.get(key), 'SERVICE_CONFIG_INVALID')
    gate.require(set(item.get('networks', {})) == {'test_data'}, 'SERVICE_NETWORK_INVALID')
    networks = config.get('networks', {})
    gate.require(networks.get('test_data', {}).get('name') == run + '_test_data' and networks['test_data'].get('internal') is True and not networks['test_data'].get('external'), 'NETWORK_CONFIG_INVALID')
    volumes = config.get('volumes', {})
    gate.require(volumes.get(logical, {}).get('name') == run + '_' + logical and not volumes[logical].get('external'), 'VOLUME_CONFIG_INVALID')
    mounts = item.get('volumes')
    gate.require(isinstance(mounts, list), 'MOUNT_CONFIG_INVALID')
    expected = {dest: ('volume', logical, False)}
    if service == 'postgres':
        gate.require(item.get('command') is None, 'POSTGRES_COMMAND_INVALID')
        gate.require(item.get('environment') == {'POSTGRES_USER': 'ws01_bootstrap', 'POSTGRES_DB': 'ws01_test',
                     'POSTGRES_PASSWORD_FILE': '/run/ws01/postgres/bootstrap.password'}, 'POSTGRES_ENV_INVALID')
        expected['/run/ws01/postgres/bootstrap.password'] = ('bind', str(ROOT / '.ws01-secrets' / run / 'postgres' / 'bootstrap.password'), True)
    if service == 'redis':
        for name in ('users.acl', 'health.password'):
            expected['/run/ws01/redis/' + name] = ('bind', str(ROOT / '.ws01-secrets' / run / 'redis' / name), True)
        gate.require(item.get('command') in (gate.REDIS_LEGACY_COMMAND, gate.REDIS_DURABLE_COMMAND),
                     'REDIS_COMMAND_INVALID')
    if service == 'minio':
        gate.require(item.get('command') in ('server /data', ['server', '/data']), 'MINIO_COMMAND_INVALID')
    if service == 'qdrant':
        gate.require(item.get('command') is None and
                     item.get('environment', {}).get('QDRANT__SERVICE__JWT_RBAC') == 'true',
                     'QDRANT_CONFIG_INVALID')
    if service == 'opensearch':
        gate.require(item.get('command') is None and item.get('environment') == {
            'DISABLE_SECURITY_PLUGIN': 'false', 'DISABLE_INSTALL_DEMO_CONFIG': 'true',
            'OPENSEARCH_JAVA_OPTS': '-Xms256m -Xmx256m -XX:ActiveProcessorCount=2'}, 'OPENSEARCH_CONFIG_INVALID')
        expected.update({dest: ('bind', str(path), True) for dest, path in gate.opensearch_mounts(run).items()})
    gate.require(len(mounts) == len(expected), 'MOUNT_CONFIG_INVALID')
    gate.require({m.get('target') for m in mounts if isinstance(m, dict)} == set(expected), 'MOUNT_CONFIG_INVALID')
    for mount in mounts:
        gate.require(isinstance(mount, dict) and mount.get('target') in expected, 'MOUNT_CONFIG_INVALID')
        typ, source, readonly = expected[mount['target']]
        gate.require(mount.get('type') == typ and bool(mount.get('read_only', False)) == readonly, 'MOUNT_CONFIG_INVALID')
        if typ == 'volume':
            gate.require(mount.get('source') in (source, run + '_' + source), 'MOUNT_CONFIG_INVALID')
        else:
            if require_secret_files:
                gate.require(gate.same_path(mount.get('source'), source), 'MOUNT_CONFIG_INVALID')
            else:
                actual = mount.get('source')
                gate.require(isinstance(actual, str) and
                             not any(part in ('.', '..') for part in re.split(r'[\\/]', actual)) and
                             os.path.normcase(os.path.abspath(actual)) == os.path.normcase(os.path.abspath(source)),
                             'MOUNT_CONFIG_INVALID')


class ConfigDrift(gate.Refused):
    """A deterministic, non-mutating configuration refusal."""


def contract_hash(value):
    try:
        data = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError) as exc:
        raise gate.Refused('CONTRACT_INVALID') from exc
    return hashlib.sha256(data).hexdigest()


def v2_contracts(config, raw_config, run, service, identity, image_id):
    """Hash only selected service and shared contract; never hash secret values."""
    gate.require(isinstance(config, dict) and set(config) <= {'name', 'services', 'networks', 'volumes'} and
                 config.get('name') == run, 'CONTRACT_CONFIG_INVALID')
    validate_config(config, run, service, require_secret_files=False)
    gate.require(isinstance(identity, dict) and set(identity) == {'context', 'engine', 'endpoint_sha256'} and
                 all(isinstance(x, str) and x for x in identity.values()), 'CONTRACT_IDENTITY_INVALID')
    gate.require(isinstance(image_id, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', image_id) is not None,
                 'IMAGE_ID_UNKNOWN')
    item = config['services'][service]
    env = item.get('environment')
    if env is None:
        env = {}
    gate.require(isinstance(env, dict), 'CONTRACT_ENV_INVALID')
    secret_refs = {'qdrant': {'QDRANT__SERVICE__API_KEY': 'WS01_TEST_QDRANT_API_KEY'},
                   'minio': {'MINIO_ROOT_USER': 'WS01_TEST_MINIO_ROOT_USER',
                             'MINIO_ROOT_PASSWORD': 'WS01_TEST_MINIO_ROOT_PASSWORD'}}.get(service, {})
    expected_env = {'postgres': {'POSTGRES_USER', 'POSTGRES_DB', 'POSTGRES_PASSWORD_FILE'}, 'redis': set(),
                    'qdrant': {'QDRANT__SERVICE__API_KEY', 'QDRANT__SERVICE__JWT_RBAC'},
                    'minio': {'MINIO_ROOT_USER', 'MINIO_ROOT_PASSWORD'},
                    'opensearch': {'DISABLE_SECURITY_PLUGIN', 'DISABLE_INSTALL_DEMO_CONFIG',
                                   'OPENSEARCH_JAVA_OPTS'}}[service]
    gate.require(set(env) == expected_env and all(isinstance(v, str) and v for v in env.values()), 'CONTRACT_ENV_INVALID')
    if secret_refs:
        gate.require(isinstance(raw_config, dict), 'CONTRACT_SECRET_REFERENCE_UNKNOWN')
        raw_env = raw_config.get('services', {}).get(service, {}).get('environment', {})
        gate.require(isinstance(raw_env, dict), 'CONTRACT_SECRET_REFERENCE_UNKNOWN')
        for key, var in secret_refs.items():
            reference = raw_env.get(key)
            gate.require(isinstance(reference, str) and
                         re.fullmatch(r'\$\{' + re.escape(var) + r'(?::\?[^{}]*)?\}', reference),
                         'CONTRACT_SECRET_REFERENCE_UNKNOWN')
    sanitized = {k: ({'environment_reference': secret_refs[k]} if k in secret_refs else v) for k, v in env.items()}
    service_item = dict(item)
    service_item['environment'] = sanitized
    # A secret expanded into a command, healthcheck, or other field must not be hashed.
    def includes_secret(value):
        if isinstance(value, str):
            return any(env[key] in value for key in secret_refs)
        if isinstance(value, dict):
            return any(includes_secret(k) or includes_secret(v) for k, v in value.items())
        if isinstance(value, (list, tuple)):
            return any(includes_secret(v) for v in value)
        return False
    gate.require(not includes_secret(service_item), 'CONTRACT_SECRET_EXPOSURE')
    network = config['networks']['test_data']
    logical = gate.SERVICES[service][1]
    volume = config['volumes'][logical]
    gate.require(isinstance(network, dict) and set(network) <= {'name', 'internal', 'driver', 'labels', 'ipam', 'external'}, 'CONTRACT_NETWORK_INVALID')
    gate.require(isinstance(volume, dict) and set(volume) <= {'name', 'driver', 'labels', 'external'}, 'CONTRACT_VOLUME_INVALID')
    gate.require(network.get('driver', 'bridge') in (None, 'bridge') and volume.get('driver', 'local') in (None, 'local'),
                 'CONTRACT_DRIVER_INVALID')
    health = item.get('healthcheck')
    gate.require(health is None or (isinstance(health, dict) and
                 set(health) <= {'test', 'interval', 'timeout', 'retries', 'start_period', 'start_interval', 'disable'}),
                 'CONTRACT_HEALTHCHECK_INVALID')
    if health is not None and 'test' in health:
        gate.require(isinstance(health['test'], list) and all(isinstance(x, str) for x in health['test']),
                     'CONTRACT_HEALTHCHECK_INVALID')
    if health is not None:
        for key in ('interval', 'timeout', 'start_period', 'start_interval'):
            gate.require(key not in health or isinstance(health[key], str), 'CONTRACT_HEALTHCHECK_INVALID')
        gate.require('retries' not in health or type(health['retries']) is int, 'CONTRACT_HEALTHCHECK_INVALID')
        gate.require('disable' not in health or type(health['disable']) is bool, 'CONTRACT_HEALTHCHECK_INVALID')
    net_options = item['networks']['test_data']
    gate.require(net_options is None or (isinstance(net_options, dict) and
                 set(net_options) <= {'aliases', 'ipv4_address', 'ipv6_address', 'link_local_ips', 'priority', 'gw_priority'}),
                 'CONTRACT_NETWORK_OPTIONS_INVALID')
    if net_options is not None:
        for key in ('aliases', 'link_local_ips'):
            gate.require(key not in net_options or (isinstance(net_options[key], list) and
                         all(isinstance(v, str) for v in net_options[key])), 'CONTRACT_NETWORK_OPTIONS_INVALID')
        for key in ('ipv4_address', 'ipv6_address'):
            gate.require(key not in net_options or isinstance(net_options[key], str), 'CONTRACT_NETWORK_OPTIONS_INVALID')
        for key in ('priority', 'gw_priority'):
            gate.require(key not in net_options or type(net_options[key]) is int, 'CONTRACT_NETWORK_OPTIONS_INVALID')
    ipam = network.get('ipam')
    gate.require(ipam in (None, {}), 'CONTRACT_IPAM_INVALID')
    for resource, logical_name, label_name in [(network, 'test_data', 'network'), (volume, logical, 'volume')]:
        labels = resource.get('labels')
        if labels is None:
            labels = {}
        gate.require(isinstance(labels, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in labels.items()),
                     'CONTRACT_LABELS_INVALID')
        expected_labels = {'com.docker.compose.project': run, 'com.docker.compose.' + label_name: logical_name}
        gate.require(all(not k.startswith('com.docker.compose.') or expected_labels.get(k) == v for k, v in labels.items()),
                     'CONTRACT_LABELS_INVALID')
    for mount in item['volumes']:
        gate.require(set(mount) <= {'type', 'source', 'target', 'read_only', 'volume', 'bind'}, 'CONTRACT_MOUNT_INVALID')
        gate.require('read_only' not in mount or type(mount['read_only']) is bool, 'CONTRACT_MOUNT_INVALID')
        for option, allowed in [('bind', {'propagation', 'create_host_path', 'selinux'}),
                                ('volume', {'nocopy', 'subpath'})]:
            value = mount.get(option)
            gate.require(value is None or (isinstance(value, dict) and set(value) <= allowed), 'CONTRACT_MOUNT_INVALID')
            if value is not None:
                for key, setting in value.items():
                    if key in ('create_host_path', 'nocopy'):
                        gate.require(type(setting) is bool, 'CONTRACT_MOUNT_INVALID')
                    else:
                        gate.require(isinstance(setting, str), 'CONTRACT_MOUNT_INVALID')
    shared = {'version': 1, 'project': run, 'service': service, 'identity': identity,
              'network': network, 'volume': volume, 'service_networks': item['networks'],
              'mounts': item['volumes'], 'expected_labels': {'project': run, 'network': 'test_data', 'volume': logical},
              'ports': 'not-published', 'host_network': False, 'privileged': False}
    service_contract = {'version': 1, 'service': service, 'image_id': image_id, 'config': service_item}
    return {'contract_version': 1, 'image_id': image_id, 'service_sha256': contract_hash(service_contract),
            'shared_sha256': contract_hash(shared)}


def current_contracts(backend, run, service, identity):
    pinned = getattr(backend, 'inputs', None) is not None
    if pinned:
        backend.verify_inputs()
    else:
        source_hashes = (digest(COMPOSE), digest(ENV_FILE))
    config = backend.config()
    raw = backend.config(raw=True) if service in ('qdrant', 'minio') else None
    image_id = backend.image_id()
    try:
        contracts = v2_contracts(config, raw, run, service, identity, image_id)
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        raise gate.Refused('CONTRACT_INVALID') from exc
    if pinned:
        backend.verify_inputs()
    else:
        gate.require(source_hashes == (digest(COMPOSE), digest(ENV_FILE)), 'CONTRACT_SOURCE_CHANGED')
    return contracts


def check_config_contract(manifest, backend):
    if manifest['version'] == 1:
        if digest(COMPOSE) != manifest['compose_sha256'] or digest(ENV_FILE) != manifest['env_sha256']:
            raise ConfigDrift('COMPOSE_CHANGED')
        return
    gate.require(manifest['version'] in (2, 3) and isinstance(manifest.get('contracts'), dict), 'MANIFEST_VERSION_INVALID')
    try:
        current = current_contracts(backend, manifest['run'], manifest['service'], manifest['identity'])
    except gate.Refused as exc:
        if isinstance(exc, DockerFailure) or 'UNKNOWN' in error_code(exc):
            raise
        raise ConfigDrift(error_code(exc)) from exc
    if current != manifest['contracts']:
        raise ConfigDrift('CONFIG_CONTRACT_CHANGED')


def runtime_plan(manifest, backend):
    """Derive only from the pinned expansion whose contracts match Prepare."""
    run, service = manifest['run'], manifest['service']
    backend.verify_inputs()
    config = backend.config()
    image_id = backend.image_id()
    gate.require(image_id == manifest['contracts']['image_id'], 'RUNTIME_IMAGE_CHANGED')
    raw = backend.config(raw=True) if service in ('qdrant', 'minio') else None
    gate.require(v2_contracts(config, raw, run, service, manifest['identity'], image_id)
                 == manifest['contracts'], 'CONFIG_CONTRACT_CHANGED')
    defaults = backend.image_defaults(image_id)
    expected = gate.effective_config(config['services'][service], defaults, image_id, run, service)
    backend.verify_inputs()
    return expected


def desktop_postgres_bind(service, mounts, backend, expected_identity=None):
    """Allow Windows bind metadata only from the local Desktop Linux engine."""
    if os.name != 'nt' or service != 'postgres' or not any(
        isinstance(mount, dict) and mount.get('Type') == 'bind'
        and re.match(r'^[dD]:[\\/]', str(mount.get('Source', '')))
        for mount in (mounts or [])
    ):
        return False
    identity = backend.identity()
    if expected_identity is not None:
        gate.require(identity == expected_identity, 'DOCKER_IDENTITY_CHANGED')
    endpoint = b'npipe:////./pipe/dockerDesktopLinuxEngine'
    return (identity['context'] == 'desktop-linux' and
            identity['endpoint_sha256'] == hashlib.sha256(endpoint).hexdigest())


def verify_runtime(manifest, backend, resources, prior=None):
    registered = manifest['resources']
    cid = registered['container_id']
    gate.require(isinstance(cid, str) and HEX64.fullmatch(cid) and resources['container_id'] == cid,
                 'CONTAINER_ID_MISMATCH')
    expected = runtime_plan(manifest, backend)
    if prior is not None:
        gate.validate_runtime_config(prior, expected)
    gate.require(resources['image_id'] == registered['image_id'] == expected['Image'], 'RUNTIME_IMAGE_CHANGED')
    ref, logical, _ = gate.SERVICES[manifest['service']]
    name = manifest['run'] + '_' + logical
    gate.require(resources['volume']['id'] == name, 'VOLUME_IDENTITY_MISMATCH')
    raw = backend.runtime_config(cid)
    desktop_postgres = desktop_postgres_bind(manifest['service'], raw.get('Mounts'), backend, manifest['identity'])
    observed = gate.observed_config(raw, cid, ref, expected, backend.volume_source(name), resources['mounts'],
                                    desktop_postgres=desktop_postgres)
    gate.validate_runtime_config(expected, observed)
    return expected


def before_mutation(manifest, backend, resources=None):
    if manifest['version'] != 3:
        return
    try:
        if resources is None:
            return runtime_plan(manifest, backend)
        return verify_runtime(manifest, backend, resources)
    except Exception as exc:
        code = error_code(exc) if isinstance(exc, gate.Refused) else 'RUNTIME_CONFIG_UNKNOWN'
    raise ConfigDrift(code)


def snapshot_error(exc):
    return error_code(exc) if isinstance(exc, gate.Refused) else 'SNAPSHOT_INPUT_UNAVAILABLE'


def bind_inputs(stack, store, manifest, backend):
    if manifest['version'] != 3:
        if 'inputs' in manifest or (isinstance(store, ManifestStore) and
                                    os.path.lexists(store.root / manifest['run'])):
            raise ConfigDrift('MANIFEST_VERSION_INVALID')
        return
    def verify():
        try:
            expected = inputs.verify(manifest)
            if qdrant_key is not None:
                expected['WS01_TEST_QDRANT_API_KEY'] = qdrant_key
            expected.update(minio_env)
            gate.require(expected == backend.env and backend.inputs is inputs and
                         backend.run == inputs.run and backend.service == inputs.service,
                         'SNAPSHOT_BINDING_CHANGED')
        except ConfigDrift:
            raise
        except Exception as exc:
            raise ConfigDrift(snapshot_error(exc)) from None

    try:
        inputs = run_inputs.Inputs(store, ROOT, manifest['run'], manifest['service'])
        _, backend.env = stack.enter_context(inputs.pinned())
        qdrant_key = None
        minio_env = {}
        if manifest['service'] == 'minio' and 'minio_bootstrap' in manifest:
            from minio_case_lifecycle import bind_bootstrap
            minio_env = bind_bootstrap(stack, store, manifest['run'], manifest['minio_bootstrap'])
            backend.env.update(minio_env)
            backend.minio_bootstrap_bound = True
        if manifest['service'] == 'opensearch' and 'opensearch_bootstrap' in manifest:
            from opensearch_v3 import bind_bootstrap
            bind_bootstrap(stack, backend, manifest['opensearch_bootstrap'])
        if manifest['service'] == 'qdrant' and 'qdrant_bootstrap' in manifest:
            path = store.root / (manifest['run'] + '.qdrant.key')
            run_inputs.state_acl(store.root, path)
            found = stack.enter_context(run_inputs.guard(path))
            gate.require(list(found) == manifest['qdrant_bootstrap'], 'QDRANT_BOOTSTRAP_CHANGED')
            qdrant_key = path.read_text(encoding='ascii')
            gate.require(re.fullmatch(r'[0-9a-f]{64}', qdrant_key), 'QDRANT_BOOTSTRAP_INVALID')
            backend.env['WS01_TEST_QDRANT_API_KEY'] = qdrant_key
            backend.qdrant_key_bound = True
        backend.inputs = inputs
        backend.verify_inputs = verify
        verify()
    except ConfigDrift:
        raise
    except Exception as exc:
        raise ConfigDrift(snapshot_error(exc)) from None


def prepare(service, context, backend_factory=Docker, store=None, run=None, *, local_postgres=False,
            qdrant_test_ttl=None, parent=None):
    store = store or ManifestStore()
    with ExitStack() as stack:
        if isinstance(store, ManifestStore) and store.fixed_root:
            pin_state_root(stack, store)
        return _prepare(service, context, backend_factory, store, run, local_postgres=local_postgres,
                        qdrant_test_ttl=qdrant_test_ttl, parent=parent)


def _prepare(service, context, backend_factory, store, run, *, local_postgres=False, qdrant_test_ttl=None, parent=None):
    gate.require(service in gate.SERVICES, 'SERVICE_NOT_APPROVED')
    gate.require(not local_postgres or service == 'postgres', 'LOCAL_POSTGRES_SERVICE_REQUIRED')
    gate.require(qdrant_test_ttl is None or
                 (service == 'qdrant' and type(qdrant_test_ttl) is int and 15 <= qdrant_test_ttl <= 120),
                 'QDRANT_TEST_TTL_INVALID')
    run = run or 'ws01st' + secrets.token_hex(12)
    gate.require(bool(gate.RUN.fullmatch(run)), 'RUN_ID_INVALID')
    gate.require(not store.path(run).exists(), 'MANIFEST_EXISTS')
    gate.require(not (ROOT / '.ws01-secrets' / run).exists(), 'SECRET_DIRECTORY_EXISTS')
    inputs, hashes = run_inputs.Inputs(store, ROOT, run, service).create(COMPOSE, ENV_FILE)
    manifest = {'version': 3, 'run': run, 'project': run, 'service': service, 'inputs': inputs,
                'compose_sha256': hashes[0], 'env_sha256': hashes[1], 'state': 'PREPARED', 'resources': None}
    if local_postgres:
        manifest['postgres_local_cases'] = True
    if parent is not None:
        manifest['parent_run'] = parent
    if qdrant_test_ttl is not None:
        manifest['qdrant_test_ttl'] = qdrant_test_ttl
    backend = backend_factory(context, service, run)
    with ExitStack() as stack:
        bind_inputs(stack, store, manifest, backend)
        identity = backend.identity()
        backend.fresh()
        manifest['identity'] = identity
        manifest['contracts'] = current_contracts(backend, run, service, identity)
        if service == 'qdrant':
            path = store.root / (run + '.qdrant.key')
            with path.open('x', encoding='ascii') as stream:
                stream.write(secrets.token_hex(32))
                stream.flush()
                os.fsync(stream.fileno())
            run_inputs.state_acl(store.root, path)
            with run_inputs.guard(path) as found:
                manifest['qdrant_bootstrap'] = list(found)
        if service == 'opensearch':
            from opensearch_v3 import prepare_bootstrap
            manifest['opensearch_bootstrap'] = prepare_bootstrap(run)
        if service == 'minio':
            from minio_case_lifecycle import prepare_bootstrap
            manifest['minio_bootstrap'] = prepare_bootstrap(store, run)
        store.write(manifest, new=True)
    return manifest


def error_code(exc):
    """Keep diagnostics useful without writing arbitrary exception text or secrets."""
    value = str(exc)
    if isinstance(exc, gate.Refused) and re.fullmatch(r'[A-Z0-9_]{1,80}', value):
        return value
    return type(exc).__name__


def diagnostic_error(exc):
    details = {'code': error_code(exc)}
    if isinstance(exc, DockerFailure):
        details['docker'] = exc.details.copy()
    return details


def contain_started_container(manifest, backend, phase, failure):
    """Idempotently contain only the exact recorded target, without deleting it."""
    diagnostic = {'phase': phase, 'failure': error_code(failure), 'failure_details': diagnostic_error(failure), 'stop_attempted': False}
    try:
        run = manifest.get('run')
        service = manifest.get('service')
        cid = (manifest.get('resources') or {}).get('container_id')
        gate.require(bool(gate.RUN.fullmatch(str(run))) and manifest.get('project') == run, 'MANIFEST_IDENTITY_INVALID')
        gate.require(service in gate.SERVICES and backend.run == run and backend.service == service, 'TARGET_RUN_MISMATCH')
        gate.require(backend.context == manifest.get('identity', {}).get('context'), 'CONTEXT_MISMATCH')
        gate.require(isinstance(cid, str) and bool(HEX64.fullmatch(cid)), 'CONTAINER_ID_INVALID')
        diagnostic['container_id'] = cid

        def observe():
            gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
            result = backend.target_state(cid)
            gate.require(isinstance(result, dict) and result.get('id') == cid and result.get('project') == run and result.get('service') == service, 'TARGET_IDENTITY_MISMATCH')
            gate.require(type(result.get('running')) is bool and type(result.get('paused')) is bool and type(result.get('restarting')) is bool, 'TARGET_STATE_UNKNOWN')
            status = result.get('status')
            running = result['running']
            if not running:
                gate.require(status in ('created', 'exited', 'dead') and not result['paused'] and not result['restarting'], 'TARGET_STATE_UNKNOWN')
            else:
                gate.require(status in ('running', 'paused', 'restarting'), 'TARGET_STATE_UNKNOWN')
            return {'status': status, 'running': running, 'paused': result['paused'], 'restarting': result['restarting']}

        initial = observe()
        diagnostic['before_stop'] = initial
        if phase == 'START':
            # Record the failed-start network state without changing it. A
            # diagnostic failure must not prevent containment of a running ID.
            try:
                networks = backend.target_networks(cid)
                gate.require(isinstance(networks, dict) and all(isinstance(k, str) for k in networks), 'TARGET_NETWORKS_INVALID')
                diagnostic['start_failure_network'] = 'NETWORKS_EMPTY' if not networks else 'NETWORKS_PRESENT'
                diagnostic['start_failure_network_keys'] = sorted(networks)
            except BaseException as exc:
                diagnostic['start_failure_network'] = 'NETWORKS_UNKNOWN'
                diagnostic['start_failure_network_error'] = error_code(exc)
        if not initial['running']:
            return 'FAILED_STOPPED', diagnostic
        diagnostic['stop_attempted'] = True
        stop_error = None
        try:
            backend.stop(cid)
            diagnostic['stop_command'] = 'SUCCEEDED'
        except BaseException as exc:
            stop_error = exc
            diagnostic['stop_command'] = 'FAILED'
            diagnostic['stop_failure'] = error_code(exc)
            diagnostic['stop_failure_details'] = diagnostic_error(exc)
        # Reinspect even when the stop command failed; a failed command still
        # remains UNKNOWN because its effects and error are not trustworthy.
        final = observe()
        diagnostic['after_stop'] = final
        if stop_error is not None or final['running']:
            diagnostic['containment'] = 'STOP_FAILED_OR_STILL_RUNNING'
            return 'FAILED_UNKNOWN', diagnostic
        return 'FAILED_STOPPED', diagnostic
    except BaseException as exc:
        diagnostic['containment_failure'] = error_code(exc)
        diagnostic['containment_failure_details'] = diagnostic_error(exc)
        return 'FAILED_UNKNOWN', diagnostic


def require_manifest(manifest, run, context, state):
    gate.require(bool(gate.RUN.fullmatch(str(run))) and isinstance(manifest, dict) and
                 manifest.get('run') == run and manifest.get('project') == run, 'MANIFEST_IDENTITY_INVALID')
    gate.require(type(manifest.get('version')) is int and manifest.get('version') in (1, 2, 3) and manifest.get('state') == state and
                 manifest.get('service') in gate.SERVICES, 'RUN_STATE_INVALID')
    gate.require(isinstance(manifest.get('identity'), dict) and
                 manifest['identity'].get('context') == context, 'CONTEXT_MISMATCH')


def record_failure(manifest, backend, phase, exc, start_attempted, store):
    if start_attempted:
        state, diagnostic = contain_started_container(manifest, backend, phase, exc)
    else:
        state, diagnostic = 'FAILED_UNKNOWN', {'phase': phase, 'failure': error_code(exc),
                                               'failure_details': diagnostic_error(exc), 'stop_attempted': False}
    manifest['state'] = state
    manifest.setdefault('diagnostics', []).append(diagnostic)
    try:
        store.write(manifest)
        return True
    except BaseException as persistence_error:
        print('MANIFEST_WRITE_FAILED: containment=' + state + ' phase=' + phase +
              ' failure=' + error_code(exc) + ' persistence=' + error_code(persistence_error) +
              '; diagnostic=' + json.dumps(diagnostic, sort_keys=True) + '; lock retained', file=sys.stderr)
        return False


def require_reliable_locked_manifest(manifest, run, context):
    """Reject damaged or ambiguous lock-held state without overwriting it."""
    states = {'PREPARED', 'CREATING', 'CREATED', 'CREATED_VERIFIED', 'STARTING',
              'RUN_READY', 'FAILED_UNKNOWN', 'FAILED_STOPPED'}
    gate.require(isinstance(manifest, dict) and manifest.get('run') == run and
                 manifest.get('project') == run and type(manifest.get('version')) is int and manifest.get('version') in (1, 2, 3) and
                 manifest.get('service') in gate.SERVICES and
                 isinstance(manifest.get('identity'), dict) and
                 manifest['identity'].get('context') == context and
                 manifest.get('state') in states, 'LOCKED_MANIFEST_UNRELIABLE')


def release_run_lock(lock):
    try:
        if isinstance(lock, Path):
            run_inputs.state_acl(lock.parent, lock)
        lock.unlink(missing_ok=False)
    except (OSError, gate.Refused) as exc:
        print('RUN_LOCK_RELEASE_FAILED: persisted manifest retained; manual investigation required', file=sys.stderr)
        raise gate.Refused('RUN_LOCK_RELEASE_FAILED') from exc


def plan_mutation(backend, container_id=None):
    try:
        return backend.mutation(container_id)
    except gate.Refused as exc:
        raise ConfigDrift(error_code(exc)) from exc


def persisted_success(store, manifest, success, predecessor):
    """Reconcile ambiguous final writes under the run lock before any compensation."""
    saved = store.read(manifest['run'])
    if saved.get('state') == success:
        gate.require(saved == manifest, 'SUCCESS_MANIFEST_CONFLICT')
        return True
    gate.require(saved == predecessor, 'MANIFEST_TRANSITION_UNKNOWN')
    return False


def pin_state_root(stack, store):
    if isinstance(store, ManifestStore):
        root = store.root.absolute()
        if store.fixed_root:
            gate.require(os.path.lexists(root), 'STATE_ROOT_MISSING')
        run_inputs.pin_parents(stack, root)
        identity = stack.enter_context(run_inputs.guard(root, True))
        if store.fixed_root:
            gate.require(identity == MANIFEST_DIR_ID, 'STATE_ROOT_IDENTITY_MISMATCH')
            for directory in (root.parent.parent, root.parent, root):
                run_inputs.state_acl(directory)


def create_only(run, context, backend_factory=Docker, store=None, *, parent=None):
    store = store or ManifestStore()
    with ExitStack() as stack:
        pin_state_root(stack, store)
        if parent is not None:
            from postgres_local_lock import run_lock
            stack.enter_context(run_lock(store, run))
            return _create_only(run, context, backend_factory, store, parent=parent)
        return _create_only(run, context, backend_factory, store)


def _create_only(run, context, backend_factory, store, *, parent=None):
    """Create and verify a previously prepared run; never start a container."""
    manifest = store.read(run)
    gate.require(manifest.get('parent_run') == parent, 'USE_PARENT_RUN')
    recoverable = parent is not None
    initial = manifest['state']
    gate.require(initial == 'PREPARED' or (recoverable and initial in ('CREATING', 'CREATED')), 'RUN_STATE_INVALID')
    require_manifest(manifest, run, context, initial)
    guards = ExitStack()
    lock = None if recoverable else store.claim(run)
    retain_lock = False
    entered = False
    create_attempted = False
    finishing = False

    def submitted():
        nonlocal create_attempted
        if recoverable:
            manifest['create_phase'] = 'SUBMITTED'
            store.write(manifest)
        create_attempted = True

    backend = None
    try:
        try:
            if isinstance(lock, Path):
                guards.enter_context(run_inputs.guard(lock.absolute()))
            manifest = store.read(run)
            require_reliable_locked_manifest(manifest, run, context)
            gate.require(manifest.get('parent_run') == parent, 'USE_PARENT_RUN')
        except BaseException:
            retain_lock = True
            raise
        require_manifest(manifest, run, context, initial)
        entered = True
        backend = backend_factory(context, manifest['service'], run)
        bind_inputs(guards, store, manifest, backend)
        gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
        check_config_contract(manifest, backend)
        dispatch_required = initial == 'PREPARED' or (
            initial == 'CREATING' and manifest.get('create_phase') == 'INTENT')
        if dispatch_required:
            backend.fresh()
        backend.credentials()
        try:
            validate_config(backend.config(), run, manifest['service'])
        except gate.Refused as exc:
            if isinstance(exc, DockerFailure):
                raise
            raise ConfigDrift(error_code(exc)) from exc
        secret_identities = backend.secret_identities() if manifest['version'] in (2, 3) else None
        if manifest['version'] == 3:
            backend.verify_inputs()
        planned = before_mutation(manifest, backend)
        if recoverable:
            binding = contract_hash({'shared_sha256': manifest['contracts']['shared_sha256'],
                                     'secret_identities': secret_identities})
            if initial == 'PREPARED':
                manifest.update(create_phase='INTENT', secret_identities=secret_identities,
                                secret_binding_sha256=binding)
            else:
                gate.require(manifest.get('secret_identities') == secret_identities and
                             manifest.get('secret_binding_sha256') == binding and
                             manifest.get('create_phase') in ('INTENT', 'SUBMITTED'),
                             'CREATE_RECOVERY_INTENT_UNKNOWN')
        if dispatch_required:
            dispatch = plan_mutation(backend)
            manifest['state'] = 'CREATING'
            store.write(manifest)
            if planned is not None:
                gate.require(backend.image_id() == planned['Image'], 'RUNTIME_IMAGE_CHANGED')
            dispatch(submitted)
        if manifest['version'] == 3:
            backend.verify_inputs()
        if not recoverable:
            manifest['state'] = 'CREATED'; store.write(manifest)
        before = backend.snapshot()
        gate.require(before['state'] == 'created' and before['network_phase'] == 'NETWORK_CONFIGURED_PENDING_START', 'CONTAINER_STARTED_EARLY')
        gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
        check_config_contract(manifest, backend)
        if manifest['version'] == 3:
            # Register the resource identity under the lock before inspecting
            # effective configuration. CREATED grants no start permission.
            if recoverable:
                if manifest['resources'] is not None:
                    require_same_resources(manifest['resources'], before)
                verify_runtime(dict(manifest, resources=before), backend, before, planned)
            manifest.update(state='CREATED', resources=before)
            store.write(manifest)
            if not recoverable:
                verify_runtime(manifest, backend, before, planned)
        predecessor = copy.deepcopy(manifest)
        if manifest['version'] in (2, 3):
            gate.require(backend.secret_identities() == secret_identities, 'SECRET_FILE_IDENTITY_CHANGED')
            manifest['secret_identities'] = secret_identities
            manifest['secret_binding_sha256'] = contract_hash({'shared_sha256': manifest['contracts']['shared_sha256'],
                                                                'secret_identities': secret_identities})
        manifest['resources'] = before
        finishing = True
        manifest['state'] = 'CREATED_VERIFIED'
        store.write(manifest)
        return manifest
    except BaseException as exc:
        if not entered:
            raise
        if finishing:
            retain_lock = True
            complete = persisted_success(store, manifest, 'CREATED_VERIFIED', predecessor)
            retain_lock = False
            if complete:
                raise gate.Refused('SUCCESS_PERSISTED_CREATED_VERIFIED') from exc
        if recoverable and manifest['state'] in ('CREATING', 'CREATED'):
            raise
        if isinstance(exc, ConfigDrift) and not create_attempted and manifest['state'] == 'PREPARED':
            print('CONFIG_DRIFT: phase=CREATE_ONLY code=' + error_code(exc), file=sys.stderr)
            raise
        if not record_failure(manifest, backend, 'CREATE_ONLY' if create_attempted else (
                'CREATE_NOT_SUBMITTED' if manifest['state'] == 'CREATING' else 'PRE_CREATE'), exc, False, store):
            retain_lock = True
            raise gate.Refused('FAILURE_MANIFEST_PERSISTENCE_FAILED') from exc
        raise
    finally:
        guards.close()
        if lock is not None and not retain_lock:
            release_run_lock(lock)


def start_run(run, context, *, authorized=False, backend_factory=Docker, store=None, parent=None):
    """Start only an authorized, freshly reverified CREATED_VERIFIED run."""
    gate.require(authorized is True, 'START_AUTHORIZATION_REQUIRED')
    store = store or ManifestStore()
    with ExitStack() as stack:
        pin_state_root(stack, store)
        manifest = store.read(run)
        gate.require(manifest.get('parent_run') == parent, 'USE_PARENT_RUN')
        if manifest.get('service') == 'all':
            from v3_multi_run import start_all
            return start_all(run, context)
        resumable = (isinstance(store, ManifestStore) and store.fixed_root and
                     manifest.get('version') == 3 and
                     (manifest.get('service') == 'opensearch' or parent is not None))
        if resumable:
            from postgres_local_lock import run_lock
            stack.enter_context(run_lock(store, run))
            return _start_run(run, context, backend_factory, store, resumable=True)
        return _start_run(run, context, backend_factory, store)


def _start_run(run, context, backend_factory, store, *, resumable=False):
    manifest = store.read(run)
    resuming = resumable and manifest.get('state') == 'STARTING'
    if resumable and manifest.get('state') == 'RUN_READY':
        require_manifest(manifest, run, context, 'RUN_READY')
        from opensearch_v3 import bootstrap_target, security_index_identity, verify_security
        with ExitStack() as guards:
            backend = backend_factory(context, 'opensearch', run)
            bind_inputs(guards, store, manifest, backend)
            gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
            check_config_contract(manifest, backend)
            current = backend.snapshot()
            require_same_resources(manifest['resources'], current)
            gate.require(current['state'] == 'running' and current['network_phase'] == 'NETWORK_CONNECTED' and
                         backend.secret_identities() == manifest['secret_identities'], 'OPENSEARCH_RUN_CHANGED')
            verify_runtime(manifest, backend, current)
            index = manifest.get('opensearch_security_index')
            if index is None:
                cluster = verify_security(backend, current['container_id'])
            else:
                http, cluster = bootstrap_target(backend, current['container_id'])
                gate.require(security_index_identity(http) == index, 'OPENSEARCH_SECURITY_INDEX_IDENTITY_CHANGED')
            gate.require(cluster == manifest['opensearch_cluster'], 'OPENSEARCH_CLUSTER_CHANGED')
        return manifest
    expected_state = 'STARTING' if resuming else 'CREATED_VERIFIED'
    require_manifest(manifest, run, context, expected_state)
    if resuming:
        if manifest['service'] == 'opensearch':
            gate.require(manifest.get('opensearch_start') in ('DISPATCHING', 'SECURITY_INITIALIZING', 'SECURITY_READY'),
                         'OPENSEARCH_BOOTSTRAP_REQUIRES_REVIEW')
        else:
            gate.require(manifest.get('start_intent') == manifest['resources']['container_id'],
                         'START_RECOVERY_INTENT_UNKNOWN')
    guards = ExitStack()
    lock = None if resumable else store.claim(run)
    start_attempted = False
    finishing = False

    def submitted():
        nonlocal start_attempted, phase
        start_attempted = True
        phase = 'START'

    retain_lock = False
    entered = False
    backend = None
    phase = 'PRE_START'
    try:
        try:
            if isinstance(lock, Path):
                guards.enter_context(run_inputs.guard(lock.absolute()))
            manifest = store.read(run)
            require_reliable_locked_manifest(manifest, run, context)
        except BaseException:
            retain_lock = True
            raise
        require_manifest(manifest, run, context, expected_state)
        entered = True
        before = manifest.get('resources')
        gate.require(isinstance(before, dict) and isinstance(before.get('container_id'), str) and
                     bool(HEX64.fullmatch(before['container_id'])), 'CONTAINER_ID_INVALID')
        gate.require(before.get('state') == 'created' and
                     before.get('network_phase') == 'NETWORK_CONFIGURED_PENDING_START', 'CREATED_SNAPSHOT_INVALID')
        backend = backend_factory(context, manifest['service'], run)
        bind_inputs(guards, store, manifest, backend)
        gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
        check_config_contract(manifest, backend)
        current = backend.snapshot()
        running = current.get('state') == 'running' and current.get('network_phase') == 'NETWORK_CONNECTED'
        gate.require((resuming and running) or (current.get('state') == 'created' and
                     current.get('network_phase') == 'NETWORK_CONFIGURED_PENDING_START'), 'CREATED_SNAPSHOT_INVALID')
        gate.require(manifest.get('opensearch_start') not in ('SECURITY_INITIALIZING', 'SECURITY_READY') or running,
                     'OPENSEARCH_BOOTSTRAP_TARGET_INVALID')
        require_same_resources(before, current)
        if manifest['version'] in (2, 3):
            gate.require(isinstance(manifest.get('secret_identities'), dict), 'SECRET_FILE_IDENTITY_UNKNOWN')
            gate.require(manifest.get('secret_binding_sha256') == contract_hash(
                {'shared_sha256': manifest['contracts']['shared_sha256'], 'secret_identities': manifest['secret_identities']}),
                'SECRET_BINDING_INVALID')
            if backend.secret_identities() != manifest['secret_identities']:
                raise ConfigDrift('SECRET_FILE_IDENTITY_CHANGED')
        gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
        check_config_contract(manifest, backend)
        planned = before_mutation(manifest, backend, current)
        if not running:
            dispatch = plan_mutation(backend, before['container_id'])
        if not resuming:
            if resumable and manifest['service'] == 'opensearch':
                manifest['opensearch_start'] = 'DISPATCHING'
            elif resumable:
                manifest['start_intent'] = before['container_id']
            manifest['state'] = 'STARTING'
            store.write(manifest)
        predecessor = copy.deepcopy(manifest)
        phase = 'START_NOT_SUBMITTED'
        if planned is not None:
            gate.require(backend.image_id() == planned['Image'], 'RUNTIME_IMAGE_CHANGED')
        if running:
            submitted()
        else:
            dispatch(submitted)
        phase = 'POST_VERIFY'
        after = backend.snapshot()
        gate.require(after['state'] == 'running' and after['network_phase'] == 'NETWORK_CONNECTED', 'CONTAINER_NOT_RUNNING')
        require_same_resources(before, after)
        if manifest['version'] == 3:
            verify_runtime(manifest, backend, after, planned)
        gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
        if manifest['version'] in (2, 3):
            check_config_contract(manifest, backend)
            gate.require(backend.secret_identities() == manifest['secret_identities'], 'SECRET_FILE_IDENTITY_CHANGED')
        if manifest['service'] == 'opensearch':
            from opensearch_v3 import bootstrap_target, initialize_security, verify_security
            if manifest.get('opensearch_start') == 'SECURITY_READY':
                index = manifest.get('opensearch_security_index')
                if index is None:
                    cluster = verify_security(backend, after['container_id'])
                else:
                    http, cluster = bootstrap_target(backend, after['container_id'])
                    gate.require(cluster == manifest.get('opensearch_import_cluster'), 'OPENSEARCH_CLUSTER_CHANGED')
                    initialize_security(backend, http, expected_index=index)
                gate.require(cluster == manifest.get('opensearch_cluster'), 'OPENSEARCH_CLUSTER_CHANGED')
            else:
                initializing = manifest.get('opensearch_start') == 'SECURITY_INITIALIZING'
                http, cluster = bootstrap_target(backend, after['container_id'], wait=not initializing)
                if initializing:
                    gate.require(manifest.get('opensearch_import_cluster') == cluster,
                                 'OPENSEARCH_SECURITY_INTENT_IDENTITY_UNKNOWN')
                elif resumable:
                    manifest['opensearch_start'] = 'SECURITY_INITIALIZING'
                    manifest['opensearch_import_cluster'] = cluster
                    store.write(manifest)
                manifest['opensearch_security_index'] = initialize_security(backend, http)
                manifest['opensearch_cluster'] = cluster
                if resumable:
                    manifest['opensearch_start'] = 'SECURITY_READY'
                    store.write(manifest)
                    predecessor = copy.deepcopy(manifest)
            if resumable:
                confirmed = backend.snapshot()
                require_same_resources(after, confirmed)
                gate.require(confirmed['state'] == 'running' and confirmed['network_phase'] == 'NETWORK_CONNECTED' and
                             backend.identity() == manifest['identity'] and
                             backend.secret_identities() == manifest['secret_identities'], 'OPENSEARCH_RUN_CHANGED')
                verify_runtime(manifest, backend, confirmed, planned)
                after = confirmed
        finishing = True
        manifest['state'] = 'RUN_READY'
        manifest['resources'] = after
        store.write(manifest)
        return manifest
    except BaseException as exc:
        if not entered:
            raise
        if finishing:
            retain_lock = True
            complete = persisted_success(store, manifest, 'RUN_READY', predecessor)
            retain_lock = False
            if complete:
                raise gate.Refused('SUCCESS_PERSISTED_RUN_READY') from exc
        if resumable and manifest.get('opensearch_start') in ('SECURITY_INITIALIZING', 'SECURITY_READY'):
            # Keep the durable intent and exact resources available for read-only reinspection.
            raise
        if resumable and manifest.get('parent_run') and manifest['state'] == 'STARTING':
            raise
        if isinstance(exc, ConfigDrift) and not start_attempted and manifest['state'] == 'CREATED_VERIFIED':
            print('CONFIG_DRIFT: phase=PRE_START code=' + error_code(exc), file=sys.stderr)
            raise
        if not record_failure(manifest, backend, phase, exc, start_attempted, store):
            retain_lock = True
            raise gate.Refused('FAILURE_MANIFEST_PERSISTENCE_FAILED') from exc
        raise
    finally:
        guards.close()
        if lock is not None and not retain_lock:
            release_run_lock(lock)


def preflight_host():
    if os.name == 'nt':
        gate.require((3, 10) <= sys.version_info[:2] <= (3, 12), 'WS01_HOST_PYTHON_UNSUPPORTED')
        try:
            import pywintypes
            import win32api
            import win32con
            import win32file
            import win32security
        except (ImportError, OSError):
            raise gate.Refused('WS01_HOST_PYWIN32_UNAVAILABLE') from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('check-state-root')
    p = sub.add_parser('prepare'); p.add_argument('--context', required=True); p.add_argument('--service', required=True, choices=['all', *sorted(gate.SERVICES)])
    p.add_argument('--authorize-local-postgres', action='store_true')
    p.add_argument('--qdrant-test-ttl', type=int, help='Opt-in JWT lifetime for a disposable Qdrant fault test')
    p.add_argument('--run', help='Resume preparation of an existing multi-service Run')
    p = sub.add_parser('create-only'); p.add_argument('--context', required=True); p.add_argument('--run', required=True)
    p = sub.add_parser('start'); p.add_argument('--context', required=True); p.add_argument('--run', required=True); p.add_argument('--authorize-start', action='store_true')
    p = sub.add_parser('recover-postgres')
    for field in ('context', 'run', 'case', 'container'):
        p.add_argument('--' + field, required=True)
    recovery_commands = ('recover-postgres-run', 'enroll-postgres-recovery', 'review-postgres-recovery')
    for command in recovery_commands:
        p = sub.add_parser(command)
        for field in ('context', 'run', 'container', 'manifest-sha256', 'recovery-id', 'baseline-case'):
            p.add_argument('--' + field, required=True)
        if command == 'recover-postgres-run':
            p.add_argument('--authorize-clean-recovery', action='store_true')
    p = sub.add_parser('case')
    p.add_argument('--context', required=True)
    p.add_argument('--run', required=True)
    p.add_argument('--case', required=True)
    p.add_argument('--peer')
    p.add_argument('operation', choices=('provision', 'verify', 'revoke', 'rotate', 'cleanup', 'recover'))
    args = parser.parse_args()
    try:
        preflight_host()
        if args.action == 'check-state-root':
            with ExitStack() as stack:
                pin_state_root(stack, ManifestStore())
            print('STATE_ROOT_VERIFIED')
            return 0
        elif args.action == 'prepare':
            if args.service == 'all':
                from v3_multi_run import prepare_all, resume_prepare
                if args.run:
                    gate.require(args.qdrant_test_ttl is None, 'MULTI_RUN_PREPARATION_INPUTS_ALREADY_RECORDED')
                    result = resume_prepare(args.run, args.context, args.authorize_local_postgres)
                else:
                    result = prepare_all(args.context, args.authorize_local_postgres,
                                         qdrant_test_ttl=args.qdrant_test_ttl)
            else:
                gate.require(args.run is None, 'MULTI_RUN_REQUIRED')
                result = prepare(args.service, args.context, local_postgres=args.authorize_local_postgres,
                                 qdrant_test_ttl=args.qdrant_test_ttl)
        elif args.action == 'recover-postgres':
            from postgres_run_recovery import recover
            print(json.dumps(recover(args.run, args.case, args.container, args.context), sort_keys=True))
            return 0
        elif args.action in recovery_commands:
            from postgres_recovery import recover
            action = dict(zip(recovery_commands, ('recover', 'enroll', 'review')))[args.action]
            result = recover(args.run, args.context, args.container, args.manifest_sha256,
                             args.recovery_id, args.baseline_case,
                             clean=getattr(args, 'authorize_clean_recovery', False), action=action)
            print(json.dumps(result, sort_keys=True))
            return 0
        elif args.action == 'start':
            result = start_run(args.run, args.context, authorized=args.authorize_start)
            if result.get('service') == 'all':
                print(json.dumps(result, sort_keys=True))
                return 0
        else:
            from v3_multi_run import dispatch_cli
            result = dispatch_cli(args)
            if args.action == 'case' or result.get('service') == 'all':
                print(json.dumps(result, sort_keys=True))
                return 0
        print('RUN=' + result['run'] + ' STATE=' + result['state'])
        return 0
    except gate.Refused as exc:
        print('REFUSED: ' + error_code(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        print('REFUSED: lifecycle validation failed; inspect manifest before any further action', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
