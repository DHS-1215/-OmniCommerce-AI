"""OpenSearch V3 TLS bootstrap and transport for an already attested container."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import subprocess
import time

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
  mkdir "$d/security"
  for name in "$@"; do
    IFS= read -r line; printf '%s' "$line" | base64 -d > "$d/security/$name"
  done
  JAVA_TOOL_OPTIONS='-XX:ActiveProcessorCount=2 -Xmx256m' /usr/share/opensearch/plugins/opensearch-security/tools/securityadmin.sh -h localhost -p 9200 -cn ws01-opensearch-test -ff -cacert /usr/share/opensearch/config/ws01/public/ca.pem -cert "$d/client.pem" -key "$d/client-key.pem" -cd "$d/security"
else
  mode=$1; shift
  if [ "$mode" = "client" ]; then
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
        try:
            result = subprocess.run(self.backend.command(
                'exec', '-i', self.container, 'bash', '-c', SHELL, 'ws01', mode, *args),
                input=b'\n'.join(base64.b64encode(value) for value in data) + b'\n',
                capture_output=True, env=self.backend.process_env(), timeout=timeout)
        except subprocess.TimeoutExpired:
            raise gate.Refused('OPENSEARCH_TRANSPORT_TIMEOUT') from None
        gate.require(result.returncode == 0, 'OPENSEARCH_TRANSPORT_FAILED')
        return result.stdout

    def request(self, method, path, body=None, *, client=None, statuses=(200,), parse=True):
        cert = self.admin if client is None else client
        args = ['--request', method, '--header', 'Content-Type: application/json',
                '--header', 'Accept: application/json']
        if body is not None:
            args += ['--data-binary', json.dumps(body, separators=(',', ':'))]
        raw = self.exec('client' if cert else 'anonymous',
                        [*args, 'https://localhost:9200' + path], list(cert), 20)
        content, _, status = raw.rpartition(b'\n')
        gate.require(status.isdigit() and int(status) in statuses,
                     'OPENSEARCH_HTTP_' + (status.decode('ascii') if status.isdigit() else 'UNKNOWN'))
        if not parse or int(status) in (401, 403, 404, 503):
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


def initialize_security(backend, container):
    admin, _ = admin_bundle(backend)
    http = OpenSearchHTTP(backend, container, admin)
    deadline = time.monotonic() + 100
    while True:
        try:
            status, _ = http.request('GET', '/', statuses=(200, 503), parse=False)
            break
        except gate.Refused as error:
            if str(error) != 'OPENSEARCH_TRANSPORT_FAILED' or time.monotonic() >= deadline:
                raise
            time.sleep(2)
    # Run bootstrap only from STARTING on a freshly created, verified volume.
    # The plugin refuses bootstrap if TLS/cluster identity changes.
    gate.require(status in (200, 503), 'OPENSEARCH_BOOTSTRAP_TARGET_INVALID')
    if status == 200:
        found, _ = http.request('GET', '/.opendistro_security', statuses=(200, 404, 503), parse=False)
        gate.require(found != 200, 'OPENSEARCH_SECURITY_INDEX_ALREADY_EXISTS')
    http.exec('bootstrap', list(SECURITY_FILES),
              [*admin, *(material_paths(backend.run)[name].read_bytes() for name in SECURITY_FILES)], 110)
    _, identity = http.request('GET', '/_plugins/_security/whoami')
    gate.require(identity.get('is_admin') is True, 'OPENSEARCH_ADMIN_IDENTITY_INVALID')
    return cluster_identity(http)
