"""Fault injection for disposable OpenSearch runs through the V3 CLI."""
from contextlib import ExitStack
import json
import subprocess
import sys
import time

import gate
import lifecycle as lc
from opensearch_v3 import SECURITY_INDEX, bootstrap_target, material_paths
from postgres_local_lock import run_lock
from test_v3_redis_restart_docker import ROOT, invoke, release_docker


CHILD = """
import sys, time
import gate
import lifecycle as lc
import opensearch_v3 as search
mode = sys.argv.pop(1)
original = search.OpenSearchHTTP.exec
def execute(self, action, args, data, timeout):
    if action == 'bootstrap':
        if mode == 'retry':
            print('BEFORE_IMPORT_DISPATCH', flush=True)
            time.sleep(120)
        if mode == 'partial':
            search.SHELL = search.SHELL.replace('-cd "$d/security"', '-f "$d/security/roles.yml" -t roles')
    try:
        result = original(self, action, args, data, timeout)
    except gate.Refused as error:
        if mode != 'partial' or action != 'bootstrap' or str(error) != 'OPENSEARCH_TRANSPORT_FAILED':
            raise
        # Reload can fail after the single document was written. The parent
        # must independently prove that exact partial inventory.
        result = b''
    if action == 'bootstrap' and mode == 'partial':
        print('PARTIAL_IMPORT_COMMITTED', flush=True)
        time.sleep(120)
    return result
search.OpenSearchHTTP.exec = execute
write = lc.ManifestStore.write
def checkpoint(self, manifest, *args, **kwargs):
    if mode == 'receipt' and manifest.get('opensearch_start') == 'SECURITY_READY':
        print('IMPORT_VERIFIED_BEFORE_RECEIPT', flush=True)
        time.sleep(120)
    return write(self, manifest, *args, **kwargs)
lc.ManifestStore.write = checkpoint
raise SystemExit(lc.main())
"""

PROCESSES = """
import glob
for path in glob.glob('/proc/[0-9]*/cmdline'):
    try:
        argv = open(path, 'rb').read().split(b'\\0')
    except OSError:
        continue
    if argv[0].endswith(b'/java') and b'org.opensearch.security.tools.SecurityAdmin' in argv:
        print(path.split('/')[2])
"""


def cli(*args, check=True):
    result = subprocess.run([sys.executable, 'lifecycle.py', *args, '--context', 'desktop-linux'],
                            cwd=ROOT, capture_output=True, text=True, timeout=180)
    if check:
        gate.require(result.returncode == 0, result.stderr.strip() or 'CLI_FAILED')
    return result


def start(run, check=True):
    return cli('start', '--run', run, '--authorize-start', check=check)


def interrupt(mode, run, cid):
    args = ['start', '--run', run, '--authorize-start', '--context', 'desktop-linux']
    with subprocess.Popen([sys.executable, '-c', CHILD, mode, *args],
                          cwd=ROOT, stdout=subprocess.PIPE, text=True) as child:
        try:
            if mode == 'during':
                deadline = time.monotonic() + 100
                docker = lc.Docker('desktop-linux', 'opensearch', run)
                state = 'created'
                while state == 'created':
                    gate.require(child.poll() is None and time.monotonic() < deadline, 'IMPORT_START_NOT_OBSERVED')
                    state = docker.call('inspect', '--format', '{{.State.Status}}', cid)
                    time.sleep(.15)
                gate.require(state == 'running', 'IMPORT_CONTAINER_NOT_RUNNING')
                while not (marker := docker.call('exec', cid, 'python3', '-c', PROCESSES)):
                    gate.require(child.poll() is None and time.monotonic() < deadline, 'IMPORT_PROCESS_NOT_OBSERVED')
                    time.sleep(.15)
            else:
                from threading import Event, Thread
                result, ready = [], Event()

                def observe():
                    result.append(child.stdout.readline().strip())
                    ready.set()

                Thread(target=observe, daemon=True).start()
                gate.require(ready.wait(120), 'IMPORT_CHECKPOINT_TIMEOUT')
                marker = result[0]
                gate.require(marker in ('BEFORE_IMPORT_DISPATCH', 'PARTIAL_IMPORT_COMMITTED',
                                        'IMPORT_VERIFIED_BEFORE_RECEIPT'), 'IMPORT_CHECKPOINT_MISSING')
                concurrent = start(run, check=False)
                gate.require('RUN_LOCKED_OR_INTERRUPTED' in concurrent.stderr, 'IMPORT_CONCURRENCY_FAILED')
            manifest = lc.ManifestStore().read(run)
            gate.require(manifest['opensearch_start'] == 'SECURITY_INITIALIZING', 'IMPORT_INTENT_NOT_DURABLE')
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
    print(json.dumps(dict(mode=mode, run=run, host_pid=child.pid, exit=child.returncode, checkpoint=marker,
                          cluster=manifest['opensearch_import_cluster'], container=cid)), flush=True)


