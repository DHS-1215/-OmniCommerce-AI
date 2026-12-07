"""Verify restart and real pending-token expiry on a disposable Qdrant V3 Run."""
import json
import sys
import time

import gate
from qdrant_case_lifecycle import QdrantHTTP, QdrantLifecycle
from test_v3_qdrant_recovery_docker import terminate
from test_v3_redis_restart_docker import attested, invoke, release_docker, restart


def cases(store, backend, manifest, resources):
    container = resources['container_id']
    http = QdrantHTTP(backend, container, backend.env['WS01_TEST_QDRANT_API_KEY'])
    return [QdrantLifecycle(store.root, backend.run, container, name, http,
                            ttl=manifest.get('qdrant_test_ttl', 3600)) for name in ('a', 'b')]


def exercise(run):
    terminate(run, 'a', 'provision', 'activate', 'before', True, 'qdrant')
    with attested(run, 'qdrant') as (store, backend, manifest, resources):
        a, _ = cases(store, backend, manifest, resources)
        gate.require(a.record['state'] == 'ACTIVATING' and a.grant() == a.payload('inactive'),
                     'PENDING_GRANT_MISSING')
        previous, old_a, deadline = a.record['generation'], a.token(), a.record['issued'] + a.ttl
        print(json.dumps(dict(run=run, pending=a.record, grant=a.grant(), expires=deadline)), flush=True)
        a.deny(old_a, a.target)
    time.sleep(max(0, deadline - time.time() - 10))
    rb = invoke(run, 'b', 'provision')
    time.sleep(max(0, deadline - time.time() + 1))
    with attested(run, 'qdrant') as (store, backend, manifest, resources):
        a, _ = cases(store, backend, manifest, resources)
        a.deny(old_a, a.target)
        print(json.dumps(dict(run=run, expired_at=deadline, observed=time.time())), flush=True)
    ra = invoke(run, 'a', 'recover')
    gate.require(ra['state'] == 'READY' and ra['generation'] != previous and
                 ra['previous']['generation'] == previous, 'EXPIRED_GENERATION_REUSED')
    invoke(run, 'a', 'verify', 'b')
    invoke(run, 'b', 'verify', 'a')
    with attested(run, 'qdrant') as (store, backend, manifest, resources):
        a, b = cases(store, backend, manifest, resources)
        gate.require(b.grant() == b.payload('active') and b.record['generation'] == rb['generation'],
                     'PEER_GRANT_CHANGED')
        old_b = b.token()
        a.deny(old_a, a.target)
    invoke(run, 'b', 'revoke')
    with attested(run, 'qdrant') as (_, backend, manifest, resources):
        print(json.dumps(dict(run=run, **restart(backend, manifest, resources))), flush=True)
    gate.require(invoke(run, 'a', 'recover') == ra and invoke(run, 'b', 'recover')['state'] == 'REVOKED',
                 'RESTART_GRANT_CHANGED')
    with attested(run, 'qdrant') as (store, backend, manifest, resources):
        a, b = cases(store, backend, manifest, resources)
        a.deny(old_a, a.target)
        b.deny(old_b, b.target)
        a.deny(a.token(), b.target)
    restored_b = invoke(run, 'b', 'rotate')
    gate.require(restored_b['generation'] != rb['generation'], 'QDRANT_REVOKED_GENERATION_REUSED')
    invoke(run, 'a', 'verify', 'b')
    invoke(run, 'b', 'verify', 'a')
    for name in ('a', 'b'):
        invoke(run, name, 'cleanup')
    with attested(run, 'qdrant') as (store, backend, manifest, resources):
        a, b = cases(store, backend, manifest, resources)
        for case, old in ((a, old_a), (b, old_b)):
            gate.require(case.collection(case.identity().collection) is None and
                         case.collection(case.identity().registry) is None and
                         not case.credential.exists(), 'QDRANT_RESOURCES_REMAIN')
            case.deny(old, case.target)
        release_docker(backend, resources)
        bootstrap = store.root / (run + '.qdrant.key')
    bootstrap.unlink()
    print('QDRANT_COLLECTIONS_GRANTS_AND_CREDENTIALS_ABSENT', run, flush=True)


if __name__ == '__main__':
    exercise(sys.argv[1])
