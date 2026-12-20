"""Opt-in disposable MinIO bucket-policy test; retain resources on failure."""
import json
import os
from pathlib import Path
import secrets
import tempfile

import gate
import run_inputs
from ws01_redis_case_probe import docker, inspect, remove_owned

IMAGE = 'sha256:ed9be66eb5f2636c18289c34c3b725ddf57815f2777c77b5938543b78a44f144'
ADMIN = r'''set -eu
mkdir /tmp/mc; cp /run/ws01/admin.json /tmp/mc/config.json; export MC_CONFIG_DIR=/tmp/mc
i=0; until mc ready local >/dev/null 2>&1; do i=$((i+1)); [ "$i" -lt 60 ] || exit 1; sleep 1; done
for x in a b; do
  bucket="${1}-${x}"; mc mb "local/$bucket" >/dev/null
  printf fixture | mc pipe "local/$bucket/seed" >/dev/null
  printf '%s\n%s\n' "$(cat /run/ws01/$x.user)" "$(cat /run/ws01/$x.secret)" | mc admin user add local >/dev/null
  mc admin policy create local "${1}-${x}" "/run/ws01/$x.policy" >/dev/null
  mc admin policy attach local "${1}-${x}" --user "$(cat /run/ws01/$x.user)" >/dev/null
done
echo MINIO_PROVISION_PASS
'''
CLIENT = r'''set -eu
mkdir /tmp/mc; cp /run/ws01/client.json /tmp/mc/config.json; export MC_CONFIG_DIR=/tmp/mc
printf fixture | mc pipe "local/$1/object" >/dev/null
[ "$(mc cat "local/$1/object")" = fixture ]
if mc --json stat "local/$2/seed" >/tmp/denied 2>&1; then exit 1; fi
case "$(cat /tmp/denied)" in *[Dd]enied*|*[Ff]orbidden*) ;; *) exit 1;; esac
if printf test | mc --json pipe "local/$2/forbidden" >/tmp/denied 2>&1; then exit 1; fi
case "$(cat /tmp/denied)" in *[Dd]enied*|*[Ff]orbidden*) ;; *) exit 1;; esac
echo MINIO_CASE_ACL_PASS
'''


def config(user, password):
    return json.dumps({'version': '10', 'aliases': {'local': {'url': 'http://minio:9000',
                       'accessKey': user, 'secretKey': password, 'api': 'S3v4', 'path': 'auto'}}})


