"""Verify OpenSearch bootstrap interruption and service restart via the V3 CLI."""
import json
import subprocess
import sys
from threading import Event, Thread
import time

import gate
import lifecycle as lc
from opensearch_case_lifecycle import OpenSearchCases
from opensearch_v3 import OpenSearchHTTP, admin_bundle, cluster_identity, material_paths
from test_v3_redis_restart_docker import ROOT, attested, invoke, release_docker, restart


INTERRUPTED_START = """
import sys, time
import lifecycle as lc
original = lc.Docker.mutation
def mutation(self, container=None):
    dispatch = original(self, container)
    def run(mark):
        dispatch(mark)
        print('DOCKER_STARTED', flush=True)
        time.sleep(120)
    return run
lc.Docker.mutation = mutation
raise SystemExit(lc.main())
"""


def run_start(run):
    args = ['start', '--context', 'desktop-linux', '--run', run, '--authorize-start']
    with subprocess.Popen([sys.executable, '-c', INTERRUPTED_START, *args],
                          cwd=ROOT, stdout=subprocess.PIPE, text=True) as child:
        ready, markers = Event(), []

        def observe():
            markers.append(child.stdout.readline().strip())
            ready.set()

        Thread(target=observe, daemon=True).start()
        try:
            gate.require(ready.wait(90) and markers == ['DOCKER_STARTED'], 'OPENSEARCH_START_FAULT_NOT_REACHED')
            row = lc.ManifestStore().read(run)
            gate.require(row['state'] == 'STARTING' and row['opensearch_start'] == 'DISPATCHING',
                         'OPENSEARCH_START_INTENT_MISSING')
            concurrent = subprocess.run([sys.executable, 'lifecycle.py', *args], cwd=ROOT,
                                        capture_output=True, text=True, timeout=20)
            gate.require(concurrent.returncode == 1 and 'RUN_LOCKED_OR_INTERRUPTED' in concurrent.stderr,
                         'OPENSEARCH_CONCURRENT_RUN_START_ACCEPTED')
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
    print(json.dumps(dict(run=run, container=row['resources']['container_id'], killed_pid=child.pid,
                          exit_code=child.returncode, state=row['state'], phase=row['opensearch_start'],
                          concurrent_refused=True)), flush=True)
    result = subprocess.run([sys.executable, 'lifecycle.py', *args], cwd=ROOT, capture_output=True,
                            text=True, timeout=160)
    gate.require(result.returncode == 0, result.stderr.strip() or 'OPENSEARCH_START_RECOVERY_FAILED')
    print(result.stdout.strip(), flush=True)


def cases(store, backend, manifest, resources):
    admin, issuer = admin_bundle(backend)
    cid = resources['container_id']
    http = OpenSearchHTTP(backend, cid, admin)
    cluster = cluster_identity(http)
    gate.require(cluster == manifest['opensearch_cluster'], 'OPENSEARCH_CLUSTER_CHANGED')
    return [OpenSearchCases(store.root, backend.run, cid, cluster, name, http, issuer) for name in ('a', 'b')]


def exercise(run):
    run_start(run)
    ra, rb = (invoke(run, name, 'provision') for name in ('a', 'b'))
    invoke(run, 'a', 'verify', 'b')
    invoke(run, 'b', 'verify', 'a')
    with attested(run, 'opensearch') as (store, backend, manifest, resources):
        _, b = cases(store, backend, manifest, resources)
        old_b = b.client(b.generation)
    invoke(run, 'b', 'revoke')
    with attested(run, 'opensearch') as (store, backend, manifest, resources):
        print(json.dumps(dict(run=run, **restart(backend, manifest, resources))), flush=True)
        deadline = time.monotonic() + 80
        while True:
            try:
                cases(store, backend, manifest, resources)
                break
            except gate.Refused as error:
                if str(error) not in ('OPENSEARCH_TRANSPORT_FAILED', 'OPENSEARCH_HTTP_503') or time.monotonic() >= deadline:
                    raise
                time.sleep(1)
    gate.require(invoke(run, 'a', 'recover') == ra and
                 invoke(run, 'b', 'recover')['generation'] == rb['generation'], 'OPENSEARCH_RECOVERY_CHANGED')
    with attested(run, 'opensearch') as (store, backend, manifest, resources):
        a, b = cases(store, backend, manifest, resources)
        gate.require(b.row['state'] == 'REVOKED' and b.index_identity() == rb['index_uuid'] and
                     b.role_present() and not b.mapped(), 'OPENSEARCH_REVOKED_BINDING_CHANGED')
        b.deny(old_b, '/' + b.index + '/_search')
        a.deny(a.client(a.generation), '/' + b.index + '/_search')
    invoke(run, 'b', 'rotate')
    invoke(run, 'a', 'verify', 'b')
    invoke(run, 'b', 'verify', 'a')
    for name in ('a', 'b'):
        invoke(run, name, 'cleanup')
    with attested(run, 'opensearch') as (store, backend, manifest, resources):
        for case in cases(store, backend, manifest, resources):
            gate.require(case.index_identity() is None and not case.role_present() and not case.mapped() and
                         not any(store.root.glob(case.path.stem + '.*.cert')), 'OPENSEARCH_RESOURCES_REMAIN')
            case.deny(old_b, '/' + case.index + '/_search')
        release_docker(backend, resources)
        root = lc.ROOT / '.ws01-secrets' / run
        files = [path for path in material_paths(run).values() if path.is_relative_to(root)]
    for path in files:
        path.unlink()
    for directory in ('node', 'public'):
        (root / directory).rmdir()
    root.rmdir()
    print('OPENSEARCH_INDEX_ROLES_AND_CREDENTIALS_ABSENT', run, flush=True)


if __name__ == '__main__':
    exercise(sys.argv[1])
