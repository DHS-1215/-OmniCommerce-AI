"""Verify simultaneous database and helper termination in a disposable V3 Run."""
import json
import subprocess
import sys
from threading import Event, Thread
import time

import gate
import lifecycle as lc
from postgres_case import Case
from postgres_local_entry import verify_bootstrap_acl
from postgres_v3_case import admin_query
from test_v3_postgres_recovery_docker import HOST, PROGRAM, arguments
from test_v3_redis_restart_docker import ROOT, attested, invoke, release_docker
from v3_case import read


PROGRAM = PROGRAM.replace("    print('SQL_CHECKPOINT", "    if marker != 'database-after': return\n    print('SQL_CHECKPOINT")


def interrupt(run):
    args = [sys.executable, '-c', HOST, 'sql:database-after', '', PROGRAM, *arguments(run, 'a', 'provision')]
    with subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, text=True) as child:
        ready, statuses = Event(), []

        def observe():
            statuses.append(child.stdout.readline().strip())
            ready.set()

        Thread(target=observe, daemon=True).start()
        try:
            gate.require(ready.wait(90) and statuses == ['FAULT_READY'], 'POSTGRES_DATABASE_FAULT_NOT_REACHED')
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
    return child.pid


def identities(backend, cid, case):
    value = admin_query(backend, cid, f"SELECT d.oid, d.datdba, r.oid FROM pg_database d, pg_roles r "
                                     f"WHERE d.datname='{case.db}' AND r.rolname='{case.runtime}'")
    return tuple(map(int, value.split('|')))


def exercise(run):
    b = invoke(run, 'b', 'provision')
    invoke(run, 'b', 'revoke')
    active = invoke(run, 'b', 'rotate')
    gate.require(active['generation'] != b['generation'], 'POSTGRES_GENERATION_UNCHANGED')
    pid = interrupt(run)
    case = Case(run, 'a')
    with attested(run, 'postgres') as (store, backend, manifest, resources):
        gate.require(manifest.get('postgres_local_cases') is True, 'POSTGRES_TEST_RUN_NOT_ENROLLED')
        row = json.loads(read(store.root, store.root / (run + '.postgres.' + case.key + '.json')))
        pending = json.loads(read(store.root, store.root / (run + '.local-intent.json')))
        cid, hid = resources['container_id'], pending['container_id']
        gate.require(row['state'] == 'PROVISIONING' and pending['state'] == 'CREATED' and
                     pending['action'] == 'provision' and pending['case'] == 'a' and
                     pending['network'] == resources['network_id'] and lc.HEX64.fullmatch(hid),
                     'POSTGRES_HELPER_INTENT_MISMATCH')
        helper = json.loads(backend.call('inspect', '--type', 'container', hid))[0]
        labels = helper['Config']['Labels']
        gate.require(helper['Id'] == hid and helper['Image'] == pending['image'] and
                     labels.get('ws01.run') == run and labels.get('ws01.role') == 'local-provisioner' and
                     labels.get('ws01.batch') == pending['batch'] and helper['State']['Running'] and
                     set(n['NetworkID'] for n in helper['NetworkSettings']['Networks'].values()) ==
                     {resources['network_id']}, 'POSTGRES_HELPER_IDENTITY_MISMATCH')
        before = identities(backend, cid, case)
        output = backend.call('kill', '--signal', 'KILL', cid, hid)
        gate.require(set(output.splitlines()) == {cid, hid}, 'POSTGRES_KILL_INCOMPLETE')
        for identity in (cid, hid):
            gate.require(backend.call('wait', identity) == '137', 'POSTGRES_CRASH_EXIT_UNKNOWN')
        print(json.dumps(dict(run=run, host_pid=pid, boundary='database-after', container=cid, helper=hid,
                              exit_codes=[137, 137], host=row, intent=pending, database_owner_runtime=before)),
              flush=True)
        gate.require(backend.call('start', cid) == cid, 'POSTGRES_RESTART_TARGET_UNKNOWN')
        deadline = time.monotonic() + 75
        while backend.call('inspect', '--format', '{{.State.Health.Status}}', cid) != 'healthy':
            gate.require(time.monotonic() < deadline, 'POSTGRES_RESTART_NOT_READY')
            time.sleep(.5)
        lc.require_same_resources(resources, backend.snapshot())
    result = subprocess.run([sys.executable, '-c', HOST, '', '', PROGRAM, *arguments(run, 'a', 'recover')],
                            cwd=ROOT, capture_output=True, text=True, timeout=100)
    gate.require(result.returncode == 0, result.stderr.strip() or 'POSTGRES_HELPER_RECOVERY_FAILED')
    recovered = json.loads(result.stdout)
    gate.require(recovered['state'] == 'CASE_READY' and recovered['generation'] == row['generation'] and
                 tuple(recovered[key] for key in ('database_oid', 'owner_oid', 'runtime_oid')) == before,
                 'POSTGRES_RECOVERY_IDENTITY_CHANGED')
    print(json.dumps(dict(recovered=recovered)), flush=True)
    invoke(run, 'a', 'recover')
    invoke(run, 'a', 'verify', 'b')
    verified_b = invoke(run, 'b', 'verify', 'a')
    gate.require(verified_b['generation'] == active['generation'] and verified_b['old_password_denied'],
                 'POSTGRES_OLD_PASSWORD_ACCEPTED')
    for name in ('a', 'b'):
        invoke(run, name, 'cleanup')
    with attested(run, 'postgres') as (store, backend, manifest, resources):
        for name in ('a', 'b'):
            owned = Case(run, name)
            observed = admin_query(
                backend, cid,
                f"SELECT (SELECT count(*) FROM pg_database WHERE datname='{owned.db}'),"
                f"(SELECT count(*) FROM pg_roles WHERE rolname IN ('{owned.runtime}','{owned.owner}')),"
                f"(SELECT count(*) FROM pg_stat_activity WHERE datname='{owned.db}' "
                f"OR usename IN ('{owned.runtime}','{owned.owner}'))")
            gate.require(observed == '0|0|0' and
                         not (store.root / (run + '.postgres.' + owned.key + '.credentials')).exists(),
                         'POSTGRES_RESOURCES_REMAIN')
        gate.require(not (store.root / (run + '.local-intent.json')).exists(), 'POSTGRES_HELPER_INTENT_REMAINS')
        bootstrap = lc.ROOT / '.ws01-secrets' / run / 'postgres/bootstrap.password'
        verify_bootstrap_acl(bootstrap.parent, bootstrap, allow_protected=True)
        release_docker(backend, resources)
    bootstrap.unlink()
    bootstrap.parent.rmdir()
    bootstrap.parent.parent.rmdir()
    print('POSTGRES_DATABASES_ROLES_SESSIONS_AND_CREDENTIALS_ABSENT', run, flush=True)


if __name__ == '__main__':
    exercise(sys.argv[1])
