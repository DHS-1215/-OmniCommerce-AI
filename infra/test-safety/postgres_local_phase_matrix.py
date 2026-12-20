"""Terminate independent Case processes at durable-transition boundaries."""
import asyncio
import json
from pathlib import Path
import sys

import asyncpg
from postgres_case import ADMIN, CONTROL, Binding, Case, PostgresCases, require
from postgres_local_provision import verifier
from postgres_local_runtime import read_password


PHASES = ('PROVISIONING', 'ROLES_CREATED', 'DATABASE_CREATED', 'PERMISSIONS_APPLIED',
          'CASE_READY', 'CLEANUP_INTENT', 'DATABASE_CLEANUP', 'ROLE_CLEANUP', 'CLEANUP_COMPLETED')


def make_service(run, case_id, system_id, oid):
    case = Case(run, case_id)
    admin = Path('/run/ws01/admin/bootstrap.password').read_text(encoding='ascii')
    password = read_password(Path('/run/ws01/credentials') / case_id / 'password')

    async def connect(database):
        return await asyncpg.connect(host='postgres', port=5432, database=database,
                                     user=ADMIN, password=admin, timeout=5)

    async def provide(identity):
        return verifier(identity, password)

    return PostgresCases(Binding(run, system_id, int(oid)), connect, provide), case


async def child(run, case_id, system_id, oid, action, phase, side):
    ops, case = make_service(run, case_id, system_id, oid)
    original_step, original_row = ops.step, ops.row
    original_database_check = ops.check_database

    async def pause():
        print('CHECKPOINT_READY', flush=True)
        await asyncio.sleep(120)

    async def row(conn, identity):
        value = await original_row(conn, identity)
        if phase == 'PROVISIONING' and side == 'before' and value is None:
            await pause()
        if phase == 'PROVISIONING' and side == 'after' and value is not None and value['state'] == 'PROVISIONING':
            await pause()
        return value

    async def step(conn, identity, old, new, **values):
        if new == phase and side == 'before':
            await pause()
        result = await original_step(conn, identity, old, new, **values)
        if new == phase and side == 'after':
            await pause()
        return result

    async def check_database(conn, identity, record, live, **kwargs):
        result = await original_database_check(conn, identity, record, live, **kwargs)
        if phase == 'ACTIVE_SESSIONS' and not live:
            await pause()
        return result

    ops.row, ops.step = row, step
    ops.check_database = check_database
    result = await (ops.provision(case.case_id) if action == 'provision' else ops.cleanup(case.case_id))
    if phase in ('CASE_READY', 'CLEANUP_COMPLETED') and side == 'committed':
        await pause()
    print(json.dumps({'state': result['state']}), flush=True)


async def execute(args, action):
    ops, case = make_service(*args)
    row = await (ops.provision(case.case_id) if action == 'provision' else ops.cleanup(case.case_id))
    print(json.dumps({'state': row['state'], 'database_oid': row['database_oid'],
                      'owner_oid': row['owner_oid'], 'runtime_oid': row['runtime_oid']}), flush=True)


