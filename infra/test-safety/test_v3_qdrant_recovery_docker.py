"""Opt-in V3 host process termination on both sides of provider effects.

Run with a disposable RUN_READY Run and an unused Case-name prefix.
The optional third argument selects the provider (qdrant by default).
"""
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

import gate


ROOT = Path(__file__).resolve().parent
CHILD = """
import sys, time
import lifecycle
target, side, provider = sys.argv[1:4]
if provider == 'opensearch':
    from opensearch_case_lifecycle import OpenSearchCases as Cases
elif provider == 'qdrant':
    from qdrant_case_lifecycle import QdrantLifecycle as Cases
elif provider == 'minio':
    from minio_case_lifecycle import MinioCases as Cases
else:
    raise ValueError('Unknown provider')
sys.argv = ['lifecycle.py', *sys.argv[4:]]
original = Cases.boundary

def pause():
    print('FAULT_READY', flush=True)
    time.sleep(120)

def boundary(self, name, effect):
    if name == target and side == 'before':
        pause()
    original(self, name, effect)
    if name == target and side == 'after':
        pause()

Cases.boundary = boundary
raise SystemExit(lifecycle.main())
"""


def arguments(run, case, operation):
    return ['case', '--context', 'desktop-linux', '--run', run, '--case', case, operation]


def invoke(run, case, operation):
    result = subprocess.run([sys.executable, str(ROOT / 'lifecycle.py'), *arguments(run, case, operation)],
                            cwd=ROOT, capture_output=True, text=True, timeout=85)
    gate.require(result.returncode == 0, result.stderr.strip() or 'CASE_OPERATION_FAILED')
    return json.loads(result.stdout)


def terminate(run, case, operation, stage, side, concurrent, provider):
    command = [sys.executable, '-c', CHILD, stage, side, provider, *arguments(run, case, operation)]
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, text=True) as child:
        observed = []
        event = Event()

        def wait_for_checkpoint():
            observed.append(child.stdout.readline().strip())
            event.set()

        Thread(target=wait_for_checkpoint, daemon=True).start()
        try:
            gate.require(event.wait(85) and observed == ['FAULT_READY'], 'FAULT_NOT_REACHED')
            if concurrent:
                result = subprocess.run([sys.executable, str(ROOT / 'lifecycle.py'),
                                         *arguments(run, case, 'recover')],
                                        cwd=ROOT, capture_output=True, text=True, timeout=20)
                gate.require(result.returncode == 1 and 'RUN_LOCKED_OR_INTERRUPTED' in result.stderr,
                             'CONCURRENT_RECOVERY_NOT_REFUSED')
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
        gate.require(child.returncode != 0, 'PROCESS_NOT_KILLED')
        print(json.dumps(dict(case=case, stage=stage, side=side, killed_pid=child.pid,
                              exit_code=child.returncode, concurrent_refused=concurrent)), flush=True)


def run_checks(run, prefix, provider='qdrant'):
    gate.require(provider in ('qdrant', 'opensearch', 'minio'), 'CASE_PROVIDER_UNKNOWN')
    stages = ('create', 'configure') if provider == 'minio' else ('create',)
    for stage in (*stages, 'bind', 'issue', 'activate', 'revoke', 'cleanup'):
        case = prefix + '-' + stage
        operation, expected = {'revoke': ('revoke', 'REVOKED'),
                               'cleanup': ('cleanup', 'CLEANED')}.get(stage, ('provision', 'READY'))
        if operation != 'provision':
            invoke(run, case, 'provision')
        terminate(run, case, operation, stage, 'before', concurrent=stage == 'activate', provider=provider)
        terminate(run, case, 'recover', stage, 'after', concurrent=stage == 'cleanup', provider=provider)
        receipt = invoke(run, case, 'recover')
        gate.require(receipt['service'] == provider and receipt['state'] == expected,
                     'CASE_RECOVERY_STATE_MISMATCH')
        gate.require(invoke(run, case, 'recover') == receipt, 'CASE_RECOVERY_NOT_IDEMPOTENT')
        clean = receipt if expected == 'CLEANED' else invoke(run, case, 'cleanup')
        gate.require(clean['state'] == 'CLEANED', 'CASE_RECOVERY_CLEANUP_FAILED')
        print(json.dumps(dict(stage=stage, recovered=receipt, cleanup=clean)), flush=True)


if __name__ == '__main__':
    run_checks(*sys.argv[1:])
