"""Opt-in host-crash matrix for an explicitly enrolled disposable PostgreSQL Run."""
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

import gate
from test_v3_qdrant_recovery_docker import arguments

ROOT = Path(__file__).resolve().parent
PROGRAM = """
import asyncio,sys
from pathlib import Path
sys.path.insert(0,"/opt/ws01")
from postgres_case import PostgresCases
from postgres_local_provision import main
async def boundary(self,name,side):
    marker = name + '-' + side
    print('SQL_CHECKPOINT '+marker,flush=True)
    for _ in range(240):
        if (Path('/dev/shm')/marker).exists():
            return
        await asyncio.sleep(.5)
    raise RuntimeError('CHECKPOINT_TIMEOUT')
PostgresCases.boundary = boundary
asyncio.run(main(*sys.argv[1:]))
"""
HOST = r"""
import json,sys,time
import lifecycle as lc
import postgres_v3_case as pg
import postgres_local_entry as entry
target,release,program=sys.argv[1:4]
sys.argv=['lifecycle.py',*sys.argv[4:]]
entry.PROGRAM=program
def pause():
    print('FAULT_READY',flush=True)
    time.sleep(120)
original_publish=pg.publish
def publish(root,path,data):
    initial=path.suffix=='.json' and json.loads(data).get('state')=='PROVISIONING'
    if initial and target=='intent-before': pause()
    original_publish(root,path,data)
    if initial and target=='intent-after': pause()
pg.publish=publish
original_create=pg.create
def create(*args):
    if target=='issue-before': pause()
    result=original_create(*args)
    if target=='issue-after': pause()
    return result
pg.create=create
original_complete=entry.Intent.complete
def complete(self,*args):
    if target=='receipt-before': pause()
    return original_complete(self,*args)
entry.Intent.complete=complete
original_validate=entry.validated_result
def validate(result,*args):
    return original_validate('\n'.join(line for line in result.splitlines()
                                      if not line.startswith('SQL_CHECKPOINT ')),*args)
entry.validated_result=validate
original_call=lc.Docker.call
def call(self,*args,**kwargs):
    if args[0]=='wait':
        cid=args[1]
        if release:
            original_call(self,'exec',cid,'touch','/dev/shm/'+release)
        if target.startswith('sql:'):
            for _ in range(100):
                lines=original_call(self,'logs',cid).splitlines()
                if 'SQL_CHECKPOINT '+target[4:] in lines: pause()
                time.sleep(.3)
            raise RuntimeError('SQL_CHECKPOINT_UNREACHED')
    return original_call(self,*args,**kwargs)
lc.Docker.call=call
raise SystemExit(lc.main())
"""


def invoke(run, case, op):
    result = subprocess.run([sys.executable, str(ROOT / 'lifecycle.py'), *arguments(run, case, op)],
                            cwd=ROOT, capture_output=True, text=True, timeout=100)
    gate.require(result.returncode == 0, result.stderr.strip() or 'CASE_FAILED')
    return json.loads(result.stdout)


def checkpoint(run, case, op, target, release='', *, concurrent=False):
    cmd = [sys.executable, '-c', HOST, target, release, PROGRAM, *arguments(run, case, op)]
    if not target:
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=100)
        gate.require(result.returncode == 0, result.stderr.strip() or 'RECOVERY_FAILED')
        return json.loads(result.stdout)
    with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, text=True) as child:
        event, result = Event(), []
        def read_checkpoint():
            result.append(child.stdout.readline().strip())
            event.set()
        Thread(target=read_checkpoint, daemon=True).start()
        try:
            gate.require(event.wait(90) and result == ['FAULT_READY'], 'FAULT_NOT_REACHED_' + target)
            if concurrent:
                other = subprocess.run([sys.executable, str(ROOT / 'lifecycle.py'),
                                        *arguments(run, case, 'recover')], cwd=ROOT,
                                       capture_output=True, text=True, timeout=20)
                gate.require(other.returncode == 1 and 'RUN_LOCKED_OR_INTERRUPTED' in other.stderr,
                             'CONCURRENT_RECOVERY_NOT_REFUSED')
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
        print(json.dumps(dict(case=case, checkpoint=target, killed_pid=child.pid,
                              concurrent_refused=concurrent)), flush=True)


def run_checks(run, case):
    for point, op in [('intent-before','provision'), ('intent-after','provision'),
                      ('issue-before','recover'), ('issue-after','recover')]:
        checkpoint(run, case, op, point)
    release = ''
    for stage in ('owner', 'runtime', 'database', 'bind', 'activate'):
        for side in ('before', 'after'):
            point = stage + '-' + side
            checkpoint(run, case, 'recover', 'sql:'+point, release, concurrent=point=='database-after')
            release = point
    provisioned = checkpoint(run, case, 'recover', '', release)
    gate.require(provisioned['state'] == 'CASE_READY' and invoke(run,case,'recover')['read_write'],
                 'PROVISION_RECOVERY_FAILED')
    checkpoint(run,case,'revoke','sql:revoke-before')
    checkpoint(run,case,'recover','sql:revoke-after','revoke-before')
    revoked = checkpoint(run,case,'recover','','revoke-after')
    gate.require(revoked['state']=='CASE_REVOKED', 'REVOKE_RECOVERY_FAILED')
    checkpoint(run,case,'cleanup','sql:cleanup-before')
    checkpoint(run,case,'recover','sql:cleanup-after','cleanup-before')
    checkpoint(run,case,'recover','receipt-before','cleanup-after')
    cleaned = checkpoint(run,case,'recover','')
    gate.require(cleaned['state']=='CLEANUP_COMPLETED' and invoke(run,case,'recover')==cleaned,
                 'CLEANUP_RECOVERY_FAILED')
    print(json.dumps(dict(provisioned=provisioned, revoked=revoked, cleaned=cleaned)),flush=True)


if __name__ == '__main__':
    run_checks(*sys.argv[1:])