async def invoke(args, action):
    proc = await asyncio.create_subprocess_exec(
        sys.executable, '-B', __file__, 'execute', *args, action,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    stdout, _ = await asyncio.wait_for(proc.communicate(), 60)
    require(proc.returncode == 0, 'RECOVERY_PROCESS_FAILED')
    return json.loads(stdout)


async def hold(run, case_id, system_id, oid):
    ops, case = make_service(run, case_id, system_id, oid)
    password = read_password(Path('/run/ws01/credentials') / case_id / 'password')
    conn = await asyncpg.connect(host='postgres', port=5432, database=case.db,
                                 user=case.runtime, password=password, timeout=5)
    try:
        print('SESSION_READY', flush=True)
        await asyncio.sleep(120)
    finally:
        await conn.close()


async def active_test(run, case_id, system_id, oid):
    args = (run, case_id, system_id, oid)
    ops, case = make_service(*args)
    ready = await invoke(args, 'provision')
    holder = await asyncio.create_subprocess_exec(
        sys.executable, '-B', __file__, 'hold', *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        require(await asyncio.wait_for(holder.stdout.readline(), 15) == b'SESSION_READY\n',
                'SESSION_START_FAILED')
        child_proc = await asyncio.create_subprocess_exec(
            sys.executable, '-B', __file__, 'child', *args, 'cleanup', 'ACTIVE_SESSIONS', 'after',
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            require(await asyncio.wait_for(child_proc.stdout.readline(), 15) == b'CHECKPOINT_READY\n',
                    'CHECKPOINT_NOT_REACHED')
            child_proc.kill()
            await asyncio.wait_for(child_proc.wait(), 10)
            async with ops.session(CONTROL, int(oid)) as conn:
                row = await ops.row(conn, case)
                sessions = await conn.fetch('SELECT usesysid::bigint FROM pg_stat_activity WHERE datid::bigint=$1',
                                            row['database_oid'])
                require(row['state'] == 'CLEANUP_INTENT' and len(sessions) == 1 and
                        sessions[0]['usesysid'] == row['runtime_oid'], 'SESSION_STATE_MISMATCH')
            retry = await asyncio.create_subprocess_exec(
                sys.executable, '-B', __file__, 'execute', *args, 'cleanup',
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            _, error = await asyncio.wait_for(retry.communicate(), 30)
            require(retry.returncode != 0 and b'PHASE_MATRIX_REFUSED Refused' in error,
                    'ACTIVE_SESSION_NOT_REJECTED')
            print(json.dumps({'phase': 'ACTIVE_SESSION', 'state': row['state'],
                              'killed_pid': child_proc.pid, 'exit': child_proc.returncode,
                              'session_pid': holder.pid, 'recovery_exit': retry.returncode,
                              'database_oid': row['database_oid'], 'runtime_oid': row['runtime_oid']}),
                  flush=True)
        finally:
            if child_proc.returncode is None:
                child_proc.kill()
                await child_proc.wait()
    finally:
        if holder.returncode is None:
            holder.terminate()
            await holder.wait()
    result = await invoke(args, 'cleanup')
    require(result['state'] == 'CLEANUP_COMPLETED' and result['database_oid'] == ready['database_oid'],
            'CLEANUP_FAILED')
    require(await invoke(args, 'cleanup') == result, 'RECOVERY_NOT_IDEMPOTENT')
    print(json.dumps({'phase': 'ACTIVE_SESSION_DRAINED', 'state': result['state']}), flush=True)


async def run_matrix(run, prefix, system_id, oid):
    # Each independent Case receives its own externally generated password file.
    scenarios = [('PROVISIONING', 'before'), ('PROVISIONING', 'after')]
    scenarios += [(phase, side) for phase in PHASES[1:] for side in ('before', 'after')]
    scenarios += [('CASE_READY', 'committed'), ('CLEANUP_COMPLETED', 'committed')]
    for number, (phase, side) in enumerate(scenarios):
        case_id = prefix + str(number)
        args = (run, case_id, system_id, oid)
        ops, case = make_service(*args)
        action = 'provision' if PHASES.index(phase) <= PHASES.index('CASE_READY') else 'cleanup'
        if action == 'cleanup':
            ready = await invoke(args, 'provision')
            require(ready['state'] == 'CASE_READY', 'SETUP_FAILED')
        proc = await asyncio.create_subprocess_exec(
            sys.executable, '-B', __file__, 'child', *args, action, phase, side,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), 30)
            require(line == b'CHECKPOINT_READY\n', 'CHECKPOINT_NOT_REACHED')
            proc.kill()
            await asyncio.wait_for(proc.wait(), 10)
            require(proc.returncode != 0, 'CHILD_DID_NOT_TERMINATE')
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        async with ops.session(CONTROL, int(oid)) as conn:
            row = await ops.row(conn, case)
            db = await ops.database(conn, case)
            observed = {'state': row['state'] if row else None,
                        'database_oid': db['oid'] if db else None,
                        'owner_oid': row['owner_oid'] if row else None,
                        'runtime_oid': row['runtime_oid'] if row else None}
        recovered = await invoke(args, action)
        repeated = await invoke(args, action)
        require(recovered == repeated, 'RECOVERY_NOT_IDEMPOTENT')
        if action == 'provision':
            require(recovered['state'] == 'CASE_READY', 'RECOVERY_STATE_INVALID')
            cleaned = await invoke(args, 'cleanup')
            require(cleaned['state'] == 'CLEANUP_COMPLETED', 'CLEANUP_FAILED')
        else:
            require(recovered['state'] == 'CLEANUP_COMPLETED', 'RECOVERY_STATE_INVALID')
        print(json.dumps({'case': case_id, 'phase': phase, 'side': side, 'killed_pid': proc.pid,
                          'exit': proc.returncode, 'observed': observed, 'recovery': recovered}, sort_keys=True),
              flush=True)


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'child' and len(sys.argv) == 9:
            asyncio.run(child(*sys.argv[2:]))
        elif sys.argv[1] == 'execute' and len(sys.argv) == 7:
            asyncio.run(execute(tuple(sys.argv[2:6]), sys.argv[6]))
        elif sys.argv[1] == 'hold' and len(sys.argv) == 6:
            asyncio.run(hold(*sys.argv[2:]))
        elif sys.argv[1] == 'active' and len(sys.argv) == 6:
            asyncio.run(active_test(*sys.argv[2:]))
        elif sys.argv[1] == 'matrix' and len(sys.argv) == 6:
            asyncio.run(run_matrix(*sys.argv[2:]))
        else:
            raise ValueError('ARGUMENT_INVALID')
    except Exception as error:
        print('PHASE_MATRIX_REFUSED ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
