"""Case operations on an attested V3 Run, serialized by its existing Run lock."""
from contextlib import ExitStack
import base64
import hashlib
import hmac
from io import BytesIO
import json
import os
import re
import secrets
import subprocess

import gate
import run_inputs
from postgres_local_lock import run_lock
from redis_case_identity import RedisCase
from redis_case_lifecycle import RedisCases


class RedisClient:
    def __init__(self, backend, container, user, password):
        self.backend, self.container = backend, container
        self.user, self.password = user, password

    def execute_command(self, *args, denied=()):
        try:
            result = subprocess.run(self.backend.command(
                'exec', '-i', self.container, 'nc', '-w', '5', '127.0.0.1', '6379'),
                input=self.encode('AUTH', self.user, self.password) +
                self.encode(*args) + self.encode('QUIT'),
                capture_output=True, env=self.backend.env, timeout=15)
            gate.require(result.returncode == 0 and not result.stderr, 'REDIS_CASE_REQUEST_FAILED')
            stream = BytesIO(result.stdout)
            auth, data, end = [self.decode(stream) for _ in range(3)]
            gate.require(end == 'OK' and not stream.read(1), 'REDIS_CASE_RESPONSE_INVALID')
            if auth == ('error', 'WRONGPASS') and 'WRONGPASS' in denied:
                return 'WRONGPASS'
            gate.require(auth == 'OK', 'REDIS_CASE_AUTH_FAILED')
            if isinstance(data, tuple):
                gate.require(data[1] in denied, 'REDIS_CASE_REQUEST_REJECTED')
                return data[1]
            return data
        except (ValueError, subprocess.TimeoutExpired):
            raise gate.Refused('REDIS_CASE_RESPONSE_INVALID') from None

    @staticmethod
    def encode(*args):
        values = [str(arg).encode('utf-8') for arg in args]
        return (b'*%d\r\n' % len(values) +
                b''.join(b'$%d\r\n' % len(value) + value + b'\r\n' for value in values))

    @classmethod
    def decode(cls, stream, depth=0):
        line = stream.readline()
        gate.require(depth < 8 and line.endswith(b'\r\n') and len(line) > 2, 'REDIS_CASE_RESPONSE_INVALID')
        kind, value = line[:1], line[1:-2]
        if kind == b'+':
            return value.decode('utf-8')
        if kind == b'-':
            return ('error', value.split(b' ', 1)[0].decode('ascii'))
        count = int(value)
        if kind == b':':
            return count
        if count == -1:
            return None
        gate.require(0 <= count <= 16 * 1024 * 1024, 'REDIS_CASE_RESPONSE_INVALID')
        if kind == b'$':
            data = stream.read(count)
            gate.require(len(data) == count and stream.read(2) == b'\r\n', 'REDIS_CASE_RESPONSE_INVALID')
            return data.decode('utf-8')
        gate.require(kind == b'*', 'REDIS_CASE_RESPONSE_INVALID')
        return [cls.decode(stream, depth + 1) for _ in range(count)]

    def set(self, key, value):
        return self.execute_command('SET', key, value) == 'OK'

    def get(self, key):
        return self.execute_command('GET', key)

    def delete(self, *keys):
        return self.execute_command('DEL', *keys)

    def scan_iter(self, match, count):
        cursor = '0'
        while True:
            cursor, keys = self.execute_command('SCAN', cursor, 'MATCH', match, 'COUNT', count)
            gate.require(all(key.startswith(match[:-1]) for key in keys), 'REDIS_KEY_SCOPE_MISMATCH')
            yield from keys
            if cursor == '0':
                return


