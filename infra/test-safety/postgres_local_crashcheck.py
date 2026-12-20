"""Run process-kill recovery checks against an attested disposable Case."""
import asyncio
import json
from pathlib import Path
import sys

import asyncpg

from postgres_case import ADMIN, CONTROL, Binding, Case, PostgresCases, require
from postgres_local_provision import verifier
from postgres_local_runtime import read_password


async def service(run, case_id, system_id, control_oid):
    binding = Binding(run, system_id, int(control_oid))
    password = Path('/run/ws01/admin/bootstrap.password').read_text(encoding='ascii')
    case_password = read_password(Path('/run/ws01/case/password'))

    async def connect(database):
        return await asyncpg.connect(host='postgres', port=5432, database=database,
                                     user=ADMIN, password=password, timeout=5)

    async def provide(case):
        return verifier(case, case_password)

    return PostgresCases(binding, connect, provide), Case(run, case_id)


async def checkpoint(run, case_id, system_id, control_oid, stage):
    ops, case = await service(run, case_id, system_id, control_oid)
    original = ops.step

    async def pause(conn, identity, old, new, **oids):
        if new == stage:
            print('FAULT_READY ' + stage, flush=True)
            await asyncio.sleep(120)
        return await original(conn, identity, old, new, **oids)

    ops.step = pause
    if stage == 'DATABASE_CREATED':
        await ops.provision(case.case_id)
    else:
        await ops.cleanup(case.case_id)


async def kill_at(args, stage):
    proc = await asyncio.create_subprocess_exec(
        sys.executable, '-B', __file__, 'child', *args, stage,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        line = await asyncio.wait_for(proc.stdout.readline(), timeout=20)
        require(line == ('FAULT_READY ' + stage + '\n').encode(), 'CHECKPOINT_NOT_REACHED')
        proc.kill()
        await asyncio.wait_for(proc.wait(), timeout=10)
        require(proc.returncode != 0, 'CHILD_DID_NOT_TERMINATE')
        print(json.dumps({'checkpoint': stage, 'pid': proc.pid, 'exit': proc.returncode}), flush=True)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def recover(args, action):
    proc = await asyncio.create_subprocess_exec(
        sys.executable, '-B', __file__, action, *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
    require(proc.returncode == 0, 'RECOVERY_PROCESS_FAILED')
    result = json.loads(stdout)
    print(json.dumps({'recovery': action, 'pid': proc.pid, 'state': result['state'],
                      'database_oid': result['database_oid']}), flush=True)
    return result


async def run_checks(run, case_id, system_id, control_oid):
    args = (run, case_id, system_id, control_oid)
    ops, case = await service(*args)
    await kill_at(args, 'DATABASE_CREATED')
    async with ops.session(CONTROL, int(control_oid)) as conn:
        row = await ops.row(conn, case)
        database = await ops.database(conn, case)
        require(row['state'] == 'ROLES_CREATED' and database is not None and
                not database['datallowconn'] and database['owner'] == row['owner_oid'],
                'CREATE_RECOVERY_STATE_MISMATCH')
        created_oid = database['oid']
        print(json.dumps({'after_kill': 'CREATE_DATABASE', 'state': row['state'],
                          'database_oid': created_oid, 'owner_oid': row['owner_oid'],
                          'runtime_oid': row['runtime_oid']}), flush=True)
    ready = await recover(args, 'provision')
    require(ready['state'] == 'CASE_READY' and ready['database_oid'] == created_oid,
            'CREATE_RECOVERY_FAILED')
    repeated = await recover(args, 'provision')
    require(dict(repeated) == dict(ready), 'PROVISION_NOT_IDEMPOTENT')
    await kill_at(args, 'ROLE_CLEANUP')
    async with ops.session(CONTROL, int(control_oid)) as conn:
        row = await ops.row(conn, case)
        require(row['state'] == 'DATABASE_CLEANUP' and await ops.database(conn, case) is None,
                'DELETE_RECOVERY_STATE_MISMATCH')
        print(json.dumps({'after_kill': 'DROP_DATABASE', 'state': row['state'],
                          'database_absent': True, 'owner_oid': row['owner_oid'],
                          'runtime_oid': row['runtime_oid']}), flush=True)
    for attempt in (1, 2):
        await kill_at(args, 'CLEANUP_COMPLETED')
        async with ops.session(CONTROL, int(control_oid)) as conn:
            row = await ops.row(conn, case)
            owner = await ops.role(conn, case.owner)
            runtime = await ops.role(conn, case.runtime)
            require(row['state'] == 'ROLE_CLEANUP' and owner is not None and runtime is not None and
                    owner['oid'] == row['owner_oid'] and runtime['oid'] == row['runtime_oid'],
                    'ROLE_DELETE_ROLLBACK_MISMATCH')
            print(json.dumps({'after_kill': 'DROP_ROLES_BEFORE_COMMIT', 'attempt': attempt,
                              'state': row['state'], 'owner_oid': owner['oid'],
                              'runtime_oid': runtime['oid']}), flush=True)
    complete = await recover(args, 'cleanup')
    require(complete['state'] == 'CLEANUP_COMPLETED', 'CLEANUP_RECOVERY_FAILED')
    repeated = await recover(args, 'cleanup')
    require(dict(repeated) == dict(complete), 'CLEANUP_NOT_IDEMPOTENT')
    print(json.dumps({'result': 'PASS', 'case': case_id, 'database_oid': created_oid,
                      'state': complete['state']}), flush=True)


if __name__ == '__main__':
    try:
        require(len(sys.argv) in (6, 7), 'ARGUMENT_INVALID')
        if sys.argv[1] == 'child' and len(sys.argv) == 7:
            asyncio.run(checkpoint(*sys.argv[2:]))
        elif sys.argv[1] in ('provision', 'cleanup') and len(sys.argv) == 6:
            async def execute():
                ops, case = await service(*sys.argv[2:])
                row = await (ops.provision(case.case_id) if sys.argv[1] == 'provision'
                             else ops.cleanup(case.case_id))
                print(json.dumps(dict(row), default=str))
            asyncio.run(execute())
        else:
            require(sys.argv[1] == 'parent' and len(sys.argv) == 6, 'ARGUMENT_INVALID')
            asyncio.run(run_checks(*sys.argv[2:]))
    except Exception as error:
        print('CRASHCHECK_REFUSED ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
