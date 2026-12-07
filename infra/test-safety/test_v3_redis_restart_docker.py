"""Opt-in recovery acceptance for a fresh, disposable Redis V3 Run."""
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time

import gate
import lifecycle as lc
from postgres_local_lock import run_lock
from redis_case_identity import RedisCase
from v3_case import RedisClient, read

ROOT = Path(__file__).resolve().parent


def invoke(run, case, operation, peer=None):
    args = ['case', '--context', 'desktop-linux', '--run', run, '--case', case, operation]
    if peer:
        args.extend(['--peer', peer])
    result = subprocess.run([sys.executable, str(ROOT / 'lifecycle.py'), *args], cwd=ROOT,
                            text=True, capture_output=True, timeout=80)
    gate.require(result.returncode == 0, result.stderr.strip() or 'CASE_FAILED')
    receipt = json.loads(result.stdout)
    print(json.dumps(dict(receipt, operation=operation, peer=peer)), flush=True)
    return receipt


@contextmanager
def attested(run, service):
    store = lc.ManifestStore()
    with ExitStack() as stack:
        lc.pin_state_root(stack, store)
        stack.enter_context(run_lock(store, run))
        manifest = store.read(run)
        lc.require_manifest(manifest, run, 'desktop-linux', 'RUN_READY')
        gate.require(manifest['version'] == 3 and manifest['service'] == service, 'WRONG_TEST_RUN')
        backend = lc.Docker('desktop-linux', service, run)
        lc.bind_inputs(stack, store, manifest, backend)
        resources = backend.snapshot()
        gate.require(backend.identity() == manifest['identity'], 'ENGINE_CHANGED')
        lc.require_same_resources(manifest['resources'], resources)
        lc.verify_runtime(manifest, backend, resources)
        gate.require(backend.secret_identities() == manifest['secret_identities'], 'BOOTSTRAP_CHANGED')
        yield store, backend, manifest, resources


def restart(backend, manifest, resources):
    cid = resources['container_id']
    started = backend.call('inspect', '--format', '{{.State.StartedAt}}', cid)
    gate.require(backend.call('restart', cid) == cid, 'RESTART_TARGET_UNKNOWN')
    deadline = time.monotonic() + 75
    while True:
        status = backend.call('inspect', '--format',
                              '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}', cid)
        if status in ('healthy', 'running'):
            break
        gate.require(time.monotonic() < deadline, 'RESTART_NOT_READY')
        time.sleep(.5)
    after = backend.snapshot()
    lc.require_same_resources(resources, after)
    lc.verify_runtime(manifest, backend, after)
    changed = backend.call('inspect', '--format', '{{.State.StartedAt}}', cid)
    gate.require(started != changed, 'SERVICE_NOT_RESTARTED')
    return dict(previous_started=started, started=changed, container=cid)


def release_docker(backend, resources):
    cid, net, vol = resources['container_id'], resources['network_id'], resources['volume']['id']
    for args, result in [(('stop', cid), cid), (('container', 'rm', cid), cid),
                         (('network', 'rm', net), net), (('volume', 'rm', vol), vol)]:
        gate.require(backend.call(*args) == result, 'DOCKER_REMOVAL_UNKNOWN')
    backend.fresh()
    print(json.dumps(dict(docker_absent=True, run=backend.run, container=cid, network=net, volume=vol)),
          flush=True)


def credential(store, case):
    return read(store.root, store.root / (case.run + '.redis.' + case.username + '.password')).decode('ascii')


@contextmanager
def session(client):
    with subprocess.Popen(client.backend.command('exec', '-i', client.container, 'nc', '-w', '5', '127.0.0.1', '6379'),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=client.backend.env) as proc:
        def query(*args):
            proc.stdin.write(RedisClient.encode(*args))
            proc.stdin.flush()
            return RedisClient.decode(proc.stdout)
        try:
            gate.require(query('AUTH', client.user, client.password) == 'OK', 'SESSION_AUTH_FAILED')
            yield proc, query
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)


