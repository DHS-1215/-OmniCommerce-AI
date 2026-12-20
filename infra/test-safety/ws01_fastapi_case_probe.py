"""Opt-in FastAPI/SQLAlchemy probe against a pinned disposable PostgreSQL Case."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets

import gate
import postgres_local_credential as credential
import postgres_local_entry as entry
from postgres_local_attestation import verified_run
from ws01_host_receipt_probe import run_entry
from ws01_host_running_probe import RUN, MANIFEST, SYSTEM_ID, OID, remove_credentials
import run_inputs

IMAGE = 'sha256:ba9ab90ad4ca4a463cf0f92cc8ff882fe50eb7c0409b209987654a8ee0e90369'
APP = (Path(__file__).resolve().parents[2] / 'backend/app').absolute()
PROGRAM = '''import json,subprocess,sys,time,urllib.request
p=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
try:
 for attempt in range(80):
  if p.poll() is not None: raise RuntimeError('APP_EXITED')
  try:
   with urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health',timeout=2) as r:
    payload=json.load(r)
   if payload.get('data',{}).get('database')=='ok': break
  except Exception: pass
  time.sleep(.25)
 else: raise RuntimeError('APP_HEALTH_FAILED')
 print('FASTAPI_SQLALCHEMY_CASE_OK')
finally:
 p.terminate()
 try: p.wait(timeout=5)
 except subprocess.TimeoutExpired: p.kill();p.wait(timeout=5)
'''


def main():
    name = 'fastapi' + secrets.token_hex(5)
    root = (gate.ROOT / '.ws01-secrets' / RUN / 'cases' / name).absolute()
    identity = credential.create(root, RUN, name)
    print(json.dumps({'case': name, 'credential_identity': identity}), flush=True)
    args = [RUN, name, 'provision', '--manifest-sha256', MANIFEST,
            '--credential-volume', str(identity[0]), '--credential-file-id', str(identity[1]),
            '--system-id', SYSTEM_ID, '--control-oid', OID, '--image-id', entry.PROVISIONER_IMAGE]
    ready = run_entry(args)
    gate.require(ready.returncode == 0, 'PROVISION_FAILED')
    row = json.loads(ready.stdout.splitlines()[-1])
    gate.require(row['case'] == name and row['state'] == 'CASE_READY', 'PROVISION_FAILED')
    with verified_run(RUN, name, MANIFEST, identity) as (case, password, backend, verify):
        with ExitStack() as guards:
            run_inputs.pin_parents(guards, APP)
            guards.enter_context(run_inputs.guard(APP, True))
            for path in APP.rglob('*.py'):
                guards.enter_context(run_inputs.guard(path.absolute()))
            entry.require_no_unresolved_helpers(backend, RUN)
            network = backend.snapshot()['network_id']
            batch = secrets.token_hex(16)
            env = {'WS01_TEST_RUN_ID': RUN, 'WS01_CASE_RUN': RUN, 'WS01_CASE_ID': name,
                   'WS01_CASE_DATABASE_OID': str(row['database_oid']),
                   'WS01_CASE_ROLE_OID': str(row['runtime_oid']), 'APP_ENV': 'test',
                   'APP_DEBUG': 'false', 'REDIS_URL': 'redis://127.0.0.1:1/0'}
            cmd = ['python', '-B', '-c', PROGRAM]
            create = ['create', '--pull=never', '--user', entry.USER, '--read-only', '--cap-drop', 'ALL',
                      '--security-opt', 'no-new-privileges', '--label', 'ws01.run=' + RUN,
                      '--label', 'ws01.case=' + name, '--label', 'ws01.role=local-runtime',
                      '--label', 'ws01.batch=' + batch, '--name', RUN + '-fastapi-' + batch, '--network', network]
            for key, value in env.items():
                create.extend(['--env', key + '=' + value])
            create.extend(['--mount', f'type=bind,src={password},dst=/run/ws01/case/password,readonly',
                           '--mount', f'type=bind,src={APP},dst=/app/app,readonly', IMAGE, *cmd])
            print(json.dumps({'case': name, 'batch': batch}), flush=True)
            verify()
            cid = backend.call(*create)
            gate.require(bool(entry.lifecycle.HEX64.fullmatch(cid)), 'HELPER_ID_INVALID')
            print(json.dumps({'created_container': cid}), flush=True)
            target = json.loads(backend.call('inspect', '--type', 'container', cid))[0]
            image = json.loads(backend.call('image', 'inspect', IMAGE))[0]
            actual_env = dict(item.split('=', 1) for item in target['Config']['Env'])
            image_env = dict(item.split('=', 1) for item in image['Config']['Env'])
            gate.require(image['Id'] == IMAGE and actual_env == dict(image_env, **env), 'HELPER_ENV_INVALID')
            gate.require(target['Id'] == cid and target['Image'] == IMAGE and
                         target['Config']['Labels']['ws01.batch'] == batch and
                         target['Config']['Labels']['ws01.case'] == name and
                         target['Config']['User'] == entry.USER and target['Config']['Cmd'] == cmd and
                         not target['Config']['Entrypoint'] and
                         target['HostConfig']['NetworkMode'] == network and target['HostConfig']['ReadonlyRootfs'] and
                         not target['HostConfig']['Privileged'] and not target['HostConfig'].get('PortBindings') and
                         set(target['HostConfig']['CapDrop']) == {'ALL'} and len(target['Mounts']) == 2,
                         'HELPER_IDENTITY_INVALID')
            for mount in target['Mounts']:
                expected = {'/app/app': APP, '/run/ws01/case/password': password}.get(mount['Destination'])
                same = (os.path.samefile(mount['Source'], expected) if expected == APP else
                        expected is not None and gate.same_path(mount['Source'], expected))
                gate.require(expected is not None and not mount['RW'] and mount['Type'] == 'bind' and
                             same, 'HELPER_MOUNT_MISMATCH')
            verify()
            backend.call('start', cid)
            gate.require(backend.call('wait', cid) == '0', 'FASTAPI_TEST_FAILED')
            gate.require(backend.call('logs', cid) == 'FASTAPI_SQLALCHEMY_CASE_OK', 'FASTAPI_TEST_FAILED')
            verify()
            gate.require(backend.call('container', 'rm', cid) == cid, 'HELPER_REMOVAL_UNKNOWN')
            print('FASTAPI_SQLALCHEMY_CASE_PASS', flush=True)
    args[2] = 'cleanup'
    complete = run_entry(args)
    gate.require(complete.returncode == 0 and 'CLEANUP_COMPLETED' in complete.stdout, 'CLEANUP_FAILED')
    remove_credentials(root, name, identity)
    print('CASE_CLEANUP_PASS', flush=True)


if __name__ == '__main__':
    main()
