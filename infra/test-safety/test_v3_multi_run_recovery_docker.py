"""Opt-in FINAL-08-R1 checks against freshly allocated Docker projects."""
from hashlib import sha256
import json
import os
import secrets
import subprocess
import sys
from threading import Event, Thread

import gate
import lifecycle
import run_inputs
from postgres_local_entry import PROVISIONER_IMAGE, verify_bootstrap_acl
from postgres_v3_case import admin_query, receipt_oids
from test_v3_multi_run_docker import (
    ROOT, attested, bootstrap, cli, interrupted, remove_bootstrap, release_docker,
)
from v3_multi_run import SERVICES, component_ids


INIT_FAULT = """
import sys, time
import lifecycle
phase, service = sys.argv[1:3]
sys.argv = ['lifecycle.py', *sys.argv[3:]]
def stop(run, child):
    print(f'R1 {run} {child}', flush=True)
    time.sleep(180)
prepare = lifecycle.prepare
def prepare_checkpoint(actual, context, **kwargs):
    result = prepare(actual, context, **kwargs)
    if phase == 'prepare' and actual == service:
        stop(kwargs['parent'], result['run'])
    return result
lifecycle.prepare = prepare_checkpoint
mutation = lifecycle.Docker.mutation
def mutation_checkpoint(self, container_id=None):
    dispatch = mutation(self, container_id)
    def execute(mark):
        result = dispatch(mark)
        operation = 'start' if container_id else 'create'
        if phase == operation and self.service == service:
            stop(lifecycle.ManifestStore().read(self.run)['parent_run'], self.run)
        return result
    return execute
lifecycle.Docker.mutation = mutation_checkpoint
raise SystemExit(lifecycle.main())
"""


def command(*args, expected=0, program='lifecycle.py'):
    result = subprocess.run([sys.executable, str(ROOT / program), *args], cwd=ROOT,
                            capture_output=True, text=True, timeout=240)
    print(result.stdout.strip() or result.stderr.strip(), flush=True)
    gate.require(result.returncode == expected, 'R1_COMMAND_UNEXPECTED_RESULT')
    return result


def args(verb, *more):
    return (verb, '--context', 'desktop-linux', *more)


def crash(phase, service, argv, concurrent):
    store = lifecycle.ManifestStore()
    with subprocess.Popen([sys.executable, '-c', INIT_FAULT, phase, service, *argv],
                          cwd=ROOT, stdout=subprocess.PIPE, text=True) as proc:
        ready, event = Event(), []

        def read_checkpoint():
            event.append(proc.stdout.readline().strip())
            ready.set()

        Thread(target=read_checkpoint, daemon=True).start()
        try:
            gate.require(ready.wait(150) and event[0].startswith('R1 '), 'R1_CHECKPOINT_NOT_REACHED')
            _, run, child = event[0].split()
            parent = store.read(run)
            manifest = store.read(child)
            gate.require(manifest['state'] == {'prepare': 'PREPARED', 'create': 'CREATING',
                                              'start': 'STARTING'}[phase], 'R1_CHECKPOINT_STATE_INVALID')
            current = None
            if phase != 'prepare':
                current = lifecycle.Docker('desktop-linux', service, child).snapshot()
            result = command(*concurrent(run), expected=1)
            gate.require('RUN_LOCKED_OR_INTERRUPTED' in result.stderr, 'R1_LOCK_NOT_ENFORCED')
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
    print(json.dumps(dict(run=run, component=child, phase=phase, service=service,
                          state=manifest['state'], parent=parent['state'], pid=proc.pid,
                          exit=proc.returncode, resources=current)), flush=True)
    return run, child, current


def legacy(run, action, file_id=(1, 1), expected=0, system='1', oid='1'):
    store = lifecycle.ManifestStore()
    return command(run, 'legacy-a', action, '--manifest-sha256', sha256(store.path(run).read_bytes()).hexdigest(),
                   '--credential-volume', str(file_id[0]), '--credential-file-id', str(file_id[1]),
                   '--system-id', system, '--control-oid', oid, '--image-id', PROVISIONER_IMAGE,
                   program='postgres_local_entry.py', expected=expected)


