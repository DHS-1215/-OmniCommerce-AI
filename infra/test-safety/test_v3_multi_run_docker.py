"""Opt-in, destructive only to the disposable V3 Run supplied by its creator."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Event, Thread

import gate
import lifecycle
import run_inputs
from minio_case_lifecycle import MinioCases, MinioCLI
from opensearch_case_lifecycle import OpenSearchCases
from opensearch_v3 import OpenSearchHTTP, admin_bundle, material_paths
from postgres_local_entry import verify_bootstrap_acl
from postgres_local_lock import run_lock
from postgres_v3_case import admin_query
from qdrant_case_lifecycle import QdrantHTTP, QdrantLifecycle
from redis_case_identity import RedisCase
from test_v3_redis_restart_docker import attested, credential, disconnected, release_docker, session
from v3_case import RedisClient, read
from v3_multi_run import SERVICES, component_ids


ROOT = Path(__file__).resolve().parent
FAULT = """
import sys,time
import lifecycle
import v3_multi_run as multi
service, operation = sys.argv[1:3]
sys.argv = ['lifecycle.py', *sys.argv[3:]]
original = multi.invoke_provider
def invoke(row, context, actual_service, name, action, **kwargs):
    receipt = original(row, context, actual_service, name, action, **kwargs)
    if (actual_service, action) == (service, operation):
        print('CHECKPOINT ' + receipt['generation'], flush=True)
        time.sleep(180)
    return receipt
multi.invoke_provider = invoke
raise SystemExit(lifecycle.main())
"""

AUDIT = """
import json, sys
import lifecycle
import minio_case_lifecycle as minio
import opensearch_v3 as search
import qdrant_case_lifecycle as qdrant
from v3_case import RedisClient

def event(service, request, result):
    print(json.dumps(dict(service=service, request=request, result=result)), file=sys.stderr, flush=True)

request = search.OpenSearchHTTP.request
def audited_request(self, method, path, *args, **kwargs):
    status, value = request(self, method, path, *args, **kwargs)
    if kwargs.get('client') is not None:
        event('opensearch', [method, path], status)
    return status, value
search.OpenSearchHTTP.request = audited_request

response = qdrant.HTTPResponse
qdrant_call = qdrant.QdrantHTTP.call
qdrant_path = None
def audited_qdrant_call(self, method, path, *args, **kwargs):
    global qdrant_path
    qdrant_path = path
    return qdrant_call(self, method, path, *args, **kwargs)
qdrant.QdrantHTTP.call = audited_qdrant_call

class AuditedResponse(response):
    def begin(self):
        super().begin()
        event('qdrant', [self._method, qdrant_path], self.status)
qdrant.HTTPResponse = AuditedResponse

command = RedisClient.execute_command
def audited_command(self, *args, **kwargs):
    value = command(self, *args, **kwargs)
    if self.user != 'ws01-case-admin':
        status = value if value in ('OK', 'NOPERM', 'WRONGPASS') else ('missing' if value is None else 'value')
        event('redis', args[:2], status)
    return value
RedisClient.execute_command = audited_command

call = minio.MinioCLI.__call__
def audited_call(self, *args, **kwargs):
    result = call(self, *args, **kwargs)
    if kwargs.get('client') is not None:
        event('minio', args[:2], 'denied' if result is None else 'success')
    return result
