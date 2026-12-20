"""Real host crash before Docker create; retain all evidence on uncertainty."""
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import sys
import sysconfig

import gate
import lifecycle
import postgres_local_credential as credential
import postgres_local_entry as entry
from postgres_case import Case
from postgres_local_attestation import verified_run
from ws01_host_receipt_probe import run_entry
from ws01_host_running_probe import RUN, MANIFEST, PG, SYSTEM_ID, OID, remove_credentials
from ws01_redis_case_probe import remove_owned
import run_inputs


def main():
    name = 'missing' + secrets.token_hex(5)
    root = (gate.ROOT / '.ws01-secrets' / RUN / 'cases' / name).absolute()
    identity = credential.create(root, RUN, name)
    print(json.dumps({'case': name, 'credential_identity': identity}), flush=True)
    args = [RUN, name, 'provision', '--manifest-sha256', MANIFEST,
            '--credential-volume', str(identity[0]), '--credential-file-id', str(identity[1]),
            '--system-id', SYSTEM_ID, '--control-oid', OID, '--image-id', entry.PROVISIONER_IMAGE]
    code = '''import sys,time,site
site.addsitedir(%r)
import lifecycle
old=lifecycle.Docker.call
def call(self,*args,**kw):
 if args[0]=='create':
  print('BEFORE_DOCKER_CREATE',flush=True);time.sleep(120)
 return old(self,*args,**kw)
lifecycle.Docker.call=call
import postgres_local_entry
raise SystemExit(postgres_local_entry.main())
''' % sysconfig.get_paths()['purelib']
    child = subprocess.Popen([sys._base_executable, '-B', '-c', code, *args],
                             cwd=Path(__file__).resolve().parent, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        gate.require(child.stdout.readline().strip() == 'BEFORE_DOCKER_CREATE', 'CHECKPOINT_NOT_REACHED')
        child.kill(); child.wait(timeout=10)
        gate.require(child.returncode != 0, 'PROCESS_NOT_TERMINATED')
        print(json.dumps({'event': 'HOST_KILLED', 'pid': child.pid, 'exit': child.returncode}), flush=True)
    finally:
        if child.poll() is None:
            child.kill(); child.wait(timeout=10)
        child.stdout.close(); child.stderr.close()
    intent = lifecycle.MANIFEST_DIR / (RUN + '.local-intent.json')
    run_inputs.state_acl(intent.parent, intent)
    with run_inputs.guard(intent) as intent_id:
        raw = intent.read_bytes(); record = json.loads(raw)
    gate.require(record['state'] == 'CREATE_INTENT' and record['run'] == RUN and record['case'] == name and
                 record['action'] == 'provision' and record['container_id'] is None, 'INTENT_UNKNOWN')
    refused = run_entry(args, recover=True)
    gate.require(refused.returncode != 0 and 'HELPER_RECOVERY_UNKNOWN' in refused.stderr, 'RECOVERY_NOT_REFUSED')
    print(json.dumps({'event': 'RECOVERY_REFUSED', 'exit': refused.returncode, 'reason': 'HELPER_RECOVERY_UNKNOWN'}),
          flush=True)
    with verified_run(RUN, name, MANIFEST, identity) as (_, _, backend, verify):
        gate.require(not backend.call('ps', '-aq', '--no-trunc', '--filter', 'label=ws01.run=' + RUN,
                                      '--filter', 'label=ws01.batch=' + record['batch']), 'HELPER_UNKNOWN')
        case = Case(RUN, name)
        sql = ("SELECT (SELECT count(*) FROM pg_database WHERE datname='%s'), "
               "(SELECT count(*) FROM pg_roles WHERE rolname IN ('%s','%s')), "
               "(SELECT count(*) FROM ws01_case_control.cases WHERE case_id='%s')") % (
                   case.db, case.owner, case.runtime, name)
        verify()
        actual = backend.call('exec', '--user', 'postgres', PG, 'psql', '-X', '-qAt', '-U',
                              'ws01_bootstrap', '-d', 'ws01_test', '-c', sql)
        gate.require(actual == '0|0|0', 'POSTGRES_STATE_UNKNOWN')
        run_inputs.state_acl(intent.parent, intent)
        with run_inputs.guard(intent) as current_id:
            gate.require(current_id == intent_id and hashlib.sha256(intent.read_bytes()).digest() ==
                         hashlib.sha256(raw).digest(), 'INTENT_CHANGED')
        verify()
        remove_owned(intent, intent_id)
    remove_credentials(root, name, identity)
    print(json.dumps({'event': 'PASS', 'case': name, 'postgres': actual, 'known_resources_removed': True}), flush=True)


if __name__ == '__main__':
    main()
