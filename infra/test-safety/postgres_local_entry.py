"""Run one local PostgreSQL Case operation after host and container attestation."""
import argparse
from contextlib import ExitStack, nullcontext
import json
import os
from pathlib import Path
import re
import secrets
import sys

import win32api
import win32con
import win32security

import gate
import lifecycle
import run_inputs
from postgres_local_attestation import verified_run
from postgres_local_intent import Intent


PROGRAM = ('import asyncio,sys;sys.path.insert(0,"/opt/ws01");'
           'from postgres_local_provision import main;asyncio.run(main(*sys.argv[1:]))')
FILES = ('postgres_case.py', 'postgres_local_provision.py', 'postgres_local_runtime.py')
USER = '65532:65532'
PROVISIONER_IMAGE = 'sha256:cfadd58f168531f4a2843807ba1619aeb4f37214d9fcab0d726966f25637415d'


def require_no_unresolved_helpers(backend, run):
    for role in ('local-provisioner', 'local-runtime'):
        existing = backend.call('ps', '-aq', '--no-trunc',
                                '--filter', 'label=ws01.run=' + run,
                                '--filter', 'label=ws01.role=' + role)
        gate.require(not existing, 'UNRESOLVED_HELPER_REQUIRES_REVIEW')


def validated_result(result, action, case_id, system_id, control_oid):
    if action == 'runtime':
        gate.require(result == 'CASE_RUNTIME_IDENTITY_OK', 'HELPER_OUTPUT_INVALID')
        return result
    try:
        payload = json.loads(result)
    except (ValueError, TypeError):
        raise gate.Refused('HELPER_OUTPUT_INVALID') from None
    if action == 'verify':
        gate.require(type(payload) is dict and payload.get('case') == case_id and
                     set(payload) == {'case', 'state', 'read_write', 'peer_denied', 'old_password_denied'} and
                     payload.get('state') == 'VERIFIED' and payload.get('read_write') is True and
                     type(payload.get('old_password_denied')) is bool,
                     'HELPER_OUTPUT_INVALID')
        return json.dumps(payload, sort_keys=True, separators=(',', ':'))
    if action == 'initialize':
        gate.require(payload == {'state': 'INITIALIZED', 'system_id': system_id,
                                 'control_oid': control_oid}, 'HELPER_OUTPUT_INVALID')
    else:
        expected = {'provision': 'CASE_READY', 'rotate': 'CASE_READY', 'revoke': 'CASE_REVOKED',
                    'cleanup': 'CLEANUP_COMPLETED'}[action]
        gate.require(type(payload) is dict and payload.get('case') == case_id and
                     payload.get('state') == expected and
                     set(payload) <= {'case', 'state', 'database_oid', 'owner_oid', 'runtime_oid', 'session_terminated'} and
                     all(type(payload[key]) is int and payload[key] > 0
                         for key in ('database_oid', 'owner_oid', 'runtime_oid')),
                     'HELPER_OUTPUT_INVALID')
    return json.dumps(payload, sort_keys=True, separators=(',', ':'))


def clear_intent(intent, record):
    run_inputs.state_acl(intent.root, intent.path)
    with run_inputs.guard(intent.path):
        gate.require(json.loads(intent.path.read_bytes()) == record, 'INTENT_CHANGED')
    intent.path.unlink()


def verify_bootstrap_acl(directory, password, *, allow_protected=False):
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        owner = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        expected = {win32security.ConvertSidToStringSid(owner), 'S-1-5-18'}
    finally:
        token.Close()
    for path, flags in ((directory, 0x13), (password, 0x10)):
        run_inputs.check_path(path)
        sd = win32security.GetFileSecurity(str(path), 5)
        acl = sd.GetSecurityDescriptorDacl()
        gate.require(sd.GetSecurityDescriptorOwner() == owner and acl is not None and
                     acl.GetAceCount() == 2, 'BOOTSTRAP_ACL_INVALID')
        trustees = set()
        for index in range(acl.GetAceCount()):
            header, mask, sid = acl.GetAce(index)
            allowed = {(0, flags)}
            if allow_protected and path == directory and sd.GetSecurityDescriptorControl()[0] & 0x1000:
                allowed.add((0, 3))
            gate.require(header in allowed and mask == 0x1F01FF, 'BOOTSTRAP_ACL_INVALID')
            trustees.add(win32security.ConvertSidToStringSid(sid))
        gate.require(trustees == expected, 'BOOTSTRAP_ACL_INVALID')