def publish(root, path, data):
    temporary = root / ('.case-' + secrets.token_hex(16) + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        run_inputs.state_acl(root, temporary)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def read(root, path):
    run_inputs.state_acl(root, path)
    with run_inputs.guard(path):
        return path.read_bytes()


def execute(run, case_id, action, context, *, peer=None, parent=None):
    import lifecycle

    gate.require(gate.RUN.fullmatch(run) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', case_id),
                 'CASE_ID_INVALID')
    gate.require(peer is None or (action == 'verify' and peer != case_id and
                 re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', peer)), 'CASE_PEER_INVALID')
    store = lifecycle.ManifestStore()
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        stack.enter_context(run_lock(store, run))
        stack.enter_context(run_inputs.guard(store.path(run)))
        manifest = store.read(run)
        gate.require(manifest.get('parent_run') == parent, 'CASE_REQUIRES_PARENT_RUN')
        lifecycle.require_reliable_locked_manifest(manifest, run, context)
        lifecycle.require_manifest(manifest, run, context, 'RUN_READY')
        recovery = manifest.get('postgres_run_recovery')
        gate.require(recovery is None or (isinstance(recovery, dict) and 'completed' in recovery),
                     'POSTGRES_RUN_RECOVERY_PENDING')
        service = manifest['service']
        recovery_managed_scope = service == 'postgres' and parent is None and manifest.get('postgres_local_cases') is True
        if service == 'postgres':
            gate.require(manifest.get('postgres_local_cases') is True, 'POSTGRES_LOCAL_CASE_NOT_ENROLLED')
        if recovery_managed_scope:
            from postgres_recovery import require_ready
            require_ready(store, run)
        gate.require(manifest['version'] == 3 and service in ('redis', 'qdrant', 'opensearch', 'minio', 'postgres'),
                     'CASE_PROVIDER_UNAVAILABLE')
        backend = lifecycle.Docker(context, service, run)
        lifecycle.bind_inputs(stack, store, manifest, backend)
        resources = manifest['resources']
        def verify():
            gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
            observed = backend.snapshot()
            lifecycle.require_same_resources(resources, observed)
            gate.require(observed['state'] == 'running' and
                         observed['network_phase'] == 'NETWORK_CONNECTED', 'CASE_RUN_NOT_CONNECTED')
            lifecycle.verify_runtime(manifest, backend, observed)
            gate.require(backend.secret_identities() == manifest['secret_identities'],
                         'BOOTSTRAP_IDENTITY_CHANGED')
            if recovery_managed_scope:
                require_ready(store, run, backend=backend, container=resources['container_id'],
                              manifest_sha256=lifecycle.digest(store.path(run)))

        if service == 'postgres':
            from postgres_v3_case import execute_postgres
            verify()
            result = execute_postgres(store, backend, manifest, case_id, action, peer, verify)
            verify()
            return result

        if service == 'minio':
            from minio_case_lifecycle import execute_minio
            verify()
            result = execute_minio(store, backend, resources, case_id, action, peer)
            verify()
            return result

        if service == 'qdrant':
            from qdrant_case_lifecycle import execute_qdrant
            verify()
            result = execute_qdrant(store, backend, resources, case_id, action, peer,
                                    test_ttl=manifest.get('qdrant_test_ttl'))
            verify()
            return result
        if service == 'opensearch':
            from opensearch_case_lifecycle import execute_opensearch
            verify()
            result = execute_opensearch(store, backend, manifest, case_id, action, peer)
            verify()
            return result

        case = RedisCase(run, case_id)
        other = RedisCase(run, peer) if peer is not None else None
        secret_dir = lifecycle.ROOT / '.ws01-secrets' / run / 'redis'
        admin_file = secret_dir / 'case-admin.password'
        acl_file = secret_dir / 'users.acl'
        run_inputs.pin_parents(stack, admin_file)
        for path in (admin_file, acl_file):
            stack.enter_context(run_inputs.guard(path))
            gate.require(path.stat().st_nlink == 1, 'REDIS_BOOTSTRAP_INVALID')
        admin_password = admin_file.read_text(encoding='ascii')
        digest = hashlib.sha256(admin_password.encode('ascii')).hexdigest()
        gate.require(re.fullmatch(r'[A-Za-z0-9+/]{43}=', admin_password) and
                     any(line.startswith('user ws01-case-admin reset on #' + digest + ' ')
                         for line in acl_file.read_text(encoding='ascii').splitlines()),
                     'REDIS_BOOTSTRAP_INVALID')
        verify()
        admin = RedisClient(backend, resources['container_id'], 'ws01-case-admin', admin_password)
        def server_id():
            info = admin.execute_command('INFO', 'server')
            match = re.search(r'^run_id:([0-9a-f]{40})\r?$', info, re.M)
            gate.require(match is not None, 'REDIS_SERVER_ID_UNKNOWN')
            return match[1]

        server = server_id()
        def attest(client, actual_run):
            gate.require(actual_run == run and client.container == resources['container_id'] and
                         server_id() == server, 'REDIS_SERVER_CHANGED')

        adapter = RedisCases(run, admin, attest)
        path = store.root / (run + '.redis.' + case.username + '.json')
        identity = {'run': run, 'case': case_id, 'server': server, 'container': resources['container_id']}
        record = json.loads(read(store.root, path)) if os.path.lexists(path) else None
        states = ('PROVISIONING', 'READY', 'REVOKING', 'REVOKED', 'CLEANING', 'CLEANED')
        restarted = False
        if record is not None:
            recorded_server = record.get('server') if isinstance(record, dict) else None
            gate.require(type(record) is dict and
                         isinstance(recorded_server, str) and re.fullmatch(r'[0-9a-f]{40}', recorded_server) and
                         record == dict(identity, server=recorded_server, state=record.get('state'),
                                        generation=record.get('generation'))
                         and record['state'] in states and
                         isinstance(record['generation'], str) and
                         re.fullmatch(r'[0-9a-f]{32}', record['generation']), 'CASE_RECORD_MISMATCH')
            restarted = recorded_server != server
            if restarted:
                gate.require(action == 'recover' and record['state'] in ('READY', 'REVOKED', 'CLEANED') and
                             backend.config()['services']['redis']['command'] == gate.REDIS_DURABLE_COMMAND,
                             'REDIS_RESTART_RECOVERY_REQUIRED')

        def save(state, generation):
            nonlocal record
            record = dict(identity, state=state, generation=generation)
            publish(store.root, path, json.dumps(record, sort_keys=True).encode('ascii'))

        def acl():
            response = admin.execute_command('ACL', 'GETUSER', case.username)
            return dict(zip(response[::2], response[1::2])) if isinstance(response, list) else response

        def absent():
            return acl() is None and next(admin.scan_iter(case.prefix + '*', 256), None) is None

        if record is None:
            gate.require(action == 'provision' and absent(), 'CASE_UNREGISTERED_OR_OCCUPIED')
            save('PROVISIONING', secrets.token_hex(16))
        elif action == 'rotate' and record['state'] == 'REVOKED':
            gate.require(not os.path.lexists(store.root / (path.stem + '.password')),
                         'CASE_REVOCATION_RECEIPT_PENDING')
            save('PROVISIONING', secrets.token_hex(16))
        state, generation = record['state'], record['generation']
        password = base64.urlsafe_b64encode(hmac.digest(
            admin_password.encode('ascii'), f'ws01:redis:{run}:{case_id}:{generation}'.encode('ascii'),
            'sha256')).decode('ascii').rstrip('=')
        client = RedisClient(backend, resources['container_id'], case.username, password)
        credential = store.root / (path.stem + '.password')

        expected_hash = hashlib.sha256(password.encode('ascii')).hexdigest()
        current = acl()
        if current is not None:
            gate.require(current['keys'] == '~' + case.prefix + '*' and
                         current['channels'] == '&' + case.prefix + '*' and
                         current['passwords'] in ([expected_hash], []), 'CASE_ACL_IDENTITY_MISMATCH')
        if restarted:
            if state == 'READY':
                gate.require(read(store.root, credential) == password.encode('ascii') and
                             next(admin.scan_iter(case.prefix + '*', 256), None) is not None,
                             'REDIS_RESTART_DATA_OR_CREDENTIAL_MISSING')
                if current is None:
                    adapter.configure(case_id, password)
                adapter.verify_runtime(case_id, client)
            elif state == 'REVOKED':
                if current is None:
                    admin.execute_command('ACL', 'SETUSER', case.username, 'reset', 'off',
                                          '~' + case.prefix + '*', '&' + case.prefix + '*')
                gate.require(client.execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS',
                             'CASE_OLD_CREDENTIAL_ACCEPTED')
            else:
                gate.require(absent(), 'CASE_RESOURCE_REAPPEARED')
            save(state, generation)
        if action == 'recover':
            action = {'PROVISIONING': 'provision', 'REVOKING': 'revoke', 'CLEANING': 'cleanup',
                      'READY': 'verify', 'REVOKED': 'revoke', 'CLEANED': 'cleanup'}[state]
        if action in ('provision', 'rotate'):
            gate.require(state in ('PROVISIONING', 'READY'), 'CASE_STATE_INVALID')
            if state == 'PROVISIONING':
                adapter.configure(case_id, password)
                adapter.verify_runtime(case_id, client)
                if os.path.lexists(credential):
                    gate.require(read(store.root, credential) == password.encode('ascii'),
                                 'CASE_CREDENTIAL_CHANGED')
                else:
                    publish(store.root, credential, password.encode('ascii'))
                save('READY', generation)
            else:
                gate.require(read(store.root, credential) == password.encode('ascii'), 'CASE_CREDENTIAL_CHANGED')
                adapter.verify_runtime(case_id, client)
        elif action == 'verify':
            gate.require(state == 'READY', 'CASE_STATE_INVALID')
            adapter.verify_runtime(case_id, client)
            gate.require(client.execute_command('ACL', 'GETUSER', case.username, denied=('NOPERM',)) == 'NOPERM',
                         'CASE_ACL_ADMIN_ACCESS_ALLOWED')
            if other:
                wrong = RedisClient(backend, resources['container_id'], other.username, password)
                gate.require(wrong.execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS',
                             'CASE_WRONG_IDENTITY_ACCEPTED')
                for cmd, values in (('GET', ()), ('SET', ('denied',)), ('PUBLISH', ('denied',))):
                    gate.require(client.execute_command(cmd, other.prefix + 'verify', *values,
                                                        denied=('NOPERM',)) == 'NOPERM',
                                 'CASE_CROSS_ACCESS_NOT_DENIED')
        elif action in ('revoke', 'cleanup'):
            gate.require(state in ('READY', 'REVOKING', 'REVOKED', 'CLEANING', 'CLEANED'),
                         'CASE_STATE_INVALID')
            gate.require(action == 'cleanup' or state not in ('CLEANING', 'CLEANED'), 'CASE_STATE_INVALID')
            if state == 'CLEANED':
                gate.require(action == 'cleanup' and absent(), 'CASE_RESOURCE_REAPPEARED')
            else:
                if state in ('READY', 'REVOKING'):
                    gate.require(current is not None, 'CASE_ACL_MISSING')
                    save('REVOKING', generation)
                    adapter.revoke(case_id)
                    gate.require(client.execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS',
                                 'CASE_OLD_CREDENTIAL_ACCEPTED')
                    save('REVOKED', generation)
                if action == 'cleanup':
                    save('CLEANING', generation)
                    if not absent():
                        gate.require(acl() is not None, 'CASE_CLEANUP_SCOPE_UNKNOWN')
                        adapter.cleanup(case_id)
                    gate.require(absent(), 'CASE_RESOURCES_REMAIN')
                    save('CLEANED', generation)
            if os.path.lexists(credential):
                gate.require(read(store.root, credential) == password.encode('ascii'), 'CASE_CREDENTIAL_CHANGED')
                credential.unlink()
        else:
            raise gate.Refused('CASE_ACTION_INVALID')
        verify()
        return dict(record, service='redis', username=case.username)
