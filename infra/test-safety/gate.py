"""Read-only run planning and Docker metadata guard for four test stores.

This tool does not create or start resources. A caller must refuse to start or
use a target unless fresh-name checks and the appropriate verify pass in the
same controlled lifecycle. Metadata alone cannot attest credentials or data.
"""
import argparse
from decimal import Decimal
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SERVICES = {
    "postgres": ("postgres:16-alpine", "test_postgres_data", "/var/lib/postgresql/data"),
    "redis": ("redis:7-alpine", "test_redis_data", "/data"),
    "qdrant": ("qdrant/qdrant:v1.12.6", "test_qdrant_data", "/qdrant/storage"),
    "opensearch": ("opensearchproject/opensearch:2.11.1", "test_opensearch_data", "/usr/share/opensearch/data"),
    "minio": ("minio/minio:RELEASE.2025-01-20T14-49-07Z", "test_minio_data", "/data"),
}
RUN = re.compile(r"ws01st[0-9a-f]{24}\Z")
REDIS_LEGACY_COMMAND = ['redis-server', '--aclfile', '/run/ws01/redis/users.acl']
REDIS_DURABLE_COMMAND = [*REDIS_LEGACY_COMMAND, '--appendonly', 'yes', '--appendfsync', 'always']


def opensearch_mounts(run):
    config = '/usr/share/opensearch/config/'
    source = ROOT / '.ws01-secrets' / run
    return {config + 'opensearch.yml': ROOT / 'infra/opensearch-test/opensearch.yml',
            config + 'ws01/node/node.pem': source / 'node/node.pem',
            config + 'ws01/node/node-key.pem': source / 'node/node-key.pem',
            config + 'ws01/public/ca.pem': source / 'public/ca.pem'}


class Refused(Exception):
    pass


def require(condition, code):
    if not condition:
        raise Refused(code)


def docker(*args):
    try:
        result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused("DOCKER_QUERY_FAILED") from exc
    require(result.returncode == 0, "DOCKER_QUERY_FAILED")
    return result.stdout.strip()


def lines(*args):
    return [x for x in docker(*args).splitlines() if x]


def verify_fresh(run):
    require(bool(RUN.fullmatch(run)), "RUN_ID_INVALID")
    require(not lines("ps", "-aq", "--filter", f"label=com.docker.compose.project={run}"), "PROJECT_CONTAINERS_EXIST")
    require(not lines("network", "ls", "-q", "--filter", f"label=com.docker.compose.project={run}"), "PROJECT_NETWORK_EXISTS")
    require(not lines("volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={run}"), "PROJECT_VOLUME_EXISTS")
    names = lines("ps", "-a", "--format", "{{.Names}}")
    networks = lines("network", "ls", "--format", "{{.Name}}")
    volumes = lines("volume", "ls", "--format", "{{.Name}}")
    require(not any(n.startswith(run + "-") or n.startswith(run + "_") for n in names), "CONTAINER_NAME_EXISTS")
    require(run + "_test_data" not in networks, "NETWORK_NAME_EXISTS")
    require(not any(run + "_" + logical in volumes for _, logical, _ in SERVICES.values()), "VOLUME_NAME_EXISTS")
    require(not (ROOT / ".ws01-secrets" / run).exists(), "SECRET_DIRECTORY_EXISTS")