def inspect_helper(backend, container_id, case, image_id, network_id, command, sources,
                   role='local-provisioner', batch=None):
    gate.require(bool(lifecycle.HEX64.fullmatch(container_id)), 'HELPER_ID_INVALID')
    raw = json.loads(backend.call('inspect', '--type', 'container', container_id))
    gate.require(isinstance(raw, list) and len(raw) == 1, 'HELPER_INSPECT_INVALID')
    target = raw[0]
    image = json.loads(backend.call('image', 'inspect', image_id))
    gate.require(isinstance(image, list) and len(image) == 1 and image[0]['Id'] == image_id,
                 'HELPER_IMAGE_CHANGED')
    config, host = target['Config'], target['HostConfig']
    labels = config['Labels']
    gate.require(target['Id'] == container_id and target['Image'] == image_id and
                 labels.get('ws01.run') == case.run and labels.get('ws01.case') == case.case_id and
                 labels.get('ws01.role') == role and config['User'] == USER and
                 config['Cmd'] == command and not config['Entrypoint'] and
                 config['Env'] == image[0]['Config']['Env'] and not config['Tty'] and
                 not config['OpenStdin'], 'HELPER_CONFIG_INVALID')
    if batch is not None:
        gate.require(labels.get('ws01.batch') == batch, 'HELPER_BATCH_MISMATCH')
    gate.require(host['NetworkMode'] == network_id and host['ReadonlyRootfs'] and not host['Privileged'] and
                 not host.get('PortBindings') and not host.get('Devices') and not host.get('CapAdd') and
                 set(host.get('CapDrop') or ()) == {'ALL'} and
                 set(host.get('SecurityOpt') or ()) in ({'no-new-privileges'}, {'no-new-privileges:true'}),
                 'HELPER_SECURITY_INVALID')
    networks = target['NetworkSettings']['Networks']
    network_name = case.run + '_test_data'
    gate.require(set(networks) == {network_name} and
                 networks[network_name]['NetworkID'] in ('', network_id), 'HELPER_NETWORK_MISMATCH')
    mounts = target['Mounts']
    gate.require(len(mounts) == len(sources), 'HELPER_MOUNT_MISMATCH')
    for mount in mounts:
        expected = sources.get(mount['Destination'])
        gate.require(expected is not None and mount['Type'] == 'bind' and not mount['RW'] and
                     helper_source_matches(mount['Source'], expected), 'HELPER_MOUNT_MISMATCH')
    return target['State']['Status']


def helper_source_matches(actual, expected):
    if gate.same_path(actual, expected):
        return True
    if not expected.is_relative_to(lifecycle.MANIFEST_DIR) or not isinstance(actual, str):
        return False
    prefix = '/run/desktop/mnt/host/c/'
    if actual.startswith(prefix):
        parts = actual[len(prefix):].split('/')
        if any(not p or p in ('.', '..') or '\\' in p or ':' in p for p in parts):
            return False
        candidate = Path('C:/').joinpath(*parts)
    elif re.fullmatch(r'[cC]:[\\/][^:]+', actual):
        candidate = Path(actual)
    else:
        return False
    return ('..' not in candidate.parts and
            os.path.normcase(str(candidate)) == os.path.normcase(str(expected)) and
            os.path.samefile(candidate, expected))


