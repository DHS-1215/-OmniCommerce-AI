"""Opt-in integration probe for application Case connections on an attested Run."""
from contextlib import ExitStack
import json
from pathlib import Path
import secrets

import gate
import postgres_local_credential as credential
import postgres_local_entry as entry
from postgres_local_attestation import verified_run
from ws01_host_receipt_probe import run_entry
from ws01_host_running_probe import RUN, MANIFEST, IMAGE, SYSTEM_ID, OID, remove_credentials
import run_inputs

MODULE = (Path(__file__).resolve().parents[2] / 'backend/app/db/ws01_case.py').absolute()
PROGRAM = '''import asyncio,dataclasses,importlib.util,sys
spec=importlib.util.spec_from_file_location('ws01_case','/opt/ws01/ws01_case.py')
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
async def main():
 identity=module.CaseIdentity.from_environment(dict(WS01_CASE_RUN=sys.argv[1],WS01_CASE_ID=sys.argv[2],WS01_CASE_DATABASE_OID=sys.argv[3],WS01_CASE_ROLE_OID=sys.argv[4]))
 conn=await module.connect_case(identity)
 await conn.close()
 for field in ('database_oid','role_oid'):
  bad=dataclasses.replace(identity,**{field:getattr(identity,field)+1})
  try:
   unexpected=await module.connect_case(bad)
  except module.CaseConnectionError as error:
   assert str(error)=='WS01_CASE_DATABASE_IDENTITY_MISMATCH'
  else:
   await unexpected.close()
   raise AssertionError('unexpected identity accepted')
 print('APP_CASE_IDENTITY_OK')
asyncio.run(main())
'''


def main():
    name = 'appcase' + secrets.token_hex(5)
    root = (gate.ROOT / '.ws01-secrets' / RUN / 'cases' / name).absolute()
    identity = credential.create(root, RUN, name)
    print(json.dumps({'case': name, 'credential_identity': identity}), flush=True)
    args = [RUN, name, 'provision', '--manifest-sha256', MANIFEST,
            '--credential-volume', str(identity[0]), '--credential-file-id', str(identity[1]),
            '--system-id', SYSTEM_ID, '--control-oid', OID, '--image-id', IMAGE]
    ready = run_entry(args)
    gate.require(ready.returncode == 0, 'PROVISION_FAILED')
    record = json.loads(ready.stdout.splitlines()[-1])
    gate.require(record['case'] == name and record['state'] == 'CASE_READY', 'PROVISION_FAILED')
    with verified_run(RUN, name, MANIFEST, identity) as (case, password, backend, verify):
        with ExitStack() as guards:
            guards.enter_context(run_inputs.guard(MODULE))
            entry.require_no_unresolved_helpers(backend, RUN)
            network = backend.snapshot()['network_id']
            batch = secrets.token_hex(16)
            print(json.dumps({'batch': batch, 'case': name}), flush=True)
            sources = {'/run/ws01/case/password': password, '/opt/ws01/ws01_case.py': MODULE}
            command = ['python', '-I', '-B', '-c', PROGRAM, RUN, name,
                       str(record['database_oid']), str(record['runtime_oid'])]
            create = ['create', '--pull=never', '--user', entry.USER, '--read-only', '--cap-drop', 'ALL',
                      '--security-opt', 'no-new-privileges', '--label', 'ws01.run=' + RUN,
                      '--label', 'ws01.case=' + name, '--label', 'ws01.role=local-runtime',
                      '--label', 'ws01.batch=' + batch, '--name', RUN + '-app-' + batch, '--network', network]
            for destination, source in sources.items():
                create.extend(['--mount', f'type=bind,src={source},dst={destination},readonly'])
            verify()
            cid = backend.call(*create, IMAGE, *command)
            gate.require(bool(entry.lifecycle.HEX64.fullmatch(cid)), 'HELPER_ID_INVALID')
            print(json.dumps({'created_container': cid}), flush=True)
            gate.require(entry.inspect_helper(backend, cid, case, IMAGE, network, command,
                                             sources, 'local-runtime', batch) == 'created', 'HELPER_STATE_UNKNOWN')
            verify()
            backend.call('start', cid)
            gate.require(backend.call('wait', cid) == '0', 'APP_RUNTIME_FAILED')
            gate.require(entry.inspect_helper(backend, cid, case, IMAGE, network, command,
                                             sources, 'local-runtime', batch) == 'exited', 'HELPER_STATE_UNKNOWN')
            gate.require(backend.call('logs', cid) == 'APP_CASE_IDENTITY_OK', 'APP_RUNTIME_FAILED')
            verify()
            gate.require(backend.call('container', 'rm', cid) == cid, 'HELPER_REMOVAL_UNKNOWN')
            print(json.dumps({'app_runtime': 'PASS', 'container': cid}), flush=True)
    args[2] = 'cleanup'
    complete = run_entry(args)
    gate.require(complete.returncode == 0 and 'CLEANUP_COMPLETED' in complete.stdout, 'CLEANUP_FAILED')
    remove_credentials(root, name, identity)
    print('CASE_CLEANUP_PASS', flush=True)


if __name__ == '__main__':
    main()
