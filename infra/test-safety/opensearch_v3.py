"""OpenSearch V3 TLS bootstrap and transport for an already attested container."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import subprocess
import time
import yaml

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import win32crypt

import gate
import run_inputs


SOURCE = gate.ROOT / 'infra/opensearch-test'
CA = '/usr/share/opensearch/config/ws01/public/ca.pem'
SECURITY_FILES = ('action_groups.yml', 'config.yml', 'internal_users.yml', 'nodes_dn.yml',
                  'roles.yml', 'roles_mapping.yml', 'tenants.yml', 'whitelist.yml')
SECURITY_INDEX = '.opendistro_security'
# The descriptor survives exec and stays held by securityadmin even if its Docker
# client disappears with the Windows host process.
BOOTSTRAP_LOCK = """
import fcntl, os, sys
fd = os.open('/dev/shm/ws01-security-bootstrap.lock', os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(73)
os.set_inheritable(fd, True)
os.execvp(sys.argv[1], sys.argv[1:])
"""
SHELL = r'''
set -eu
umask 077
d=$(mktemp -d /dev/shm/ws01-tls.XXXXXXXX)
trap 'rm -rf -- "$d"' EXIT
if [ "$1" != "anonymous" ]; then
  IFS= read -r line; printf '%s' "$line" | base64 -d > "$d/client.pem"
  IFS= read -r line; printf '%s' "$line" | base64 -d > "$d/client-key.pem"
fi
if [ "$1" = "bootstrap" ]; then
  shift
  code=$(curl --silent --show-error --noproxy '*' --max-time 12 --proto '=https' \
    --cacert /usr/share/opensearch/config/ws01/public/ca.pem --cert "$d/client.pem" --key "$d/client-key.pem" \
    --head -o /dev/null -w '%{http_code}' https://localhost:9200/.opendistro_security)
  [ "$code" = "404" ] || exit 74
  mkdir "$d/security"
  for name in "$@"; do
    IFS= read -r line; printf '%s' "$line" | base64 -d > "$d/security/$name"
  done
  JAVA_TOOL_OPTIONS='-XX:ActiveProcessorCount=2 -Xmx256m' /usr/share/opensearch/plugins/opensearch-security/tools/securityadmin.sh -h localhost -p 9200 -cn ws01-opensearch-test -ff -cacert /usr/share/opensearch/config/ws01/public/ca.pem -cert "$d/client.pem" -key "$d/client-key.pem" -cd "$d/security"
else
  mode=$1; shift
  if [ "$mode" = "client" ] || [ "$mode" = "inspect" ]; then
    set -- --cert "$d/client.pem" --key "$d/client-key.pem" "$@"
  fi
  curl --silent --show-error --noproxy '*' --max-time 12 --proto '=https' --cacert /usr/share/opensearch/config/ws01/public/ca.pem -w '\n%{http_code}' "$@"
fi
'''


def seal(run, data):
    return win32crypt.CryptProtectData(data, 'WS01 OpenSearch', run.encode('ascii'), None, None, 1)


def unseal(run, data):
    try:
        return win32crypt.CryptUnprotectData(data, run.encode('ascii'), None, None, 1)[1]
    except Exception:
        raise gate.Refused('OPENSEARCH_CREDENTIAL_UNSEAL_FAILED') from None


def mint(name, issuer=None, *, node=False):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'OmniCommerce-Test'),
                         x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject)
            .issuer_name(issuer[0].subject if issuer else subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5))
            .not_valid_after(now+timedelta(days=2 if issuer else 3))
            .add_extension(x509.BasicConstraints(ca=issuer is None, path_length=None), critical=True))
    if issuer:
        usages = [ExtendedKeyUsageOID.CLIENT_AUTH]
        if node:
            usages.append(ExtendedKeyUsageOID.SERVER_AUTH)
            cert = cert.add_extension(x509.SubjectAlternativeName(
                [x509.DNSName('opensearch'), x509.DNSName('localhost')]), critical=False)
        cert = cert.add_extension(x509.ExtendedKeyUsage(usages), critical=False)
    return (cert.sign(issuer[1] if issuer else key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()))


def material_paths(run):
    root = gate.ROOT / '.ws01-secrets' / run
    return dict(gate.opensearch_mounts(run), **{'admin.bundle': root / 'admin.bundle',
                **{name: SOURCE / 'security' / name for name in SECURITY_FILES}})


def prepare_bootstrap(run):
    root = gate.ROOT / '.ws01-secrets' / run
    gate.require(not os.path.lexists(root), 'OPENSEARCH_BOOTSTRAP_EXISTS')
    for directory in (root, root / 'node', root / 'public'):
        run_inputs.state_acl(directory, create=True)
    ca = mint('ws01-test-ca')
    issuer = (x509.load_pem_x509_certificate(ca[0]), serialization.load_pem_private_key(ca[1], None))
    node = mint('opensearch', issuer, node=True)
    admin = mint('ws01-admin', issuer)
    data = {root / 'node/node.pem': node[0], root / 'node/node-key.pem': node[1],
            root / 'public/ca.pem': ca[0],
            root / 'admin.bundle': seal(run, b'\n'.join(base64.b64encode(x) for x in (admin[0], admin[1], ca[1])))}
    for path, value in data.items():
        with path.open('xb') as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        run_inputs.state_acl(path.parent, path)
    return {name: fingerprint(path) for name, path in material_paths(run).items()}


def fingerprint(path):
    with run_inputs.guard(path) as identity:
        return [*identity, hashlib.sha256(path.read_bytes()).hexdigest()]


def bind_bootstrap(stack, backend, expected):
    paths = material_paths(backend.run)
    gate.require(set(expected) == set(paths), 'OPENSEARCH_BOOTSTRAP_UNBOUND')
    for name, path in paths.items():
        run_inputs.pin_parents(stack, path)
        if path.is_relative_to(gate.ROOT / '.ws01-secrets'):
            run_inputs.state_acl(path.parent, path)
        identity = stack.enter_context(run_inputs.guard(path))
        gate.require([*identity, hashlib.sha256(path.read_bytes()).hexdigest()] == expected[name],
                     'OPENSEARCH_BOOTSTRAP_CHANGED')
    backend.opensearch_files = expected


def admin_bundle(backend):
    paths = material_paths(backend.run)
    data = unseal(backend.run, paths['admin.bundle'].read_bytes())
    admin_cert, admin_key, ca_key = (base64.b64decode(x, validate=True) for x in data.splitlines())
    ca_cert = (gate.ROOT / '.ws01-secrets' / backend.run / 'public/ca.pem').read_bytes()
    return (admin_cert, admin_key), (x509.load_pem_x509_certificate(ca_cert),
                                    serialization.load_pem_private_key(ca_key, None))


class OpenSearchHTTP:
    def __init__(self, backend, container, admin):
        self.backend, self.container, self.admin = backend, container, admin

    def exec(self, mode, args, data, timeout):
        wrapper = ('python3', '-c', BOOTSTRAP_LOCK) if mode in ('bootstrap', 'inspect') else ()
        try:
            result = subprocess.run(self.backend.command(
                'exec', '-i', self.container, *wrapper, 'bash', '-c', SHELL, 'ws01', mode, *args),
                input=b'\n'.join(base64.b64encode(value) for value in data) + b'\n',
                capture_output=True, env=self.backend.process_env(), timeout=timeout)
        except subprocess.TimeoutExpired:
            raise gate.Refused('OPENSEARCH_TRANSPORT_TIMEOUT') from None
        if mode in ('bootstrap', 'inspect'):
            gate.require(result.returncode != 73, 'OPENSEARCH_SECURITY_IMPORT_ACTIVE')
            gate.require(result.returncode != 74, 'OPENSEARCH_SECURITY_INDEX_ALREADY_EXISTS')
        gate.require(result.returncode == 0, 'OPENSEARCH_TRANSPORT_FAILED')
        return result.stdout

    def request(self, method, path, body=None, *, client=None, statuses=(200,), parse=True, inspect=False):
        cert = self.admin if client is None else client
        args = ['--request', method, '--header', 'Content-Type: application/json',
                '--header', 'Accept: application/json']
        if body is not None:
            args += ['--data-binary', json.dumps(body, separators=(',', ':'))]
        raw = self.exec('inspect' if inspect else 'client' if cert else 'anonymous',
                        [*args, 'https://localhost:9200' + path], list(cert), 20)
        content, _, status = raw.rpartition(b'\n')
        gate.require(status.isdigit() and int(status) in statuses,
                     'OPENSEARCH_HTTP_' + (status.decode('ascii') if status.isdigit() else 'UNKNOWN'))
        if not parse or (int(status) in (401, 403, 404, 503) and not inspect):
            return int(status), None
        try:
            return int(status), json.loads(content) if content else None
        except ValueError:
            raise gate.Refused('OPENSEARCH_JSON_RESPONSE_INVALID') from None


def cluster_identity(http):
    _, result = http.request('GET', '/')
    gate.require(result['cluster_name'] == 'ws01-opensearch-test' and
                 result['version']['number'] == '2.11.1' and
                 re.fullmatch(r'[A-Za-z0-9_-]{22}', result['cluster_uuid']), 'OPENSEARCH_CLUSTER_UNKNOWN')
    return result['cluster_uuid']


def verify_security(backend, container):
    admin, _ = admin_bundle(backend)
    http = OpenSearchHTTP(backend, container, admin)
    _, identity = http.request('GET', '/_plugins/_security/whoami')
    gate.require(identity.get('is_admin') is True, 'OPENSEARCH_ADMIN_IDENTITY_INVALID')
    return cluster_identity(http)


def bootstrap_target(backend, container, *, wait=False):
    admin, _ = admin_bundle(backend)
    http = OpenSearchHTTP(backend, container, admin)
    deadline = time.monotonic() + 100
    while True:
        try:
            cluster = cluster_identity(http)
            break
        except gate.Refused as error:
            if not wait or str(error) not in ('OPENSEARCH_TRANSPORT_FAILED', 'OPENSEARCH_HTTP_503') or time.monotonic() >= deadline:
                raise
            time.sleep(2)
    _, identity = http.request('GET', '/_plugins/_security/whoami')
    gate.require(identity == {'dn': 'CN=ws01-admin,O=OmniCommerce-Test', 'is_admin': True,
                              'is_node_certificate_request': False}, 'OPENSEARCH_ADMIN_IDENTITY_INVALID')
    _, result = http.request('GET', '/_nodes/plugins?filter_path=nodes.*.plugins.name,nodes.*.plugins.version')
    nodes = result['nodes']
    gate.require(len(nodes) == 1 and
                 {'name': 'opensearch-security', 'version': '2.11.1.0'} in next(iter(nodes.values()))['plugins'],
                 'OPENSEARCH_SECURITY_PLUGIN_IDENTITY_CHANGED')
    return http, cluster


def security_inventory(http, config):
    status, result = http.request(
        'GET', '/' + SECURITY_INDEX + '/_search?size=9&track_total_hits=true',
        statuses=(200, 404), inspect=True)
    if status == 404:
        error = result.get('error', {})
        gate.require(error.get('type') == 'index_not_found_exception' and error.get('index') == SECURITY_INDEX,
                     'OPENSEARCH_SECURITY_ABSENCE_UNPROVEN')
        return None
    gate.require(result.get('timed_out') is False and result['_shards']['failed'] == 0 and
                 result['_shards']['successful'] == result['_shards']['total'],
                 'OPENSEARCH_SECURITY_INVENTORY_INCOMPLETE')
    hits = result['hits']
    rows = hits['hits']
    gate.require(hits['total'] == {'value': len(config), 'relation': 'eq'} and
                 len(rows) == len(config) and {row['_id'] for row in rows} == set(config),
                 'OPENSEARCH_SECURITY_CONFIG_PARTIAL_OR_EXTRA')
    for row in rows:
        kind = row['_id']
        source = row['_source']
        gate.require(row['_index'] == SECURITY_INDEX and set(source) == {kind} and
                     json.dumps(json.loads(base64.b64decode(source[kind], validate=True)), sort_keys=True) ==
                     json.dumps(config[kind], sort_keys=True),
                     'OPENSEARCH_SECURITY_CONFIG_MISMATCH')
    _, health = http.request('GET', '/_plugins/_security/health')
    gate.require(health.get('status') == 'UP', 'OPENSEARCH_SECURITY_PLUGIN_NOT_READY')
    return security_index_identity(http)


def security_index_identity(http):
    _, index = http.request('GET', '/' + SECURITY_INDEX + '?flat_settings=true', inspect=True)
    uuid = index[SECURITY_INDEX]['settings']['index.uuid']
    gate.require(set(index) == {SECURITY_INDEX} and re.fullmatch(r'[A-Za-z0-9_-]{22}', uuid) and
                 not index[SECURITY_INDEX]['aliases'], 'OPENSEARCH_SECURITY_INDEX_IDENTITY_CHANGED')
    return uuid


def initialize_security(backend, http, *, expected_index=None):
    files = [material_paths(backend.run)[name].read_bytes() for name in SECURITY_FILES]
    documents = [yaml.safe_load(file) for file in files]
    config = {document['_meta']['type']: document for document in documents}
    index = security_inventory(http, config)
    if expected_index is not None:
        gate.require(index == expected_index, 'OPENSEARCH_SECURITY_INDEX_IDENTITY_CHANGED')
        return index
    if index is None:
        http.exec('bootstrap', list(SECURITY_FILES), [*http.admin, *files], 110)
        index = security_inventory(http, config)
        gate.require(index is not None, 'OPENSEARCH_SECURITY_IMPORT_UNVERIFIED')
    return index