minio.MinioCLI.__call__ = audited_call
raise SystemExit(lifecycle.main())
"""


def bootstrap(run):
    store = lifecycle.ManifestStore()
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        stack.enter_context(run_lock(store, run))
        row = store.read(run)
        gate.require(row['service'] == 'all' and row['state'] == 'PREPARED' and
                     row['components'] == component_ids(run), 'TEST_RUN_NOT_BOUND')
        for name in ('postgres', 'redis'):
            child = store.read(row['components'][name])
            gate.require(child['parent_run'] == run and child['service'] == name and
                         child['state'] == 'PREPARED', 'TEST_COMPONENT_NOT_BOUND')
        root = lifecycle.ROOT / '.ws01-secrets' / row['components']['postgres']
        gate.require(not root.exists(), 'POSTGRES_BOOTSTRAP_EXISTS')
        run_inputs.state_acl(root, create=True)
        directory = root / 'postgres'
        directory.mkdir()
        subprocess.run(['icacls.exe', str(directory), '/inheritance:d',
                        '/grant:r', '*S-1-5-18:(OI)(CI)F'], capture_output=True, check=True, timeout=20)
        password = directory / 'bootstrap.password'
        with password.open('x', encoding='ascii') as stream:
            stream.write(secrets.token_hex(32))
            stream.flush()
            os.fsync(stream.fileno())
        verify_bootstrap_acl(directory, password, allow_protected=True)
        subprocess.run(['pwsh', '-NoProfile', '-File', str(ROOT / 'new-redis-secrets.ps1'),
                        '-RunId', row['components']['redis']], check=True, timeout=30)


def args(run, name, operation, peer=None):
    return ['case', '--context', 'desktop-linux', '--run', run, '--case', name, operation,
            *(['--peer', peer] if peer else [])]


def cli(run, name, operation, peer=None, *, allowed=True):
    entry = ['-c', AUDIT] if operation == 'verify' else [str(ROOT / 'lifecycle.py')]
    result = subprocess.run([sys.executable, *entry, *args(run, name, operation, peer)],
                            cwd=ROOT, capture_output=True, text=True, timeout=210)
    if not allowed:
        gate.require(result.returncode == 1, 'UNEXPECTED_CONCURRENT_SUCCESS')
        print(result.stderr.strip(), flush=True)
        return result.stderr.strip()
    gate.require(result.returncode == 0, result.stderr.strip() or 'MULTI_CASE_FAILED')
    output = json.loads(result.stdout)
    if operation == 'verify':
        for line in result.stderr.splitlines():
            print(json.dumps(dict(run=run, case=name, peer=peer, **json.loads(line))), flush=True)
    print(json.dumps(dict(output, operation=operation, peer=peer)), flush=True)
    return output


def interrupted(run, case, operation, service, concurrent):
    command = [sys.executable, '-c', FAULT, service, operation, *args(run, case, operation)]
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, text=True) as child:
        ready, lines = Event(), []

        def observe():
            lines.append(child.stdout.readline().strip())
            ready.set()

        Thread(target=observe, daemon=True).start()
        try:
            gate.require(ready.wait(170) and lines[0].startswith('CHECKPOINT '), 'MULTI_CASE_FAULT_NOT_REACHED')
            row = lifecycle.ManifestStore().read(run)['cases'][case]['pending']
            gate.require(row['inflight'] == service and set(row['done']) == set(SERVICES[:SERVICES.index(service)]),
                         'MULTI_CASE_FAULT_JOURNAL_MISMATCH')
            for other, action in concurrent:
                gate.require('RUN_LOCKED_OR_INTERRUPTED' in cli(run, other, action, allowed=False),
                             'MULTI_CASE_CONCURRENCY_NOT_BLOCKED')
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
    print(json.dumps(dict(run=run, case=case, operation=operation, service=service, host_pid=child.pid,
                          exit=child.returncode, recorded=list(row['done']), checkpoint=lines[0])), flush=True)
    recovered = cli(run, case, 'recover')
    gate.require(recovered['services'][service]['generation'] == lines[0].split()[1] and
                 all(recovered['services'][key]['generation'] == value['generation']
                     for key, value in row['done'].items()), 'MULTI_CASE_RECOVERY_REPLAYED_GENERATION')
    return recovered


def adapter(store, backend, manifest, resources, name):
    run, cid = backend.run, resources['container_id']
    if backend.service == 'qdrant':
        http = QdrantHTTP(backend, cid, backend.env['WS01_TEST_QDRANT_API_KEY'])
        return QdrantLifecycle(store.root, run, cid, name, http, ttl=manifest.get('qdrant_test_ttl', 3600))
    if backend.service == 'opensearch':
        admin, issuer = admin_bundle(backend)
        return OpenSearchCases(store.root, run, cid, manifest['opensearch_cluster'], name,
                               OpenSearchHTTP(backend, cid, admin), issuer)
    admin = tuple(backend.env[key] for key in ('WS01_TEST_MINIO_ROOT_USER', 'WS01_TEST_MINIO_ROOT_PASSWORD'))
    return MinioCases(store.root, run, cid, name, MinioCLI(backend, cid, admin))


def remove_bootstrap(store, manifest, service):
    run = manifest['run']
    root = lifecycle.ROOT / '.ws01-secrets' / run
    if service in ('qdrant', 'minio'):
        suffix = '.qdrant.key' if service == 'qdrant' else '.minio.root'
        (store.root / (run + suffix)).unlink()
    elif service == 'opensearch':
        for path in material_paths(run).values():
            if path.is_relative_to(root):
                path.unlink()
        (root / 'node').rmdir()
        (root / 'public').rmdir()
        root.rmdir()
    else:
        directory = root / service
        names = {'bootstrap.password'} if service == 'postgres' else {
            'users.acl', 'case-admin.password', 'health.password', 'runtime.password'}
        gate.require(set(p.name for p in directory.iterdir()) == names, 'BOOTSTRAP_FILES_CHANGED')
        for name in names:
            run_inputs.check_path(directory / name)
            (directory / name).unlink()
        directory.rmdir()
        root.rmdir()
    gate.require(not root.exists(), 'BOOTSTRAP_DIRECTORY_REMAINS')


def inventory(run, *, clean=False, release=False):
    parent = lifecycle.ManifestStore().read(run)
    gate.require(parent['service'] == 'all' and parent['components'] == component_ids(run), 'TEST_RUN_NOT_BOUND')
    for service in SERVICES:
        child = parent['components'][service]
        with attested(child, service) as (store, backend, manifest, resources):
            gate.require(manifest['parent_run'] == run, 'TEST_COMPONENT_NOT_BOUND')
            cid = resources['container_id']
            for name in ('a', 'b'):
                receipt = parent['cases'][name]['receipts'][service]
                if service == 'postgres':
                    db, owner, runtime = (receipt[key] for key in ('database', 'owner', 'runtime'))
                    if clean:
                        query = (f"SELECT (SELECT count(*) FROM pg_database WHERE datname='{db}'),"
                                 f"(SELECT count(*) FROM pg_roles WHERE rolname IN ('{owner}','{runtime}')),"
                                 f"(SELECT count(*) FROM pg_stat_activity WHERE datname='{db}' "
                                 f"OR usename IN ('{owner}','{runtime}')),"
                                 f"(SELECT count(*) FROM ws01_case_control.cases WHERE case_id='{name}' "
                                 "AND state <> 'CLEANUP_COMPLETED')")
                        gate.require(admin_query(backend, cid, query) == '0|0|0|0', 'POSTGRES_CASE_REMAINS')
                        gate.require(not list(store.root.glob(child + '.postgres.*.credentials')),
                                     'POSTGRES_CREDENTIALS_REMAIN')
                        gate.require(not backend.call('ps', '-aq', '--filter', f'label=ws01.run={child}'),
                                     'POSTGRES_HELPER_REMAINS')
                    else:
                        query = (f"SELECT d.oid, d.datdba, r.oid FROM pg_database d, pg_roles r "
                                 f"WHERE d.datname='{db}' AND r.rolname='{runtime}'")
                        observed = admin_query(backend, cid, query)
                        gate.require(tuple(map(int, observed.split('|'))) ==
                                     tuple(receipt[key] for key in ('database_oid', 'owner_oid', 'runtime_oid')),
                                     'POSTGRES_OID_BINDING_CHANGED')
                elif service == 'redis':
                    case = RedisCase(child, name)
                    root = lifecycle.ROOT / '.ws01-secrets' / child / 'redis'
                    admin = RedisClient(backend, cid, 'ws01-case-admin', (root / 'case-admin.password').read_text('ascii'))
                    registered = admin.execute_command('ACL', 'GETUSER', case.username)
                    if clean:
                        gate.require(registered is None and not list(admin.scan_iter(case.prefix + '*', 64)) and
                                     not list(store.root.glob(child + '.redis.*.password')), 'REDIS_CASE_REMAINS')
                    else:
                        gate.require(registered is not None and case.username == receipt['username'],
                                     'REDIS_CASE_IDENTITY_CHANGED')
                else:
                    case = adapter(store, backend, manifest, resources, name)
                    if service == 'qdrant':
                        present = case.collection(case.identity().collection) is not None
                        if clean:
                            gate.require(not present and case.grant() is None and
                                         case.collection(case.identity().registry) is None and not case.credential.exists(),
                                         'QDRANT_CASE_REMAINS')
                            case.deny(case.token(), case.target)
                        else:
                            gate.require(present and case.grant() == case.payload('active'), 'QDRANT_IDENTITY_CHANGED')
                    elif service == 'opensearch':
                        if clean:
                            gate.require(case.index_identity() is None and not case.role_present() and not case.mapped() and
                                         not list(store.root.glob(child + '.opensearch.*.cert')), 'OPENSEARCH_CASE_REMAINS')
                        else:
                            gate.require(case.index_identity() == receipt['index_uuid'] and case.role_present() and
                                         case.mapped(), 'OPENSEARCH_IDENTITY_CHANGED')
                    elif clean:
                        gate.require(not case.bucket_exists() and not case.policy_present() and
                                     all(case.user(gen) is None for gen in (case.generation, *case.row['retired'])) and
                                     not list(store.root.glob(child + '.minio.*.credential')), 'MINIO_CASE_REMAINS')
                    else:
                        case.require_bucket()
                        gate.require(case.policy_present() and case.user(case.generation)['policyName'] == case.policy,
                                     'MINIO_IDENTITY_CHANGED')
            print(json.dumps(dict(run=run, service=service, child=child, resources=resources,
                                  independent_inventory='absent' if clean else 'bound')), flush=True)
            if release:
                gate.require(clean, 'TEST_CASE_CLEANUP_REQUIRED')
                release_docker(backend, resources)
        if release:
            remove_bootstrap(store, manifest, service)


def saved_runtime(run, name):
    old = {}
    for service in ('redis', 'qdrant', 'opensearch', 'minio'):
        child = component_ids(run)[service]
        with attested(child, service) as (store, backend, manifest, resources):
            if service == 'redis':
                case = RedisCase(child, name)
                old[service] = RedisClient(backend, resources['container_id'], case.username, credential(store, case))
            else:
                case = adapter(store, backend, manifest, resources, name)
                old[service] = case.token() if service == 'qdrant' else case.client(case.generation)
    return old


def assert_no_exported_secrets(run, old):
    store = lifecycle.ManifestStore()
    row = store.read(run)
    files = [store.path(run)]
    project = lifecycle.ROOT
    sensitive = []
    for service, child in row['components'].items():
        files.extend(path for path in store.root.glob(child + '*.json') if path.is_file())
        if service == 'postgres':
            sensitive.append((project / '.ws01-secrets' / child / 'postgres/bootstrap.password').read_bytes())
            for password in store.root.glob(child + '.postgres.*.credentials/*/password'):
                sensitive.append(password.read_bytes())
        elif service == 'redis':
            base = project / '.ws01-secrets' / child / 'redis'
            sensitive.extend(path.read_bytes() for path in base.glob('*.password'))
            sensitive.extend(path.read_bytes() for path in store.root.glob(child + '.redis.*.password'))
            sensitive.append(old['redis'].password.encode('ascii'))
        elif service == 'qdrant':
            sensitive.append((store.root / (child + '.qdrant.key')).read_bytes())
            sensitive.extend(path.read_bytes() for path in store.root.glob(child + '.qdrant.*.token'))
            sensitive.append(old['qdrant'].encode('ascii'))
        elif service == 'minio':
            from opensearch_v3 import unseal
            root = unseal(child, (store.root / (child + '.minio.root')).read_bytes())
            sensitive.append(json.loads(root)[1].encode('ascii'))
            sensitive.extend(unseal(child, path.read_bytes())
                             for path in store.root.glob(child + '.minio.*.credential'))
        else:
            sensitive.append(old['opensearch'][1].splitlines()[1])
    files.extend(project.glob('ws01-final-08*.log'))
    staged = subprocess.check_output(['git', 'diff', '--cached', '--binary'], cwd=project)
    for artifact in [staged, *(path.read_bytes() for path in files)]:
        gate.require(not any(value.strip() in artifact for value in sensitive if len(value.strip()) >= 32),
                     'TEST_CREDENTIAL_PRESENT_IN_EVIDENCE')
    print(json.dumps(dict(run=run, credential_scan='no_secret_match', artifacts=len(files) + 1)), flush=True)


def deny_saved(run, name, old):
    gate.require(old['redis'].execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS', 'REDIS_OLD_AUTH_ALLOWED')
    for service in ('qdrant', 'opensearch', 'minio'):
        with attested(component_ids(run)[service], service) as (store, backend, manifest, resources):
            case = adapter(store, backend, manifest, resources, name)
            if service == 'qdrant':
                case.deny(old[service], case.target)
            elif service == 'opensearch':
                case.deny(old[service], '/' + case.index + '/_search')
            else:
                case.deny(old[service], 'ls', case.target)
    print('OLD_RUNTIME_REJECTED redis=WRONGPASS qdrant=401/403 opensearch=401/403 minio=denied', flush=True)


def provider_failure(run):
    store = lifecycle.ManifestStore()
    before = store.read(run)['cases']['a']['receipts']
    with attested(component_ids(run)['qdrant'], 'qdrant') as (_, backend, _, resources):
        cid = resources['container_id']
        gate.require(backend.call('pause', cid) == cid, 'TEST_QDRANT_PAUSE_FAILED')
    try:
        failure = cli(run, 'a', 'verify', 'b', allowed=False)
        saved = store.read(run)['cases']['a']
        gate.require(saved['state'] == 'READY' and saved['receipts'] == before and
                     set(saved['pending']['done']) == {'postgres', 'redis'} and
                     saved['pending']['inflight'] == 'qdrant', 'MULTI_CASE_FAILURE_LOST_SUCCESS')
        print(json.dumps(dict(run=run, provider='qdrant', paused_container=cid,
                              failure=failure.splitlines()[-1], retained=['postgres', 'redis'])), flush=True)
    finally:
        gate.require(backend.call('unpause', cid) == cid, 'TEST_QDRANT_UNPAUSE_FAILED')
    cli(run, 'a', 'recover')


def exercise(run):
    first = interrupted(run, 'a', 'provision', 'redis', [('a', 'recover'), ('b', 'provision')])
    # Windows Run lock makes concurrent creation explicit. A losing caller retries.
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(cli, run, 'a', 'recover')
        b = pool.submit(cli, run, 'b', 'provision')
        for task in (a, b):
            try:
                task.result()
            except gate.Refused as exc:
                gate.require('RUN_LOCKED_OR_INTERRUPTED' in str(exc), str(exc))
    second = cli(run, 'b', 'provision')
    gate.require(cli(run, 'a', 'provision') == first, 'MULTI_CASE_PROVISION_NOT_IDEMPOTENT')
    for name, peer in [('a', 'b'), ('b', 'a')]:
        cli(run, name, 'verify', peer)
    inventory(run)
    provider_failure(run)
    old = saved_runtime(run, 'a')
    redis_case = RedisCase(component_ids(run)['redis'], 'a')
    with session(old['redis']) as (proc, command):
        gate.require(command('GET', redis_case.prefix + 'verify') is not None, 'REDIS_SESSION_NOT_ACTIVE')
        revoked = cli(run, 'a', 'revoke')
        disconnected(proc, redis_case.prefix + 'verify')
    gate.require(revoked['services']['postgres']['session_terminated'], 'POSTGRES_SESSION_NOT_TERMINATED')
    deny_saved(run, 'a', old)
    cli(run, 'a', 'revoke')
    unchanged = cli(run, 'b', 'verify')
    gate.require(all(unchanged['services'][s]['generation'] == second['services'][s]['generation']
                     for s in SERVICES), 'PEER_GENERATION_CHANGED')
    rotated = interrupted(run, 'a', 'rotate', 'qdrant', [('a', 'recover'), ('a', 'revoke')])
    gate.require(all(rotated['services'][s]['generation'] != first['services'][s]['generation']
                     for s in SERVICES), 'ROTATION_DID_NOT_CHANGE_GENERATION')
    gate.require(cli(run, 'a', 'rotate') == rotated, 'MULTI_CASE_ROTATION_NOT_IDEMPOTENT')
    for name, peer in [('a', 'b'), ('b', 'a')]:
        verified = cli(run, name, 'verify', peer)
        if name == 'a':
            gate.require(verified['services']['postgres']['old_password_denied'], 'POSTGRES_OLD_AUTH_ALLOWED')
    deny_saved(run, 'a', old)
    assert_no_exported_secrets(run, old)
    interrupted(run, 'a', 'cleanup', 'opensearch', [('a', 'recover'), ('b', 'verify')])
    cli(run, 'a', 'cleanup')
    cli(run, 'b', 'cleanup')
    cli(run, 'b', 'recover')
    inventory(run, clean=True, release=True)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[2] == '--bootstrap':
        bootstrap(sys.argv[1])
    elif len(sys.argv) == 3:
        name = sys.argv[2]
        gate.require(name in ('a', 'b'), 'TEST_CASE_INVALID')
        cli(sys.argv[1], name, 'verify', 'b' if name == 'a' else 'a')
    else:
        exercise(sys.argv[1])