def disconnected(proc, key):
    try:
        proc.stdin.write(RedisClient.encode('GET', key) + RedisClient.encode('QUIT'))
    except OSError:
        pass
    try:
        proc.stdin.close()
    except OSError:
        pass
    ready, response = Event(), []
    def observe():
        response.append(proc.stdout.read(1))
        ready.set()
    Thread(target=observe, daemon=True).start()
    gate.require(ready.wait(8) and response == [b''], 'ESTABLISHED_SESSION_REMAINED')


def exercise(run):
    a, b = RedisCase(run, 'a'), RedisCase(run, 'b')
    ra, rb = (invoke(run, case.case, 'provision') for case in (a, b))
    with attested(run, 'redis') as (store, backend, manifest, resources):
        cid = resources['container_id']
        old_a, old_b = (RedisClient(backend, cid, c.username, credential(store, c)) for c in (a, b))
    with session(old_a) as (a_proc, a_query), session(old_b) as (_, b_query):
        gate.require(a_query('SET', a.prefix + 'restart', 'durable') == 'OK' and
                     b_query('SET', b.prefix + 'restart', 'other') == 'OK', 'SESSION_WRITE_FAILED')
        invoke(run, 'a', 'revoke')
        disconnected(a_proc, a.prefix + 'restart')
        gate.require(old_a.execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS' and
                     b_query('GET', b.prefix + 'restart') == 'other', 'REVOCATION_ISOLATION_FAILED')
        rotated = invoke(run, 'a', 'rotate')
        gate.require(rotated['generation'] != ra['generation'] and
                     old_a.execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS', 'ROTATION_FAILED')
        print('ESTABLISHED_A_DISCONNECTED_B_SESSION_SURVIVED_OLD_AUTH_REJECTED', flush=True)
    invoke(run, 'a', 'verify', 'b')
    invoke(run, 'b', 'verify', 'a')
    invoke(run, 'b', 'revoke')
    with attested(run, 'redis') as (store, backend, manifest, resources):
        new_a = RedisClient(backend, cid, a.username, credential(store, a))
        print(json.dumps(dict(run=run, **restart(backend, manifest, resources))), flush=True)
    restored = invoke(run, 'a', 'recover')
    revoked = invoke(run, 'b', 'recover')
    gate.require(restored['server'] != ra['server'] and restored['generation'] == rotated['generation'] and
                 revoked['generation'] == rb['generation'] and
                 new_a.get(a.prefix + 'restart') == 'durable' and
                 new_a.execute_command('GET', b.prefix+'restart', denied=('NOPERM',)) == 'NOPERM' and
                 all(client.execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS'
                     for client in (old_a, old_b)), 'RESTART_SCOPE_CHANGED')
    restored_b = invoke(run, 'b', 'rotate')
    gate.require(restored_b['generation'] != rb['generation'] and
                 old_b.execute_command('PING', denied=('WRONGPASS',)) == 'WRONGPASS',
                 'REDIS_REVOKED_GENERATION_REUSED')
    invoke(run, 'a', 'verify', 'b')
    invoke(run, 'b', 'verify', 'a')
    for name in ('a', 'b'):
        invoke(run, name, 'cleanup')
    with attested(run, 'redis') as (store, backend, manifest, resources):
        root = lc.ROOT / '.ws01-secrets' / run / 'redis'
        admin = RedisClient(backend, cid, 'ws01-case-admin', (root/'case-admin.password').read_text('ascii'))
        for c in (a, b):
            gate.require(admin.execute_command('ACL', 'GETUSER', c.username) is None and
                         next(admin.scan_iter(c.prefix+'*', 256), None) is None and
                         not (store.root / (run+'.redis.'+c.username+'.password')).exists(),
                         'REDIS_CASE_RESOURCES_REMAIN')
        release_docker(backend, resources)
        names = {'users.acl', 'health.password', 'runtime.password', 'case-admin.password'}
        gate.require({p.name for p in root.iterdir()} == names, 'REDIS_BOOTSTRAP_SET_CHANGED')
        for name in names:
            (root/name).unlink()
        root.rmdir()
        root.parent.rmdir()
        print('REDIS_CASES_AND_CREDENTIALS_ABSENT', run, flush=True)


if __name__ == '__main__':
    exercise(sys.argv[1])
