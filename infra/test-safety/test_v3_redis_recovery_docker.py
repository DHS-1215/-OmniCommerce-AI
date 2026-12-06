"""Opt-in host process termination checks using the V3 Case CLI.

Run explicitly with a fresh RUN_READY Redis Run and a fresh Case name:
    python test_v3_redis_recovery_docker.py RUN CASE
"""
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

import gate


ROOT = Path(__file__).resolve().parent
CHILD = """
import json, sys, time
import lifecycle, v3_case
target, side = sys.argv[1:3]
sys.argv = ['lifecycle.py', *sys.argv[3:]]
original = v3_case.publish
def pause():
    print('FAULT_READY', flush=True)
    time.sleep(90)
def publish(root, path, data):
    if path.suffix == '.json' and json.loads(data)['state'] == target:
        if side == 'before':
            pause()
        original(root, path, data)
        if side == 'after':
            pause()
    else:
        original(root, path, data)
v3_case.publish = publish
raise SystemExit(lifecycle.main())
"""


def run_checks(run, case):
    args = ['case', '--context', 'desktop-linux', '--run', run, '--case', case]

    def invoke(operation):
        return subprocess.run([sys.executable, str(ROOT / 'lifecycle.py'), *args, operation],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)

    for operation, target, side, expected in (
        ('provision', 'READY', 'before', 'READY'),
        ('revoke', 'REVOKED', 'before', 'REVOKED'),
        ('cleanup', 'CLEANED', 'before', 'CLEANED'),
    ):
        with subprocess.Popen([sys.executable, '-c', CHILD, target, side, *args, operation],
                              cwd=ROOT, stdout=subprocess.PIPE,
                              text=True) as victim:
            ready = Event()
            observed = []

            def wait_for_checkpoint():
                observed.append(victim.stdout.readline().strip())
                ready.set()

            Thread(target=wait_for_checkpoint, daemon=True).start()
            try:
                gate.require(ready.wait(60) and observed == ['FAULT_READY'], 'FAULT_NOT_REACHED')
                blocked = invoke('recover')
                gate.require(blocked.returncode == 1 and 'RUN_LOCKED_OR_INTERRUPTED' in blocked.stderr,
                             'CONCURRENT_OPERATION_NOT_REFUSED')
            finally:
                victim.kill()
                victim.wait(timeout=10)
            gate.require(victim.returncode != 0, 'FAULT_PROCESS_NOT_TERMINATED')
        recovered = invoke('recover')
        gate.require(recovered.returncode == 0, recovered.stderr.strip())
        receipt = json.loads(recovered.stdout)
        gate.require(receipt['state'] == expected, 'RECOVERY_STATE_MISMATCH')
        repeated = invoke('recover')
        gate.require(repeated.returncode == 0 and json.loads(repeated.stdout) == receipt,
                     'RECOVERY_NOT_IDEMPOTENT')
        print(json.dumps(dict(receipt, killed_pid=victim.pid, checkpoint=target, side=side,
                              concurrent='REFUSED')), flush=True)


if __name__ == '__main__':
    run_checks(*sys.argv[1:])