def inspect_and_release(run, *, expected_partial=False, release=False, case=None):
    store = lc.ManifestStore()
    with ExitStack() as guards:
        lc.pin_state_root(guards, store)
        guards.enter_context(run_lock(store, run))
        manifest = store.read(run)
        backend = lc.Docker('desktop-linux', 'opensearch', run)
        lc.bind_inputs(guards, store, manifest, backend)
        resources = backend.snapshot()
        lc.require_same_resources(manifest['resources'], resources)
        lc.check_config_contract(manifest, backend)
        lc.verify_runtime(manifest, backend, resources)
        gate.require(backend.identity() == manifest['identity'] and
                     backend.secret_identities() == manifest['secret_identities'], 'TEST_RUN_IDENTITY_CHANGED')
        http, cluster = bootstrap_target(backend, resources['container_id'])
        expected_cluster = manifest.get('opensearch_import_cluster', manifest.get('opensearch_cluster'))
        gate.require(cluster == expected_cluster, 'TEST_CLUSTER_IDENTITY_CHANGED')
        status, response = http.request('GET', '/' + SECURITY_INDEX + '/_search?size=9&version=true',
                                        statuses=(200, 404), inspect=True)
        index = None
        if status == 200:
            _, metadata = http.request('GET', '/' + SECURITY_INDEX + '?flat_settings=true', inspect=True)
            index = metadata[SECURITY_INDEX]['settings']['index.uuid']
        if expected_partial:
            gate.require(status == 200 and [h['_id'] for h in response['hits']['hits']] == ['roles'],
                         'PARTIAL_TEST_RESOURCES_UNKNOWN')
        evidence = dict(run=run, container=resources['container_id'], network=resources['network_id'],
                        volume=resources['volume']['id'], directory=str(lc.ROOT / '.ws01-secrets' / run),
                        cluster=cluster, index=index, documents=[] if status == 404 else sorted(
                            (hit['_id'], hit['_version']) for hit in response['hits']['hits']))
        print(json.dumps(evidence), flush=True)
        if not release:
            return evidence
        if case is not None:
            gate.require(http.request('GET', '/' + case['index'], statuses=(404,))[0] == 404 and
                         all(http.request('GET', '/_plugins/_security/api/' + kind + '/' + case['role'],
                                          statuses=(404,))[0] == 404 for kind in ('roles', 'rolesmapping')) and
                         not list(store.root.glob(run + '.opensearch.bootstrap-r1.*.cert')),
                         'OPENSEARCH_TEST_CASE_RESOURCES_REMAIN')
        release_docker(backend, resources)
        root = lc.ROOT / '.ws01-secrets' / run
        files = [path for path in material_paths(run).values() if path.is_relative_to(root)]
    for path in files:
        path.unlink()
    for directory in ('node', 'public'):
        (root / directory).rmdir()
    root.rmdir()
    gate.require(not root.exists(), 'TEST_BOOTSTRAP_MATERIAL_REMAINS')


def exercise(mode):
    run = cli('prepare', '--service', 'opensearch').stdout.split()[0].split('=')[1]
    print(f'{mode} {run}', flush=True)
    cli('create-only', '--run', run)
    cid = lc.ManifestStore().read(run)['resources']['container_id']
    interrupt(mode, run, cid)
    if mode != 'during':
        before = inspect_and_release(run, expected_partial=mode == 'partial')
    if mode == 'partial':
        with ExitStack() as pool:
            from concurrent.futures import ThreadPoolExecutor
            results = list(pool.enter_context(ThreadPoolExecutor(2)).map(lambda _: start(run, check=False), range(2)))
        results.append(start(run, check=False))
        gate.require(all(result.returncode == 1 and any(reason in result.stderr for reason in (
            'OPENSEARCH_SECURITY_CONFIG_PARTIAL_OR_EXTRA', 'RUN_LOCKED_OR_INTERRUPTED')) for result in results)
            and 'OPENSEARCH_SECURITY_CONFIG_PARTIAL_OR_EXTRA' in results[-1].stderr,
            'PARTIAL_IMPORT_WAS_NOT_REFUSED')
        gate.require(lc.ManifestStore().read(run)['state'] == 'STARTING' and
                     inspect_and_release(run, expected_partial=True) == before, 'PARTIAL_IMPORT_WAS_MODIFIED')
        print([result.stderr.strip() for result in results], flush=True)
        denied = cli('case', '--run', run, '--case', 'bootstrap-r1', 'cleanup', check=False)
        gate.require(denied.returncode == 1 and 'RUN_STATE_INVALID' in denied.stderr,
                     'CLEANUP_AVAILABLE_WHILE_BOOTSTRAP_UNCERTAIN')
        inspect_and_release(run, expected_partial=True, release=True)
        return
    for _ in range(5):
        result = start(run, check=False)
        print(result.stdout.strip() or result.stderr.strip(), flush=True)
        if 'OPENSEARCH_SECURITY_IMPORT_ACTIVE' not in result.stderr:
            break
        time.sleep(3)
    gate.require(result.returncode == 0 and 'RUN_READY' in result.stdout, 'IMPORT_RECOVERY_FAILED')
    observed = inspect_and_release(run)
    if mode == 'receipt':
        gate.require(observed == before, 'COMMITTED_IMPORT_WAS_REPLAYED')
    gate.require('RUN_READY' in start(run).stdout and inspect_and_release(run) == observed,
                 'IMPORT_RECOVERY_NOT_IDEMPOTENT')
    case = invoke(run, 'bootstrap-r1', 'provision')
    invoke(run, 'bootstrap-r1', 'verify')
    invoke(run, 'bootstrap-r1', 'cleanup')
    inspect_and_release(run, release=True, case=case)


if __name__ == '__main__':
    gate.require(sys.argv[1] in ('receipt', 'during', 'retry', 'partial'), 'UNKNOWN_TEST_MODE')
    exercise(sys.argv[1])