def execute(run, case_id, action, manifest_sha256, credential_identity, system_id, control_oid, image_id,
            *, recover=False, checked=None, peer=None, retired=None, expected_oids=None):
    gate.require(action in ('initialize', 'provision', 'cleanup', 'runtime', 'verify', 'revoke', 'rotate'),
                 'ACTION_INVALID')
    gate.require(bool(re.fullmatch(r'[0-9]{1,20}', system_id)) and control_oid > 0 and
                 image_id == PROVISIONER_IMAGE, 'HELPER_IDENTITY_INVALID')
    context = (verified_run(run, case_id, manifest_sha256, credential_identity)
               if checked is None else nullcontext(checked))
    with context as (case, password, backend, verify):
        with ExitStack() as guards:
            bootstrap = lifecycle.ROOT / '.ws01-secrets' / run / 'postgres' / 'bootstrap.password'
            if action in ('runtime', 'verify'):
                sources = {'/run/ws01/case/password': password}
                files = ('postgres_case.py', 'postgres_local_runtime.py')
                program = ('import sys;sys.path.insert(0,"/opt/ws01");'
                           'from postgres_local_runtime import main;raise SystemExit(main())')
                command = ['python', '-I', '-B', '-c', program, run, case_id, case.db, case.runtime]
                if action == 'verify':
                    gate.require(isinstance(expected_oids, tuple) and len(expected_oids) == 2 and
                                 all(type(oid) is int and oid > 0 for oid in expected_oids),
                                 'POSTGRES_EXPECTED_OIDS_MISSING')
                    files += ('postgres_local_acceptance.py',)
                    command = ['python', '-I', '-B', '-c',
                               'import asyncio,sys;sys.path.insert(0,"/opt/ws01");'
                               'from postgres_local_acceptance import v3_verify;asyncio.run(v3_verify(*sys.argv[1:]))',
                               run, case_id, peer or '', *map(str, expected_oids)]
                    if retired is not None:
                        sources['/run/ws01/case/retired'] = retired
                role = 'local-runtime'
            else:
                run_inputs.pin_parents(guards, bootstrap)
                guards.enter_context(run_inputs.guard(bootstrap.absolute()))
                verify_bootstrap_acl(bootstrap.parent, bootstrap, allow_protected=checked is not None)
                sources = {'/run/ws01/admin/bootstrap.password': bootstrap,
                           f'/run/ws01/credentials/{case_id}/password': password}
                files = FILES
                command = ['python', '-I', '-B', '-c', PROGRAM, run, action, system_id, str(control_oid), case_id]
                if checked is not None:
                    command.append('v3-local')
                role = 'local-provisioner'
            for name in files:
                path = (Path(__file__).parent / name).absolute()
                guards.enter_context(run_inputs.guard(path))
                sources['/opt/ws01/' + name] = path
            verify()
            image_info = json.loads(backend.call('image', 'inspect', image_id))
            gate.require(len(image_info) == 1 and image_info[0]['Id'] == image_id, 'HELPER_IMAGE_CHANGED')
            network_id = backend.snapshot()['network_id']
            intent = Intent(lifecycle.MANIFEST_DIR, run)
            if recover:
                record = intent.read(case_id, action, image_id, network_id)
                batch = record['batch']
            else:
                require_no_unresolved_helpers(backend, run)
                batch = secrets.token_hex(16)
                record = intent.begin(case_id, batch, action, image_id, network_id)
            name = run + '-local-' + batch
            args = ['create', '--pull=never', '--user', USER, '--read-only', '--cap-drop', 'ALL',
                    '--security-opt', 'no-new-privileges', '--label', 'ws01.run=' + run,
                    '--label', 'ws01.case=' + case_id, '--label', 'ws01.role=' + role,
                    '--label', 'ws01.batch=' + batch, '--name', name, '--network', network_id]
            for dest, src in sources.items():
                args.extend(['--mount', f'type=bind,src={src},dst={dest},readonly'])
            args.extend([image_id, *command])
            if recover:
                found = backend.call('ps', '-aq', '--no-trunc',
                                     '--filter', 'label=ws01.run=' + run,
                                     '--filter', 'label=ws01.batch=' + batch).splitlines()
                gate.require(len(found) <= 1, 'HELPER_RECOVERY_UNKNOWN')
                if not found:
                    if record['state'] == 'CREATE_INTENT' and checked is not None:
                        require_no_unresolved_helpers(backend, run)
                        verify()
                        found = [backend.call(*args)]
                if not found:
                    gate.require(record['state'] == 'COMPLETED', 'HELPER_RECOVERY_UNKNOWN')
                    still_present = backend.call('ps', '-aq', '--no-trunc',
                                                 '--filter', 'id=' + record['container_id']).splitlines()
                    gate.require(not still_present, 'HELPER_ID_CHANGED')
                    require_no_unresolved_helpers(backend, run)
                    result = validated_result(record['result'], action, case_id, system_id, control_oid)
                    gate.require(result == record['result'], 'INTENT_RESULT_INVALID')
                    verify()
                    clear_intent(intent, record)
                    return result
                gate.require(bool(lifecycle.HEX64.fullmatch(found[0])), 'HELPER_RECOVERY_UNKNOWN')
                container_id = found[0]
                gate.require(record['container_id'] in (None, container_id), 'HELPER_ID_CHANGED')
                for other_role in ('local-provisioner', 'local-runtime'):
                    others = backend.call('ps', '-aq', '--no-trunc',
                                          '--filter', 'label=ws01.run=' + run,
                                          '--filter', 'label=ws01.role=' + other_role).splitlines()
                    gate.require(set(others) <= {container_id}, 'UNRESOLVED_HELPER_REQUIRES_REVIEW')
                inspect_helper(backend, container_id, case, image_id, network_id, command, sources, role, batch)
                if record['state'] == 'CREATE_INTENT':
                    record = intent.register(record, container_id)
            else:
                container_id = backend.call(*args)
                gate.require(bool(lifecycle.HEX64.fullmatch(container_id)), 'HELPER_CREATION_UNKNOWN')
                record = intent.register(record, container_id)
            if checked is None:
                print('HELPER_REGISTERED ' + container_id, flush=True)
            state = inspect_helper(backend, container_id, case, image_id, network_id,
                                   command, sources, role, batch)
            gate.require(state in ('created', 'running', 'exited'), 'HELPER_STATE_UNKNOWN')
            verify()
            replayable = recover and checked is not None and role == 'local-provisioner'
            killed = False
            if state == 'exited' and replayable and record['state'] == 'CREATED':
                ended = json.loads(backend.call('inspect', '--type', 'container', container_id))
                gate.require(len(ended) == 1 and ended[0]['Id'] == container_id and
                             ended[0]['State']['Status'] == 'exited', 'HELPER_EXIT_UNKNOWN')
                killed = ended[0]['State']['ExitCode'] == 137 and ended[0]['State']['Error'] == ''
            if state == 'created' or killed:
                backend.call('start', container_id)
            if state in ('created', 'running') or killed:
                gate.require(backend.call('wait', container_id) == '0', 'HELPER_EXECUTION_FAILED')
            gate.require(inspect_helper(backend, container_id, case, image_id, network_id,
                                        command, sources, role, batch) == 'exited', 'HELPER_EXIT_UNKNOWN')
            raw = json.loads(backend.call('inspect', '--type', 'container', container_id))
            gate.require(len(raw) == 1 and raw[0]['Id'] == container_id and
                         raw[0]['State']['ExitCode'] == 0, 'HELPER_EXECUTION_FAILED')
            # A killed helper may have emitted a receipt before it exited. Only the
            # latest execution of this same, attested container can supply one.
            args = ['--since', raw[0]['State']['StartedAt']] if replayable else []
            result = backend.call('logs', *args, container_id)
            result = validated_result(result, action, case_id, system_id, control_oid)
            verify()
            if record['state'] == 'COMPLETED':
                gate.require(record['result'] == result, 'INTENT_RESULT_INVALID')
            else:
                record = intent.complete(record, result)
            removed = backend.call('container', 'rm', container_id)
            gate.require(removed == container_id, 'HELPER_REMOVAL_UNKNOWN')
            clear_intent(intent, record)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run')
    parser.add_argument('case')
    parser.add_argument('action', choices=('initialize', 'provision', 'cleanup', 'runtime'))
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--credential-volume', type=int, required=True)
    parser.add_argument('--credential-file-id', type=int, required=True)
    parser.add_argument('--system-id', required=True)
    parser.add_argument('--control-oid', type=int, required=True)
    parser.add_argument('--image-id', required=True)
    parser.add_argument('--recover', action='store_true')
    args = parser.parse_args()
    try:
        print(execute(args.run, args.case, args.action, args.manifest_sha256,
                      (args.credential_volume, args.credential_file_id), args.system_id,
                      args.control_oid, args.image_id, recover=args.recover))
    except Exception as error:
        print('LOCAL_PROVISION_REFUSED ' + lifecycle.error_code(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
