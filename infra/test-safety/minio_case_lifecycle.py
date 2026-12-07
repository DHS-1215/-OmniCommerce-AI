"""MinIO Case operations with the V3 Run lock and Docker identity already held."""
import json
import os
import re
import secrets
import subprocess

import gate
import run_inputs
from opensearch_v3 import seal, unseal
from v3_case import publish, read


HEX = re.compile(r'[0-9a-f]{32}')
STATES = ('CREATING', 'CONFIGURING', 'BINDING', 'ISSUING', 'ACTIVATING',
          'READY', 'REVOKING', 'REVOKED', 'CLEANING', 'CLEANED')
SCRIPT = r'''
set -eu
umask 077
d=$(mktemp -d /dev/shm/ws01-mc.XXXXXXXX)
trap 'rm -rf -- "$d"' EXIT
unset MINIO_ROOT_USER MINIO_ROOT_PASSWORD MINIO_ACCESS_KEY MINIO_SECRET_KEY MC_HOST_local
IFS= read -r config
printf '%s' "$config" > "$d/config.json"
export MC_CONFIG_DIR="$d"
mode=$1; shift
case "$mode" in
  policy)
    cat > "$d/policy.json"
    mc --json "$@" "$d/policy.json"
    ;;
  raw)
    mc "$@"
    ;;
  json)
    mc --json "$@"
    ;;
  *) exit 2 ;;
esac
'''


def prepare_bootstrap(store, run):
    path = store.root / (run + '.minio.root')
    gate.require(not os.path.lexists(path), 'MINIO_BOOTSTRAP_EXISTS')
    values = ['root' + secrets.token_hex(16), secrets.token_hex(24)]
    publish(store.root, path, seal(run, json.dumps(values).encode('ascii')))
    with run_inputs.guard(path) as identity:
        return list(identity)


def bind_bootstrap(stack, store, run, identity):
    path = store.root / (run + '.minio.root')
    run_inputs.state_acl(store.root, path)
    found = stack.enter_context(run_inputs.guard(path))
    gate.require(list(found) == identity, 'MINIO_BOOTSTRAP_CHANGED')
    user, password = json.loads(unseal(run, path.read_bytes()))
    gate.require(re.fullmatch(r'root[0-9a-f]{32}', user) and re.fullmatch(r'[0-9a-f]{48}', password),
                 'MINIO_BOOTSTRAP_INVALID')
    return {'WS01_TEST_MINIO_ROOT_USER': user, 'WS01_TEST_MINIO_ROOT_PASSWORD': password}


class MinioCLI:
    def __init__(self, backend, cid, admin):
        self.backend, self.cid, self.admin = backend, cid, admin

    def __call__(self, *args, client=None, data=b'', mode='json', failures=()):
        user, password = self.admin if client is None else client
        config = {'version': '10', 'aliases': {'local': {
            'url': 'http://127.0.0.1:9000', 'accessKey': user, 'secretKey': password,
            'api': 'S3v4', 'path': 'on'}}}
        env = {key: value for key, value in self.backend.process_env().items()
               if not key.startswith('WS01_TEST_MINIO_ROOT_')}
        try:
            result = subprocess.run(self.backend.command(
                'exec', '-i', self.cid, 'sh', '-c', SCRIPT, 'ws01', mode, *args),
                input=json.dumps(config, separators=(',', ':')).encode('ascii') + b'\n' + data,
                capture_output=True, env=env, timeout=35)
        except subprocess.SubprocessError:
            raise gate.Refused('MINIO_TRANSPORT_FAILED') from None
        if result.returncode:
            # Fixed matches for the pinned mc version. Never emit its output:
            # some errors include command arguments or endpoint details.
            diagnostic = (result.stdout + result.stderr).lower()
            known = {'denied': (b'access denied', b'accessdenied', b'invalidaccesskeyid',
                                b'insufficient permissions to access this path',
                                b'signaturedoesnotmatch', b'the access key id you provided',
                                b'the request signature we calculated'),
                     'policy_missing': (b'xminioadminnosuchpolicy',),
                     'user_missing': (b'xminioadminnosuchuser',),
                     'tags_missing': (b'"message":"no tags found ',)}
            for name in failures:
                if result.returncode == 1 and any(word in diagnostic for word in known[name]):
                    return None
            raise gate.Refused('MINIO_COMMAND_FAILED_' + '_'.join(x.upper() for x in args[:2]
                                                                if re.fullmatch('[a-z]+', x)))
        gate.require('denied' not in failures, 'MINIO_ACCESS_UNEXPECTEDLY_ALLOWED')
        if mode == 'raw':
            return result.stdout
        try:
            return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        except ValueError:
            raise gate.Refused('MINIO_RESPONSE_INVALID') from None