def verify_compose_config(run):
    # Only inert interpolation values are supplied. Never read the developer's
    # .env, propagate WS01 secrets, or print expanded Compose configuration.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("COMPOSE_", "WS01_"))}
    env.update({
        "COMPOSE_DISABLE_ENV_FILE": "1", "WS01_TEST_RUN_ID": run,
        "WS01_OPENSEARCH_RUN_ID": "ws01os000000000000",
        "WS01_TEST_POSTGRES_USER": "unused", "WS01_TEST_POSTGRES_PASSWORD": "unused",
        "WS01_TEST_QDRANT_API_KEY": "unused", "WS01_TEST_MINIO_ROOT_USER": "unused",
        "WS01_TEST_MINIO_ROOT_PASSWORD": "unused",
    })
    try:
        result = subprocess.run([
            "docker", "compose", "--env-file", str(ROOT / "docker-compose.test.env.example"),
            "-f", str(ROOT / "docker-compose.test.yml"), "-p", run, "config", "--quiet",
        ], cwd=ROOT, env=env, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused("COMPOSE_CONFIG_QUERY_FAILED") from exc
    require(result.returncode == 0, "COMPOSE_CONFIG_INVALID")


def same_path(actual, expected, *, engine_source=False):
    try:
        expected = Path(expected)
        expected.relative_to(ROOT)
        if not isinstance(actual, str) or expected.drive.lower() != 'd:':
            return False
        prefix = '/run/desktop/mnt/host/d/'
        if actual.startswith(prefix):
            parts = actual[len(prefix):].split('/')
            if any(not p or p in ('.', '..') or '\\' in p or ':' in p for p in parts):
                return False
            candidate = Path('D:/').joinpath(*parts)
        elif not engine_source:
            # The explicit Windows path is also used by Compose config.
            # Linux Engine paths other than the observed Desktop prefix fail.
            if not re.match(r'^[dD]:[\\/]', actual):
                return False
            if any(p in ('.', '..') for p in re.split(r'[\\/]', actual)):
                return False
            candidate = Path(actual)
        else:
            return False
        if os.path.normcase(os.path.abspath(candidate)) != os.path.normcase(os.path.abspath(expected)):
            return False
        current = Path(expected.anchor)
        for part in expected.parts[1:]:
            current = current / part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
                return False
        return expected.is_file() and os.path.samefile(candidate, expected)
    except (OSError, ValueError, TypeError):
        return False


def validate_network(run, container, network):
    netname = run + '_test_data'
    require(container.get('mode') == netname, 'NETWORK_OR_PRIVILEGE_INVALID')
    attached = container.get('networks')
    require(isinstance(attached, dict) and set(attached) == {netname}, 'NETWORK_ATTACHMENT_MISMATCH')
    require(isinstance(network, dict) and
            (network.get('name'), network.get('project'), network.get('logical'), network.get('internal'), network.get('driver')) ==
            (netname, run, 'test_data', True, 'bridge'), 'NETWORK_IDENTITY_MISMATCH')
    network_id = network.get('id')
    require(isinstance(network_id, str) and re.fullmatch(r'[0-9a-f]{64}', network_id) is not None, 'NETWORK_ID_UNKNOWN')
    cid = container.get('id')
    require(isinstance(cid, str) and re.fullmatch(r'[0-9a-f]{64}', cid) is not None, 'CONTAINER_ID_INVALID')
    endpoint = attached[netname]
    members = network.get('containers')
    require(isinstance(endpoint, dict) and isinstance(members, dict), 'NETWORK_METADATA_UNKNOWN')
    if container.get('state') == 'created':
        require(endpoint.get('NetworkID') == '' and endpoint.get('EndpointID') == '' and members == {}, 'CREATED_NETWORK_NOT_PENDING')
        return 'NETWORK_CONFIGURED_PENDING_START'
    require(container.get('state') == 'running', 'CONTAINER_STATE_INVALID')
    require(endpoint.get('NetworkID') == network_id, 'NETWORK_ID_MISMATCH')
    endpoint_id = endpoint.get('EndpointID')
    require(isinstance(endpoint_id, str) and bool(endpoint_id), 'ENDPOINT_ID_UNKNOWN')
    require(cid in members and isinstance(members[cid], dict), 'NETWORK_CONTAINER_MISSING')
    require(members[cid].get('EndpointID') == endpoint_id, 'NETWORK_ENDPOINT_MISMATCH')
    return 'NETWORK_CONNECTED'


def validate(run, service, container, image_id, network, volume, *, desktop_postgres=False):
    require(bool(RUN.fullmatch(run)) and service in SERVICES, "TARGET_NOT_APPROVED")
    image, logical, destination = SERVICES[service]
    volname, netname = f"{run}_{logical}", f"{run}_test_data"
    require(container.get("project") == run and container.get("service") == service, "CONTAINER_IDENTITY_MISMATCH")
    require(container.get("state") in ("created", "running"), "CONTAINER_STATE_INVALID")
    require(type(container.get('running')) is bool and
            container['running'] == (container['state'] == 'running'), 'CONTAINER_RUNNING_STATE_UNKNOWN')
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", str(image_id)) is not None and container.get("image") == image_id, "IMAGE_MISMATCH")
    require(container.get("privileged") is False and container.get("mode") == netname, "NETWORK_OR_PRIVILEGE_INVALID")
    require(container.get("host_ports") in (None, {}), "HOST_PORT_PUBLISHED")
    actual_ports = container.get("ports")
    require(isinstance(actual_ports, dict) and all(v in (None, []) for v in actual_ports.values()), "HOST_PORT_UNKNOWN_OR_PUBLISHED")
    network_phase = validate_network(run, container, network)
    require((volume.get("name"), volume.get("project"), volume.get("logical"), volume.get("driver")) == (volname, run, logical, "local"), "VOLUME_IDENTITY_MISMATCH")
    mounts = container.get("mounts")
    require(isinstance(mounts, list), "MOUNTS_UNKNOWN")
    expected = {destination}
    if service == "postgres":
        expected.add("/run/ws01/postgres/bootstrap.password")
    if service == "redis":
        expected |= {"/run/ws01/redis/users.acl", "/run/ws01/redis/health.password"}
    if service == 'opensearch':
        expected |= set(opensearch_mounts(run))
    require(len(mounts) == len(expected) and {m.get("Destination") for m in mounts} == expected, "MOUNT_SET_MISMATCH")
    for m in mounts:
        dest = m.get("Destination")
        if dest == destination:
            require(m.get("Type") == "volume" and m.get("Name") == volname and m.get("RW") is True, "DATA_VOLUME_MISMATCH")
        else:
            path = (opensearch_mounts(run)[dest] if service == 'opensearch' else
                    ROOT / ".ws01-secrets" / run / service / Path(dest).name)
            require(m.get("Type") == "bind" and m.get("RW") is False and
                    same_path(m.get("Source"), path, engine_source=(
                        service != 'opensearch' and not (service == 'postgres' and desktop_postgres))),
                    "SECRET_MOUNT_MISMATCH")
    return network_phase


RUNTIME_CONFIG_FIELDS = frozenset({
    'Image', 'Cmd', 'Entrypoint', 'Env', 'Healthcheck', 'User', 'WorkingDir',
    'CapAdd', 'CapDrop', 'Privileged', 'RestartPolicy', 'NetworkMode',
    'PortBindings', 'Mounts', 'ReadonlyRootfs', 'SecurityOpt',
})


def _runtime_env(values):
    """Parse a complete environment in memory without exposing its values."""
    require(isinstance(values, list), 'RUNTIME_ENV_UNKNOWN')
    result = {}
    for entry in values:
        require(isinstance(entry, str) and '=' in entry, 'RUNTIME_ENV_UNKNOWN')
        key, value = entry.split('=', 1)
        require(bool(key) and key not in result and '\0' not in entry, 'RUNTIME_ENV_UNKNOWN')
        result[key] = value
    return result


def _runtime_mounts(mounts):
    """Keep duplicate mounts and every identity field while ignoring ordering."""
    require(isinstance(mounts, list), 'RUNTIME_MOUNTS_UNKNOWN')
    required = {'Type', 'Source', 'Destination', 'Mode', 'RW', 'Propagation'}
    allowed = required | {'Name', 'Driver'}
    out = []
    for mount in mounts:
        require(isinstance(mount, dict) and required <= mount.keys() and mount.keys() <= allowed,
                'RUNTIME_MOUNTS_UNKNOWN')
        require(mount['Type'] in ('bind', 'volume') and type(mount['RW']) is bool and
                all(isinstance(mount[k], str) for k in ('Source', 'Destination', 'Mode', 'Propagation')) and
                bool(mount['Source']) and bool(mount['Destination']), 'RUNTIME_MOUNTS_UNKNOWN')
        for name in ('Name', 'Driver'):
            require(name not in mount or isinstance(mount[name], str), 'RUNTIME_MOUNTS_UNKNOWN')
        if mount['Type'] == 'volume':
            require(bool(mount.get('Name')) and bool(mount.get('Driver')), 'RUNTIME_MOUNTS_UNKNOWN')
        out.append(json.dumps(mount, sort_keys=True, separators=(',', ':'), ensure_ascii=True))
    return sorted(out)


def _runtime_same(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_runtime_same(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_runtime_same(a, b) for a, b in zip(left, right))
    return left == right


def validate_runtime_config(expected, observed):
    """Compare complete in-memory contracts without disclosing values."""
    require(isinstance(expected, dict) and isinstance(observed, dict) and
            set(expected) == RUNTIME_CONFIG_FIELDS and set(observed) == RUNTIME_CONFIG_FIELDS,
            'RUNTIME_CONFIG_UNKNOWN')
    for cfg in (expected, observed):
        require(isinstance(cfg['Image'], str) and re.fullmatch(r'sha256:[0-9a-f]{64}', cfg['Image']) is not None,
                'RUNTIME_CONFIG_UNKNOWN')
        for key in ('Cmd', 'Entrypoint', 'CapAdd', 'CapDrop', 'SecurityOpt'):
            value = cfg[key]
            require(value is None or (isinstance(value, list) and all(isinstance(x, str) for x in value)),
                    'RUNTIME_CONFIG_UNKNOWN')
        for key in ('User', 'WorkingDir', 'NetworkMode'):
            require(isinstance(cfg[key], str), 'RUNTIME_CONFIG_UNKNOWN')
        for key in ('Privileged', 'ReadonlyRootfs'):
            require(type(cfg[key]) is bool, 'RUNTIME_CONFIG_UNKNOWN')
        restart = cfg['RestartPolicy']
        require(isinstance(restart, dict) and set(restart) == {'Name', 'MaximumRetryCount'} and
                isinstance(restart['Name'], str) and type(restart['MaximumRetryCount']) is int,
                'RUNTIME_CONFIG_UNKNOWN')
        require(isinstance(cfg['PortBindings'], dict), 'RUNTIME_CONFIG_UNKNOWN')
        for port, bindings in cfg['PortBindings'].items():
            require(isinstance(port, str) and isinstance(bindings, list), 'RUNTIME_CONFIG_UNKNOWN')
            for binding in bindings:
                require(isinstance(binding, dict) and set(binding) == {'HostIp', 'HostPort'} and
                        all(isinstance(v, str) for v in binding.values()), 'RUNTIME_CONFIG_UNKNOWN')
        health = cfg['Healthcheck']
        require(health is None or (isinstance(health, dict) and
                set(health) <= {'Test', 'Interval', 'Timeout', 'StartPeriod', 'StartInterval', 'Retries'} and
                {'Test', 'Interval', 'Timeout', 'StartPeriod', 'Retries'} <= set(health) and
                isinstance(health['Test'], list) and
                all(isinstance(x, str) for x in health['Test']) and
                all(type(v) is int for k, v in health.items() if k != 'Test')), 'RUNTIME_CONFIG_UNKNOWN')
    left_env, right_env = _runtime_env(expected['Env']), _runtime_env(observed['Env'])
    require(left_env.keys() == right_env.keys(), 'RUNTIME_ENV_MISMATCH')
    for key in left_env:
        if not hmac.compare_digest(left_env[key].encode('utf-8'), right_env[key].encode('utf-8')):
            safe = key if re.fullmatch('[A-Z_][A-Z0-9_]{0,48}', key) else 'REDACTED'
            raise Refused('RUNTIME_ENV_MISMATCH_' + safe)
    require(_runtime_mounts(expected['Mounts']) == _runtime_mounts(observed['Mounts']), 'RUNTIME_MOUNTS_MISMATCH')
    for key in RUNTIME_CONFIG_FIELDS - {'Env', 'Mounts'}:
        require(_runtime_same(expected[key], observed[key]), 'RUNTIME_CONFIG_MISMATCH_' + key.upper())


# Only these fields cross the inspect adapter boundary. Unknown projected keys
# are refused. Engine metadata unrelated to the contract is never requested.
IMAGE_DEFAULTS = ('Cmd', 'Entrypoint', 'Env', 'Healthcheck', 'User', 'WorkingDir')
HOST_FIELDS = ('CapAdd', 'CapDrop', 'Privileged', 'RestartPolicy', 'NetworkMode',
               'PortBindings', 'ReadonlyRootfs', 'SecurityOpt')
HEALTH_KEYS = {'interval': 'Interval', 'timeout': 'Timeout', 'start_period': 'StartPeriod',
               'start_interval': 'StartInterval', 'retries': 'Retries'}


def projection(fields):
    def expression(field):
        return '(index .Config "Healthcheck")' if field == 'Config.Healthcheck' else '.' + field
    return '{' + ','.join(json.dumps(k) + ':{{json ' + expression(v) + '}}'
                          for k, v in fields.items()) + '}'


IMAGE_FORMAT = projection({'Image': 'Id', 'Defaults': 'Config'})


def image_defaults(raw):
    # OCI image config omits unset optional fields. Only the explicit image
    # defaults below participate; reject unclassified keys on this boundary.
    require(isinstance(raw, dict) and set(raw) == {'Image', 'Defaults'}, 'RUNTIME_IMAGE_UNKNOWN')
    cfg = raw['Defaults']
    metadata = {'Hostname', 'Domainname', 'AttachStdin', 'AttachStdout', 'AttachStderr', 'ExposedPorts',
                'Tty', 'OpenStdin', 'StdinOnce', 'ArgsEscaped', 'Image', 'Volumes', 'Labels', 'OnBuild',
                'StopSignal', 'StopTimeout', 'Shell', 'NetworkDisabled', 'MacAddress'}
    require(isinstance(cfg, dict) and {'Cmd', 'Env'} <= set(cfg)
            and set(cfg) <= set(IMAGE_DEFAULTS) | metadata, 'RUNTIME_IMAGE_UNKNOWN')
    return dict(Image=raw['Image'], **{k: cfg.get(k, '' if k in ('User', 'WorkingDir') else None)
                                      for k in IMAGE_DEFAULTS})


def compose_value(value):
    # Compose 5.1.1 config escapes each dollar once after JSON serialization.
    if isinstance(value, str):
        require('$' not in value.replace('$$', ''), 'COMPOSE_ESCAPE_UNKNOWN')
        return value.replace('$$', '$')
    if isinstance(value, list):
        return [compose_value(v) for v in value]
    if isinstance(value, dict):
        return {k: compose_value(v) for k, v in value.items()}
    return value


RUNTIME_FORMAT = projection({'Id': 'Id', 'Image': 'Image', 'ImageRef': 'Config.Image',
                             'Mounts': 'Mounts', **{k: 'Config.' + k for k in IMAGE_DEFAULTS},
                             **{k: 'HostConfig.' + k for k in HOST_FIELDS}})


def duration_ns(value):
    # Compose config renders Go durations. Reject non-integral ns and overflow.
    require(isinstance(value, str) and value, 'HEALTH_DURATION_UNKNOWN')
    scales = {'h': 3600000000000, 'm': 60000000000, 's': 1000000000, 'ms': 1000000,
              'us': 1000, 'µs': 1000, 'μs': 1000, 'ns': 1}
    total = Decimal(0)
    while value:
        match = re.match(r'([0-9]{1,18}(?:[.][0-9]{1,9})?)(ms|us|µs|μs|ns|h|m|s)', value)
        require(match is not None, 'HEALTH_DURATION_UNKNOWN')
        total += Decimal(match[1]) * scales[match[2]]
        value = value[match.end():]
    require(total == int(total) and 0 <= total < 2**63, 'HEALTH_DURATION_UNKNOWN')
    return int(total)


def engine_health(value):
    if value is None:
        return None
    require(isinstance(value, dict) and set(value) <= {'Test', *HEALTH_KEYS.values()},
            'HEALTH_CONFIG_UNKNOWN')
    test = value.get('Test')
    require(isinstance(test, list) and test and all(isinstance(x, str) for x in test)
            and (test == ['NONE'] or (test[0] in ('CMD', 'CMD-SHELL') and len(test) > 1)),
            'HEALTH_CONFIG_UNKNOWN')
    result = {'Test': test}
    for key in HEALTH_KEYS.values():
        number = value.get(key, 0)  # Engine omits zero-valued timing fields.
        require(type(number) is int and number >= 0, 'HEALTH_CONFIG_UNKNOWN')
        result[key] = number
    return result


def effective_health(image, override):
    base = engine_health(image)
    if override is None:
        return base
    require(isinstance(override, dict) and set(override) <= {'test', 'disable', *HEALTH_KEYS}
            and type(override.get('disable', False)) is bool, 'HEALTH_CONFIG_UNKNOWN')
    result = dict(base or {})
    if override.get('disable'):
        require('test' not in override, 'HEALTH_CONFIG_UNKNOWN')
        result['Test'] = ['NONE']
    elif 'test' in override:
        test = override['test']
        require(isinstance(test, (str, list)) and bool(test), 'HEALTH_CONFIG_UNKNOWN')
        result['Test'] = ['CMD-SHELL', test] if isinstance(test, str) else test
    for key, field in HEALTH_KEYS.items():
        if key in override:
            number = override[key] if key == 'retries' else duration_ns(override[key])
            require(type(number) is int and number >= 0, 'HEALTH_CONFIG_UNKNOWN')
            if number:
                result[field] = number
    return engine_health(result)


def argv(value):
    require(value is None or (isinstance(value, list) and all(isinstance(x, str) for x in value)),
            'RUNTIME_ARGV_UNKNOWN')
    return value or None


def effective_config(item, image, image_id, run, service):
    """Input is the already approved, expanded V3 service. No new overrides are authorized."""
    require(isinstance(image, dict) and set(image) == {'Image', *IMAGE_DEFAULTS}
            and image['Image'] == image_id and re.fullmatch(r'sha256:[0-9a-f]{64}', image_id),
            'RUNTIME_IMAGE_UNKNOWN')
    require(set(item) <= {'image', 'command', 'entrypoint', 'environment', 'networks', 'volumes', 'healthcheck'}
            and item['image'] == SERVICES[service][0], 'RUNTIME_SERVICE_UNKNOWN')
    item = compose_value(item)
    # Compose null inherits. Explicit entrypoint clears the image command.
    # Ambiguous empty overrides are outside the approved services and fail closed.
    entry = item.get('entrypoint')
    command = item.get('command')
    require(entry != [] and command != [], 'RUNTIME_EMPTY_OVERRIDE_UNKNOWN')
    cmd = argv(command if command is not None else (image['Cmd'] if entry is None else None))
    entry = argv(image['Entrypoint'] if entry is None else entry)
    require(bool(cmd or entry) and all(isinstance(image[k], str) for k in ('User', 'WorkingDir')),
            'RUNTIME_IMAGE_UNKNOWN')
    env = _runtime_env([] if image['Env'] is None else image['Env'])
    overrides = item.get('environment', {})
    require(isinstance(overrides, dict) and all(isinstance(k, str) and isinstance(v, str)
            for k, v in overrides.items()), 'RUNTIME_ENV_UNKNOWN')
    env.update(overrides)
    mounts = []
    for m in item['volumes']:
        # Inspect Mounts cannot prove a non-default subpath or copy policy.
        require(m.get('volume') in (None, {}) and
                m.get('bind') in (None, {}, {'create_host_path': True}, {'create_host_path': False}),
                'RUNTIME_MOUNT_OPTIONS_UNKNOWN')
        if m['type'] == 'volume':
            mounts.append(dict(Type='volume', Name=run + '_' + SERVICES[service][1], Driver='local',
                               Source=run + '_' + SERVICES[service][1], Destination=m['target'],
                               Mode='rw', RW=True, Propagation=''))
        else:
            require(m['type'] == 'bind' and m.get('read_only') is True, 'RUNTIME_MOUNTS_UNKNOWN')
            mounts.append(dict(Type='bind', Source=m['source'], Destination=m['target'],
                               Mode='ro', RW=False, Propagation='rprivate'))
    return dict(Image=image_id, Cmd=cmd, Entrypoint=entry, Env=[k + '=' + v for k, v in env.items()],
                Healthcheck=effective_health(image['Healthcheck'], item.get('healthcheck')),
                User=image['User'], WorkingDir=image['WorkingDir'], CapAdd=[], CapDrop=[], Privileged=False,
                RestartPolicy={'Name': 'no', 'MaximumRetryCount': 0}, NetworkMode=run + '_test_data',
                PortBindings={}, Mounts=mounts, ReadonlyRootfs=False, SecurityOpt=[])


def observed_config(raw, cid, ref, expected, volume_path, registered_mounts, *, desktop_postgres=False):
    require(isinstance(raw, dict) and set(raw) == RUNTIME_CONFIG_FIELDS | {'Id', 'ImageRef'},
            'RUNTIME_CONFIG_UNKNOWN')
    result = dict(raw)
    require(result.pop('Id') == cid and result.pop('ImageRef') == ref, 'RUNTIME_TARGET_MISMATCH')
    require(_runtime_mounts(raw['Mounts']) == _runtime_mounts(registered_mounts), 'RUNTIME_MOUNTS_MISMATCH')
    result['Mounts'] = []
    targets = {m['Destination']: m for m in expected['Mounts']}
    for original in raw['Mounts']:
        m = dict(original)
        wanted = targets.get(m['Destination'])
        require(wanted and m['Type'] == wanted['Type'], 'RUNTIME_MOUNTS_MISMATCH')
        if m['Type'] == 'volume':
            require(isinstance(volume_path, str) and volume_path.startswith('/') and
                    m['Source'] == volume_path, 'RUNTIME_VOLUME_SOURCE_MISMATCH')
            m['Source'] = m['Name']
            if m['Mode'] == '':
                m['Mode'] = 'rw'
        else:
            require(same_path(m['Source'], Path(wanted['Source']),
                              engine_source=(ref != SERVICES['opensearch'][0] and not (
                                  ref == SERVICES['postgres'][0] and desktop_postgres))),
                    'RUNTIME_BIND_SOURCE_MISMATCH')
            m['Source'] = wanted['Source']
        result['Mounts'].append(m)
    for key in ('CapAdd', 'CapDrop', 'SecurityOpt', 'Env'):
        if result[key] is None:
            result[key] = []
    for key in ('Cmd', 'Entrypoint'):
        result[key] = argv(result[key])
    if result['PortBindings'] is None:
        result['PortBindings'] = {}
    if result['RestartPolicy'] == {'Name': '', 'MaximumRetryCount': 0}:
        require(type(result['RestartPolicy']['MaximumRetryCount']) is int, 'RUNTIME_CONFIG_UNKNOWN')
        result['RestartPolicy'] = {'Name': 'no', 'MaximumRetryCount': 0}
    result['Healthcheck'] = engine_health(result['Healthcheck'])
    return result


CONTAINER_FORMAT = ('{"id":{{json .Id}},"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
    '"service":{{json (index .Config.Labels "com.docker.compose.service")}},"state":{{json .State.Status}},"running":{{json .State.Running}},'
    '"image":{{json .Image}},"mode":{{json .HostConfig.NetworkMode}},"privileged":{{json .HostConfig.Privileged}},'
    '"host_ports":{{json .HostConfig.PortBindings}},"ports":{{json .NetworkSettings.Ports}},'
    '"networks":{{json .NetworkSettings.Networks}},"mounts":{{json .Mounts}}}')
NETWORK_FORMAT = ('{"id":{{json .Id}},"name":{{json .Name}},"project":{{json (index .Labels "com.docker.compose.project")}},'
    '"logical":{{json (index .Labels "com.docker.compose.network")}},"internal":{{json .Internal}},'
    '"driver":{{json .Driver}},"containers":{{json .Containers}}}')
VOLUME_FORMAT = ('{"name":{{json .Name}},"project":{{json (index .Labels "com.docker.compose.project")}},'
    '"logical":{{json (index .Labels "com.docker.compose.volume")}},"driver":{{json .Driver}}}')


def inspect(run, service):
    require(bool(RUN.fullmatch(run)) and service in SERVICES, "TARGET_NOT_APPROVED")
    image, logical, _ = SERVICES[service]
    ids = lines("ps", "-aq", "--no-trunc", "--filter", f"label=com.docker.compose.project={run}", "--filter", f"label=com.docker.compose.service={service}")
    require(len(ids) == 1 and re.fullmatch(r"[0-9a-f]{64}", ids[0]) is not None, "TARGET_CONTAINER_NOT_UNIQUE")
    try:
        container = json.loads(docker("inspect", "--type", "container", "--format", CONTAINER_FORMAT, ids[0]))
        network = json.loads(docker("network", "inspect", "--format", NETWORK_FORMAT, run + "_test_data"))
        volume = json.loads(docker("volume", "inspect", "--format", VOLUME_FORMAT, run + "_" + logical))
    except (ValueError, TypeError) as exc:
        raise Refused("METADATA_INVALID") from exc
    require(container.get("id") == ids[0], "CONTAINER_ID_MISMATCH")
    validate(run, service, container, docker("image", "inspect", "--format", "{{.Id}}", image), network, volume)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("prepare")
    check = sub.add_parser("verify")
    check.add_argument("run")
    check.add_argument("service", choices=sorted(SERVICES))
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            run = "ws01st" + secrets.token_hex(12)
            verify_fresh(run)
            verify_compose_config(run)
            print("RUN_ID=" + run)
            print("PROJECT=" + run)
            print("COMPOSE_FILE=" + str(ROOT / "docker-compose.test.yml"))
            print("ENV_FILE=" + str(ROOT / "docker-compose.test.env.example"))
            print("FRESH_CHECK_OK; NO RESOURCES CREATED; NOT AUTHORIZED TO START")
        else:
            inspect(args.run, args.service)
            print("METADATA_OK; CREDENTIAL_AND_RESOURCE_CONTENT_CHECKS_NOT_ATTESTED; START_REFUSED")
            # Metadata is a prerequisite, not permission to access the store.
            return 2
        return 0
    except Refused as exc:
        print("REFUSED: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