def main():
    run = 'ws01st' + secrets.token_hex(12)
    label = 'ws01.minio.probe=' + run
    netname, volname = run + '-minio-net', run + '-minio-data'
    print(json.dumps({'run': run, 'network': netname, 'volume': volname}), flush=True)
    gate.require(not docker('ps', '-aq', '--filter', 'label=' + label) and
                 not docker('network', 'ls', '-q', '--filter', 'name=^' + netname + '$') and
                 not docker('volume', 'ls', '-q', '--filter', 'name=^' + volname + '$'), 'RESOURCE_EXISTS')
    gate.require(docker('image', 'inspect', 'minio/minio:RELEASE.2025-01-20T14-49-07Z',
                        '--format', '{{.Id}}') == IMAGE, 'IMAGE_CHANGED')
    workspace = tempfile.TemporaryDirectory(prefix='ws01-minio-')
    workspace._finalizer.detach()
    temp = Path(workspace.name).absolute()
    root = temp / 'private'
    run_inputs.state_acl(root, create=True)
    print(json.dumps({'temporary_root': str(temp)}), flush=True)
    root_user = 'root' + secrets.token_hex(8)
    root_secret = secrets.token_urlsafe(32)
    values = {'root.user': root_user, 'root.secret': root_secret,
              'admin.json': config(root_user, root_secret)}
    for case in ('a', 'b'):
        user, secret = 'user' + secrets.token_hex(8), secrets.token_urlsafe(32)
        bucket = run + '-' + case
        policy = {'Version': '2012-10-17', 'Statement': [
            {'Effect': 'Allow', 'Action': ['s3:ListBucket'], 'Resource': ['arn:aws:s3:::' + bucket]},
            {'Effect': 'Allow', 'Action': ['s3:GetObject', 's3:PutObject', 's3:DeleteObject'],
             'Resource': ['arn:aws:s3:::' + bucket + '/*']}]}
        values.update({case + '.user': user, case + '.secret': secret,
                       case + '.policy': json.dumps(policy), case + '.json': config(user, secret)})
    ids = {}
    for name, value in values.items():
        path = root / name
        with path.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(value); stream.flush(); os.fsync(stream.fileno())
        run_inputs.state_acl(root, path)
        info = path.stat(); ids[name] = (info.st_dev, info.st_ino)
    root_id = (root.stat().st_dev, root.stat().st_ino)
    temp_id = (temp.stat().st_dev, temp.stat().st_ino)
    network = docker('network', 'create', '--internal', '--label', label, netname)
    net = inspect('network', network)
    gate.require(net['Internal'] and net['Labels'].get('ws01.minio.probe') == run, 'NETWORK_IDENTITY_UNKNOWN')
    volume = docker('volume', 'create', '--label', label, volname)
    gate.require(volume == volname and inspect('volume', volume)['Labels'].get('ws01.minio.probe') == run,
                 'VOLUME_IDENTITY_UNKNOWN')
    server = docker('create', '--pull=never', '--label', label, '--label', 'ws01.minio.role=server',
                    '--name', run + '-server', '--network', network, '--network-alias', 'minio',
                    '--env', 'MINIO_ROOT_USER_FILE=/run/ws01/root.user',
                    '--env', 'MINIO_ROOT_PASSWORD_FILE=/run/ws01/root.secret',
                    '--mount', f'type=bind,src={root / "root.user"},dst=/run/ws01/root.user,readonly',
                    '--mount', f'type=bind,src={root / "root.secret"},dst=/run/ws01/root.secret,readonly',
                    '--mount', f'type=volume,src={volume},dst=/data', IMAGE, 'server', '/data')
    print(json.dumps({'server': server, 'network_id': network}), flush=True)
    target = inspect('container', server)
    mounts = {item['Destination']: item for item in target['Mounts']}
    gate.require(target['Id'] == server and target['Image'] == IMAGE and
                 target['Config']['Labels'].get('ws01.minio.probe') == run and
                 target['HostConfig']['NetworkMode'] == network and not target['HostConfig'].get('PortBindings') and
                 set(mounts) == {'/run/ws01/root.user', '/run/ws01/root.secret', '/data'} and
                 all(not mounts['/run/ws01/' + name]['RW'] and
                     os.path.samefile(mounts['/run/ws01/' + name]['Source'], root / name)
                     for name in ('root.user', 'root.secret')) and mounts['/data']['Name'] == volume,
                 'SERVER_IDENTITY_UNKNOWN')
    docker('start', server)
    roles = (('admin', ADMIN, ['admin.json','a.user','a.secret','a.policy','b.user','b.secret','b.policy'], [run]),
             ('a', CLIENT, ['a.json'], [run+'-a', run+'-b']),
             ('b', CLIENT, ['b.json'], [run+'-b', run+'-a']))
    for role, program, files, arguments in roles:
        command = ['/bin/sh', '-c', program, 'ws01', *arguments]
        create = ['create', '--pull=never', '--user', '65532:65532', '--read-only', '--tmpfs', '/tmp:rw,nosuid,nodev',
                  '--tmpfs', '/data:rw,nosuid,nodev',
                  '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--label', label,
                  '--label', 'ws01.minio.role=' + role, '--name', run + '-' + role, '--network', network,
                  '--entrypoint', '/bin/sh']
        for name in files:
            destination = 'client.json' if role != 'admin' else name
            create.extend(['--mount', f'type=bind,src={root / name},dst=/run/ws01/{destination},readonly'])
        client = docker(*create, IMAGE, '-c', program, 'ws01', *arguments)
        print(json.dumps({'client': client, 'role': role}), flush=True)
        item = inspect('container', client)
        gate.require(item['Id'] == client and item['Image'] == IMAGE and
                     item['Config']['Labels'].get('ws01.minio.probe') == run and
                     item['Config']['User'] == '65532:65532' and item['Config']['Cmd'] == command[1:] and
                     item['HostConfig']['NetworkMode'] == network and item['HostConfig']['ReadonlyRootfs'] and
                     len(item['Mounts']) == len(files) and all(not m['RW'] for m in item['Mounts']),
                     'CLIENT_IDENTITY_UNKNOWN')
        for mount in item['Mounts']:
            actual_name = role + '.json' if mount['Destination'] == '/run/ws01/client.json' else Path(mount['Destination']).name
            gate.require(actual_name in files and os.path.samefile(mount['Source'], root / actual_name),
                         'CLIENT_MOUNT_UNKNOWN')
        docker('start', client)
        expected = 'MINIO_PROVISION_PASS' if role == 'admin' else 'MINIO_CASE_ACL_PASS'
        gate.require(docker('wait', client) == '0' and docker('logs', client) == expected, 'MINIO_TEST_FAILED')
        gate.require(docker('container', 'rm', client) == client, 'CLIENT_REMOVAL_UNKNOWN')
    target = inspect('container', server)
    gate.require(target['Id'] == server and target['Image'] == IMAGE and
                 target['Config']['Labels'].get('ws01.minio.probe') == run, 'SERVER_IDENTITY_UNKNOWN')
    docker('stop', '--time', '5', server)
    gate.require(docker('container', 'rm', server) == server, 'SERVER_REMOVAL_UNKNOWN')
    gate.require(not inspect('network', network)['Containers'], 'NETWORK_NOT_EMPTY')
    docker('network', 'rm', network)
    gate.require(inspect('volume', volume)['Labels'].get('ws01.minio.probe') == run, 'VOLUME_IDENTITY_UNKNOWN')
    docker('volume', 'rm', volume)
    gate.require({p.name for p in root.iterdir()} == set(ids), 'FILE_INVENTORY_CHANGED')
    for name, identity in ids.items(): remove_owned(root / name, identity)
    gate.require(not any(root.iterdir()), 'FILE_INVENTORY_CHANGED')
    remove_owned(root, root_id, directory=True)
    gate.require(not any(temp.iterdir()), 'FILE_INVENTORY_CHANGED')
    remove_owned(temp, temp_id, directory=True)
    print(json.dumps({'result': 'PASS', 'run': run, 'network_id': network, 'volume': volume}), flush=True)


if __name__ == '__main__':
    main()