class MinioCases:
    def __init__(self, root, run, cid, name, cli):
        self.root, self.run, self.cid, self.name, self.cli = root, run, cid, name, cli
        self.path = root / f'{run}.minio.{name}.json'
        self.fixed = dict(run=run, case=name, container=cid)
        self.row = None
        if os.path.lexists(self.path):
            row = json.loads(read(root, self.path))
            gate.require(type(row) is dict and set(row) == set(self.fixed) |
                         {'state', 'binding', 'generation', 'retired'} and
                         all(row[key] == value for key, value in self.fixed.items()) and
                         row['state'] in STATES and type(row['retired']) is list and
                         all(isinstance(x, str) and HEX.fullmatch(x) for x in
                             [row['binding'], row['generation'], *row['retired']]) and
                         len(set(row['retired'])) == len(row['retired']) and
                         row['generation'] not in row['retired'], 'MINIO_CASE_RECORD_INVALID')
            self.row = row

    def save(self, state, **changes):
        self.row = dict(self.row or self.fixed, state=state, **changes)
        publish(self.root, self.path, json.dumps(self.row, sort_keys=True).encode('ascii'))

    def boundary(self, name, effect):
        effect()

    @property
    def bucket(self):
        return self.run + '-' + self.row['binding']

    @property
    def target(self):
        return 'local/' + self.bucket

    @property
    def policy(self):
        return 'ws01-' + self.row['binding']

    @property
    def generation(self):
        return self.row['generation']

    @staticmethod
    def principal(generation):
        return 'user' + generation

    def credential(self, generation):
        return self.path.with_suffix('.' + generation + '.credential')

    def client(self, generation):
        secret = unseal(self.run, read(self.root, self.credential(generation))).decode('ascii')
        gate.require(re.fullmatch(r'[0-9a-f]{48}', secret), 'MINIO_CREDENTIAL_INVALID')
        return self.principal(generation), secret

    @property
    def policy_spec(self):
        arn = 'arn:aws:s3:::' + self.bucket
        return {'Version': '2012-10-17', 'Statement': [
            {'Effect': 'Allow', 'Action': ['s3:ListBucket'], 'Resource': [arn]},
            {'Effect': 'Allow', 'Action': ['s3:GetObject', 's3:PutObject', 's3:DeleteObject'],
             'Resource': [arn + '/*']}]}

    def bucket_exists(self):
        return any(item['key'].rstrip('/') == self.bucket for item in self.cli('ls', 'local'))

    def tags(self):
        rows = self.cli('tag', 'list', self.target, failures=('tags_missing',))
        if rows is None:
            return {}
        gate.require(len(rows) == 1 and isinstance(rows[0]['tagset'], dict), 'MINIO_TAGS_UNKNOWN')
        return rows[0]['tagset']

    @property
    def binding_tags(self):
        return {'ws01-run': self.run, 'ws01-case': self.name, 'ws01-binding': self.row['binding']}

    def require_bucket(self):
        gate.require(self.bucket_exists() and self.tags() == self.binding_tags, 'MINIO_BUCKET_BINDING_CHANGED')

    def policy_present(self):
        rows = self.cli('admin', 'policy', 'info', 'local', self.policy, failures=('policy_missing',))
        if rows is None:
            return False
        gate.require(len(rows) == 1, 'MINIO_POLICY_UNKNOWN')
        info = rows[0]['policyInfo']
        gate.require(info['PolicyName'] == self.policy, 'MINIO_POLICY_IDENTITY_CHANGED')
        actual = info['Policy']
        expected = self.policy_spec
        def rules(policy):
            return sorted((item['Effect'], tuple(sorted(item['Action'])), tuple(sorted(item['Resource'])))
                          for item in policy['Statement']
                          if set(item) <= {'Sid', 'Effect', 'Action', 'Resource'})
        gate.require(actual['Version'] == expected['Version'] and len(actual['Statement']) == 2 and
                     rules(actual) == rules(expected), 'MINIO_POLICY_BINDING_CHANGED')
        return True

    def user(self, generation):
        user = self.principal(generation)
        rows = self.cli('admin', 'user', 'info', 'local', user, failures=('user_missing',))
        if rows is None:
            return None
        gate.require(len(rows) == 1 and rows[0]['accessKey'] == user and
                     rows[0]['userStatus'] in ('enabled', 'disabled') and not rows[0].get('memberOf') and
                     rows[0].get('policyName', '') in ('', self.policy), 'MINIO_USER_BINDING_CHANGED')
        return rows[0]

    def deny(self, client, *args, **kwargs):
        self.cli(*args, client=client, failures=('denied',), **kwargs)

    def verify(self, peer=None):
        self.require_bucket()
        user = self.user(self.generation)
        gate.require(self.policy_present() and user and user['userStatus'] == 'enabled' and
                     user.get('policyName') == self.policy, 'MINIO_RUNTIME_NOT_ACTIVE')
        client = self.client(self.generation)
        name = 'verify-' + self.row['binding']
        obj = self.target + '/' + name
        sample = self.row['binding'].encode('ascii')
        self.cli('pipe', obj, client=client, data=sample, mode='raw')
        gate.require(self.cli('cat', obj, client=client, mode='raw') == sample, 'MINIO_DATA_READ_MISMATCH')
        gate.require(any(item['key'] == name for item in self.cli('ls', self.target, client=client)),
                     'MINIO_DATA_LIST_MISMATCH')
        self.deny(client, 'admin', 'user', 'ls', 'local')
        self.deny(client, 'tag', 'set', self.target, 'unauthorized=true')
        self.deny((client[0], 'wrong-secret-key'), 'cat', obj)
        if peer:
            other = MinioCases(self.root, self.run, self.cid, peer, self.cli)
            gate.require(other.row is not None and other.row['state'] == 'READY', 'MINIO_PEER_NOT_READY')
            other.require_bucket()
            self.deny(client, 'ls', other.target)
            self.deny(client, 'cat', other.target + '/verify-' + other.row['binding'])
            self.deny(client, 'pipe', other.target + '/forbidden', data=sample, mode='raw')
            self.deny((other.principal(other.generation), client[1]), 'ls', other.target)
        for generation in self.row['retired']:
            gate.require(self.user(generation) is None, 'MINIO_RETIRED_USER_PRESENT')
            self.deny(self.client(generation), 'ls', self.target)
            self.deny(self.client(generation), 'pipe', obj, data=sample, mode='raw')
        scratch = obj + '-delete'
        self.cli('pipe', scratch, client=client, data=sample, mode='raw')
        self.cli('rm', scratch, client=client)
        gate.require(not any(item['key'] == name + '-delete'
                             for item in self.cli('ls', self.target, client=client)),
                     'MINIO_DATA_DELETE_MISMATCH')

    def provision(self):
        if self.row['state'] == 'CREATING':
            def create():
                if not self.bucket_exists():
                    self.cli('mb', self.target)
                gate.require(self.bucket_exists() and not self.cli('ls', self.target), 'MINIO_BUCKET_OCCUPIED')
            self.boundary('create', create)
            self.save('CONFIGURING')
        if self.row['state'] == 'CONFIGURING':
            gate.require(self.bucket_exists() and not self.cli('ls', self.target), 'MINIO_BUCKET_UNKNOWN')
            def configure():
                if not self.policy_present():
                    self.cli('admin', 'policy', 'create', 'local', self.policy,
                             mode='policy', data=json.dumps(self.policy_spec).encode('ascii'))
                gate.require(self.policy_present(), 'MINIO_POLICY_MISSING')
            self.boundary('configure', configure)
            self.save('BINDING')
        if self.row['state'] == 'BINDING':
            gate.require(self.bucket_exists() and self.policy_present() and
                         not self.cli('ls', self.target), 'MINIO_BINDING_UNKNOWN')
            def bind():
                existing = self.tags()
                gate.require(existing in ({}, self.binding_tags), 'MINIO_BUCKET_BINDING_CHANGED')
                if not existing:
                    self.cli('tag', 'set', self.target, '&'.join(k+'='+v for k,v in self.binding_tags.items()))
                self.require_bucket()
            self.boundary('bind', bind)
            self.save('ISSUING')
        if self.row['state'] == 'ISSUING':
            self.require_bucket()
            gate.require(self.policy_present(), 'MINIO_POLICY_MISSING')
            def issue():
                path = self.credential(self.generation)
                if not os.path.lexists(path):
                    gate.require(self.user(self.generation) is None, 'MINIO_USER_OCCUPIED')
                    publish(self.root, path, seal(self.run, secrets.token_hex(24).encode('ascii')))
                user, key = self.client(self.generation)
                found = self.user(self.generation)
                gate.require(found is None or not found.get('policyName'), 'MINIO_UNEXPECTED_GRANT')
                # Replay the exact key to resolve a lost user-create receipt.
                self.cli('admin', 'user', 'add', 'local', data=(user+'\n'+key+'\n').encode('ascii'))
                gate.require(self.user(self.generation) is not None, 'MINIO_USER_MISSING')
                self.deny((user, key), 'ls', self.target)
            self.boundary('issue', issue)
            self.save('ACTIVATING')
        if self.row['state'] == 'ACTIVATING':
            self.require_bucket()
            gate.require(self.policy_present(), 'MINIO_POLICY_MISSING')
            def activate():
                found = self.user(self.generation)
                gate.require(found and found['userStatus']=='enabled', 'MINIO_USER_NOT_ENABLED')
                if not found.get('policyName'):
                    self.cli('admin', 'policy', 'attach', 'local', self.policy, '--user',
                             self.principal(self.generation))
            self.boundary('activate', activate)
            try:
                self.verify()
            except gate.Refused:
                if self.user(self.generation) is not None:
                    self.cli('admin', 'policy', 'detach', 'local', self.policy, '--user',
                             self.principal(self.generation))
                raise
            self.save('READY')
        else:
            gate.require(self.row['state'] == 'READY', 'MINIO_PROVISION_STATE_INVALID')
            self.verify()

    def revoke(self):
        self.require_bucket()
        state = self.row['state']
        gate.require(state in ('READY','REVOKING','REVOKED') and self.policy_present(),
                     'MINIO_REVOCATION_STATE_UNKNOWN')
        if state != 'REVOKED':
            self.save('REVOKING')
            def revoke_user():
                if self.user(self.generation) is not None:
                    self.cli('admin', 'user', 'rm', 'local', self.principal(self.generation))
            self.boundary('revoke', revoke_user)
        gate.require(self.user(self.generation) is None, 'MINIO_USER_REMAINS')
        client = self.client(self.generation)
        self.deny(client, 'cat', self.target + '/verify-' + self.row['binding'])
        self.deny(client, 'pipe', self.target + '/forbidden', data=b'denied', mode='raw')
        if state != 'REVOKED':
            self.save('REVOKED')

    def cleanup(self):
        state = self.row['state']
        if state not in ('CLEANING','CLEANED'):
            self.revoke()
            self.save('CLEANING')
        generations = (self.generation, *self.row['retired'])
        gate.require(all(self.user(g) is None for g in generations), 'MINIO_USER_REMAINS')
        def remove():
            if self.bucket_exists():
                self.require_bucket()
                self.cli('rm', '--recursive', '--force', self.target)
                gate.require(not self.cli('ls', self.target), 'MINIO_BUCKET_CONTENT_REMAINS')
                self.cli('rb', self.target)
            if self.policy_present():
                self.cli('admin', 'policy', 'rm', 'local', self.policy)
            for generation in generations:
                path = self.credential(generation)
                if os.path.lexists(path):
                    self.deny(self.client(generation), 'ls', self.target)
                    path.unlink()
        if state != 'CLEANED':
            self.boundary('cleanup', remove)
        gate.require(not self.bucket_exists() and not self.policy_present() and
                     all(not os.path.lexists(self.credential(g)) for g in generations),
                     'MINIO_CASE_RESOURCES_REMAIN')
        if state != 'CLEANED':
            self.save('CLEANED')

    def execute(self, operation, peer):
        if self.row is None:
            gate.require(operation == 'provision', 'MINIO_CASE_UNREGISTERED')
            self.row = dict(self.fixed, binding=secrets.token_hex(16), generation=secrets.token_hex(16),
                            retired=[])
            gate.require(not self.bucket_exists() and not self.policy_present(), 'MINIO_TARGET_OCCUPIED')
            self.save('CREATING')
        if operation == 'recover':
            state = self.row['state']
            operation = ('provision' if state in STATES[:5] else 'verify' if state == 'READY' else
                         'revoke' if state in ('REVOKING','REVOKED') else 'cleanup')
        if operation == 'rotate':
            if self.row['state'] == 'REVOKED':
                self.revoke()
                self.save('ISSUING', generation=secrets.token_hex(16),
                          retired=[*self.row['retired'], self.generation])
            else:
                gate.require(self.row['retired'] and self.row['state'] in ('ISSUING','ACTIVATING','READY'),
                             'MINIO_ROTATION_STATE_INVALID')
            operation = 'provision'
        if operation == 'provision':
            self.provision()
        elif operation == 'verify':
            gate.require(self.row['state'] == 'READY', 'MINIO_CASE_NOT_READY')
            self.verify(peer)
        elif operation == 'revoke':
            self.revoke()
        elif operation == 'cleanup':
            self.cleanup()
        else:
            raise gate.Refused('MINIO_ACTION_INVALID')
        return dict(self.row, service='minio', bucket=self.bucket, policy=self.policy,
                    principal=self.principal(self.generation))


def execute_minio(store, backend, resources, name, action, peer):
    gate.require(getattr(backend, 'minio_bootstrap_bound', False), 'MINIO_BOOTSTRAP_UNBOUND')
    cid = resources['container_id']
    admin = tuple(backend.env[key] for key in ('WS01_TEST_MINIO_ROOT_USER', 'WS01_TEST_MINIO_ROOT_PASSWORD'))
    return MinioCases(store.root, backend.run, cid, name, MinioCLI(backend,cid,admin)).execute(action,peer)