def grouped():
    prepare = args('prepare', '--service', 'all', '--authorize-local-postgres')
    run, first, _ = crash('prepare', 'postgres', prepare, lambda run: (*prepare, '--run', run))
    store = lifecycle.ManifestStore()
    sealed = store.path(first).read_bytes()
    command(*prepare, '--run', run)
    gate.require(store.path(first).read_bytes() == sealed, 'R1_PREPARED_COMPONENT_REWRITTEN')
    bootstrap(run)
    create = args('create-only', '--run', run)
    _, child, created = crash('create', 'postgres', create, lambda _: create)
    command(*create)
    lifecycle.require_same_resources(created, store.read(child)['resources'])
    command(*create)
    start = args('start', '--run', run, '--authorize-start')
    for service in SERVICES:
        _, child, observed = crash('start', service, start, lambda _: start)
        gate.require(observed['state'] == 'running', 'R1_CHILD_DID_NOT_START')
    command(*start)
    command(*start)
    pg = component_ids(run)['postgres']
    for action in ('provision', 'cleanup'):
        gate.require('USE_PARENT_RUN' in legacy(pg, action, expected=1).stderr, 'R1_LEGACY_GATE_NOT_ENFORCED')
    original = cli(run, 'a', 'provision')['services']['postgres']
    cli(run, 'a', 'revoke')
    recovered = interrupted(run, 'a', 'rotate', 'postgres', [('a', 'recover')])['services']['postgres']
    gate.require(recovered['generation'] != original['generation'] and
                 receipt_oids(recovered) == receipt_oids(original) and
                 recovered['cluster'] == original['cluster'] and recovered['read_write'] and
                 recovered['old_password_denied'], 'R1_ROTATE_RECOVERY_IDENTITY_CHANGED')
    cli(run, 'a', 'cleanup')
    cli(run, 'a', 'recover')
    release(run)


def release(run):
    store = lifecycle.ManifestStore()
    for service, child in component_ids(run).items():
        with attested(child, service) as (_, backend, manifest, resources):
            gate.require(manifest['parent_run'] == run, 'R1_WRONG_COMPONENT')
            gate.require(not backend.call('ps', '-aq', '--filter', f'label=ws01.run={child}'), 'R1_HELPER_REMAINS')
            release_docker(backend, resources)
        remove_bootstrap(store, manifest, service)


def standalone():
    result = command(*args('prepare', '--service', 'postgres', '--authorize-local-postgres'))
    run = result.stdout.split()[0].split('=')[1]
    root = lifecycle.ROOT / '.ws01-secrets' / run
    directory = root / 'postgres'
    run_inputs.state_acl(root, create=True)
    subprocess.run(['icacls.exe', str(root), '/grant:r', '*S-1-5-18:(OI)(CI)F'],
                   capture_output=True, check=True, timeout=20)
    directory.mkdir()
    password = directory / 'bootstrap.password'
    with password.open('x', encoding='ascii') as stream:
        stream.write(secrets.token_hex(32))
        stream.flush()
        os.fsync(stream.fileno())
    verify_bootstrap_acl(directory, password)
    command(*args('create-only', '--run', run))
    command(*args('start', '--run', run, '--authorize-start'))
    run_inputs.state_acl(root / 'cases', create=True)
    identity = json.loads(command(run, 'legacy-a', program='postgres_local_credential.py').stdout)
    file_id = identity['volume'], identity['file_id']
    with attested(run, 'postgres') as (_, backend, _, resources):
        system, oid = admin_query(backend, resources['container_id'],
                                 'SELECT system_identifier, oid FROM pg_control_system(), pg_database '
                                 'WHERE datname=current_database()').split('|')
    legacy(run, 'initialize', file_id, system=system, oid=oid)
    legacy(run, 'provision', file_id, system=system, oid=oid)
    legacy(run, 'cleanup', file_id, system=system, oid=oid)
    from postgres_local_credential import pinned
    credential = root / 'cases' / 'legacy-a'
    with pinned(credential, run, 'legacy-a') as found:
        gate.require(found == file_id and {f.name for f in credential.iterdir()} ==
                     {'password', 'binding.key', 'binding.json'}, 'R1_UNKNOWN_CREDENTIAL_FILES')
    for name in ('password', 'binding.key', 'binding.json'):
        (credential / name).unlink()
    credential.rmdir()
    credential.parent.rmdir()
    with attested(run, 'postgres') as (store, backend, manifest, resources):
        release_docker(backend, resources)
    remove_bootstrap(store, manifest, 'postgres')


if __name__ == '__main__':
    {'grouped': grouped, 'standalone': standalone}[sys.argv[1]]()
