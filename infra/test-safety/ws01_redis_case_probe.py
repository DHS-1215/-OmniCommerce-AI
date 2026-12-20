"""Opt-in disposable Redis ACL integration probe. Preserve resources on failure."""
import hashlib
from contextlib import ExitStack
import json
import os
import re
from pathlib import Path
import secrets
import subprocess
import tempfile

import gate
import postgres_local_credential as credential
import run_inputs
from redis_case_identity import RedisCase
import win32con
import win32file

ENGINE = '48b806ba-e30d-48a2-be42-ae75c0bb41ec'
REDIS = 'sha256:7aec734b2bb298a1d769fd8729f13b8514a41bf90fcdd1f38ec52267fbaa8ee6'
PYTHON = 'sha256:233de06753d30d120b1a3ce359d8d3be8bda78524cd8f520c99883bfe33964cf'
PROGRAM = '''import socket,sys
password=open('/run/ws01/password','rb').read()
def command(*parts):
 parts=[p if isinstance(p,bytes) else p.encode() for p in parts]
 s.sendall(b'*'+str(len(parts)).encode()+b'\\r\\n'+b''.join(b'$'+str(len(p)).encode()+b'\\r\\n'+p+b'\\r\\n' for p in parts))
 return stream.readline()
s=socket.create_connection(('redis',6379),timeout=5);stream=s.makefile('rb')
assert command('AUTH',sys.argv[1],password)==b'+OK\\r\\n'
assert command('PING')==b'+PONG\\r\\n'
assert command('SET',sys.argv[2],b'fixture')==b'+OK\\r\\n'
assert command('GET',sys.argv[2])==b'$7\\r\\n'
assert stream.readline()==b'fixture\\r\\n'
assert command('GET',sys.argv[3]).startswith(b'-NOPERM')
assert command('SET',sys.argv[3],b'fixture').startswith(b'-NOPERM')
assert command('PUBLISH',sys.argv[4],b'test').startswith(b':')
assert command('PUBLISH',sys.argv[5],b'test').startswith(b'-NOPERM')
assert command('ACL','LIST').startswith(b'-NOPERM')
assert command('CONFIG','GET','*').startswith(b'-NOPERM')
assert command('SUBSCRIBE',sys.argv[4])==b'*3\\r\\n'
for _ in range(5): stream.readline()
assert command('SUBSCRIBE',sys.argv[5]).startswith(b'-NOPERM')
print('REDIS_CASE_ACL_PASS')
'''
REVOKE_PROGRAM = '''import socket,sys
def connect(user,path):
 password=open(path,'rb').read();s=socket.create_connection(('redis',6379),timeout=5);f=s.makefile('rb')
 def cmd(*parts):
  parts=[p if isinstance(p,bytes) else p.encode() for p in parts]
  s.sendall(b'*'+str(len(parts)).encode()+b'\\r\\n'+b''.join(b'$'+str(len(p)).encode()+b'\\r\\n'+p+b'\\r\\n' for p in parts))
  return f.readline()
 return s,f,cmd,cmd('AUTH',user,password)
a,af,ac,ar=connect(sys.argv[1],'/run/ws01/a');assert ar==b'+OK\\r\\n'
admin,adf,adc,adr=connect('ws01-control','/run/ws01/control');assert adr==b'+OK\\r\\n'
assert adc('ACL','SETUSER',sys.argv[1],'off','resetpass')==b'+OK\\r\\n'
assert adc('CLIENT','KILL','USER',sys.argv[1])==b':1\\r\\n'
assert af.readline()==b''
fresh,ff,fc,fr=connect(sys.argv[1],'/run/ws01/a');assert fr.startswith(b'-WRONGPASS')
b,bf,bc,br=connect(sys.argv[2],'/run/ws01/b');assert br==b'+OK\\r\\n' and bc('PING')==b'+PONG\\r\\n'
print('REDIS_REVOCATION_PASS')
'''


def docker(*args):
    engine = subprocess.check_output(['docker', '--context', 'desktop-linux', 'info', '--format', '{{.ID}}'], text=True).strip()
    gate.require(engine == ENGINE, 'DOCKER_ENGINE_CHANGED')
    return subprocess.check_output(['docker', '--context', 'desktop-linux', *args], text=True).strip()


def inspect(kind, identity):
    values = json.loads(docker(kind, 'inspect', identity))
    gate.require(len(values) == 1, 'RESOURCE_IDENTITY_UNKNOWN')
    return values[0]


def remove_owned(path, expected, directory=False):
    info = run_inputs.check_path(path)
    gate.require((info.st_dev, info.st_ino) == expected and
                 (directory or info.st_nlink == 1), 'FILE_IDENTITY_CHANGED')
    handle = win32file.CreateFile(str(path), win32con.GENERIC_READ | win32con.DELETE, 0,
                                  None, win32con.OPEN_EXISTING,
                                  0x00200000 | (0x02000000 if directory else 0), None)
    try:
        actual = win32file.GetFileInformationByHandle(handle)
        gate.require(not actual[0] & 0x400 and (actual[4], (actual[8] << 32) | actual[9]) == expected and
                     (directory or actual[7] == 1), 'FILE_IDENTITY_CHANGED')
        win32file.SetFileInformationByHandle(handle, win32file.FileDispositionInfo, True)
    finally:
        handle.Close()


def main():
    run = 'ws01st' + secrets.token_hex(12)
    label = 'ws01.redis.probe=' + run
    network_name = run + '-redis-net'
    volume_name = run + '-redis-data'
    print(json.dumps({'run': run, 'network': network_name, 'volume': volume_name}), flush=True)
    gate.require(not docker('ps', '-aq', '--filter', 'label=' + label) and
                 not docker('network', 'ls', '-q', '--filter', 'name=^' + network_name + '$') and
                 not docker('volume', 'ls', '-q', '--filter', 'name=^' + volume_name + '$'),
                 'RESOURCE_ALREADY_EXISTS')
    redis_id = docker('image', 'inspect', 'redis:7-alpine', '--format', '{{.Id}}')
    python_id = docker('image', 'inspect', 'python:3.11-slim', '--format', '{{.Id}}')
    gate.require(redis_id == REDIS and python_id == PYTHON, 'IMAGE_ID_CHANGED')
    # Detach automatic cleanup: on failure the registered files must remain for inspection.
    workspace = tempfile.TemporaryDirectory(prefix='ws01-redis-')
    workspace._finalizer.detach()
    temp = workspace.name
    print(json.dumps({'temporary_root': temp}), flush=True)
    root = (Path(temp) / 'private').absolute()
    run_inputs.state_acl(root, create=True)
    identities = {name: credential.create(root / name, run, name) for name in ('a', 'b', 'control')}
    file_ids = {name: {p.name: (p.stat().st_dev, p.stat().st_ino)
                       for p in (root / name).iterdir()} for name in ('a', 'b', 'control')}
    dir_ids = {name: ((root / name).stat().st_dev, (root / name).stat().st_ino) for name in ('a', 'b', 'control')}
    root_id = (root.stat().st_dev, root.stat().st_ino)
    temp_id = (Path(temp).stat().st_dev, Path(temp).stat().st_ino)
    hashes = {name: hashlib.sha256((root / name / 'password').read_bytes()).hexdigest() for name in ('a', 'b', 'control')}
    cases = {name: RedisCase(run, name) for name in ('a', 'b')}
    acl = root / 'users.acl'
    lines = ['user default reset off']
    for name in ('a', 'b'):
        lines.append(cases[name].acl_line(hashes[name]))
    lines.append('user ws01-control reset on #' + hashes['control'] +
                 ' resetkeys resetchannels -@all +ping +acl|setuser +client|kill')
    with acl.open('x', encoding='ascii', newline='\n') as output:
        output.write('\n'.join(lines) + '\n')
        output.flush()
    run_inputs.state_acl(root, acl)
    acl_id = (acl.stat().st_dev, acl.stat().st_ino)
    network = docker('network', 'create', '--internal', '--label', label, network_name)
    gate.require(inspect('network', network)['Internal'] and
                 inspect('network', network)['Labels'].get('ws01.redis.probe') == run, 'NETWORK_IDENTITY_UNKNOWN')
    volume = docker('volume', 'create', '--label', label, volume_name)
    gate.require(volume == volume_name and inspect('volume', volume)['Labels'].get('ws01.redis.probe') == run,
                 'VOLUME_IDENTITY_UNKNOWN')
    server = docker('create', '--pull=never', '--label', label, '--label', 'ws01.redis.role=server',
                    '--name', run + '-redis', '--network', network, '--network-alias', 'redis',
                    '--mount', f'type=bind,src={acl},dst=/run/ws01/users.acl,readonly',
                    '--mount', f'type=volume,src={volume},dst=/data', redis_id,
                    'redis-server', '--aclfile', '/run/ws01/users.acl', '--save', '', '--appendonly', 'no')
    gate.require(bool(re.fullmatch(r'[0-9a-f]{64}', server)), 'CONTAINER_ID_UNKNOWN')
    print(json.dumps({'server': server, 'network_id': network}), flush=True)
    target = inspect('container', server)
    gate.require(target['Id'] == server and target['Image'] == redis_id and
                 target['Config']['Labels'].get('ws01.redis.probe') == run and
                 target['HostConfig']['NetworkMode'] == network and not target['HostConfig'].get('PortBindings'),
                 'CONTAINER_IDENTITY_UNKNOWN')
    mounts = {item['Destination']: item for item in target['Mounts']}
    gate.require(set(mounts) == {'/run/ws01/users.acl', '/data'} and
                 mounts['/run/ws01/users.acl']['Type'] == 'bind' and
                 not mounts['/run/ws01/users.acl']['RW'] and
                 os.path.samefile(mounts['/run/ws01/users.acl']['Source'], acl) and
                 mounts['/data']['Type'] == 'volume' and mounts['/data']['Name'] == volume,
                 'SERVER_MOUNT_IDENTITY_UNKNOWN')
    docker('start', server)
    import time
    for _ in range(40):
        if inspect('container', server)['State']['Status'] == 'running':
            break
        time.sleep(.25)
    else:
        raise gate.Refused('REDIS_START_FAILED')
    for name, other in (('a', 'b'), ('b', 'a')):
        with credential.pinned(root / name, run, name) as identity:
            gate.require(identity == identities[name], 'CREDENTIAL_ID_CHANGED')
            own, foreign = (cases[item].prefix for item in (name, other))
            args = ['python', '-B', '-c', PROGRAM, cases[name].username, own + 'key', foreign + 'key',
                    own + 'channel', foreign + 'channel']
            client = docker('create', '--pull=never', '--label', label, '--label', 'ws01.redis.role=client-' + name,
                            '--name', run + '-client-' + name, '--network', network,
                            '--mount', f'type=bind,src={root / name / "password"},dst=/run/ws01/password,readonly',
                            python_id, *args)
            print(json.dumps({'client': client, 'case': name}), flush=True)
            item = inspect('container', client)
            gate.require(item['Id'] == client and item['Image'] == python_id and
                         item['Config']['Labels'].get('ws01.redis.probe') == run and
                         item['Config']['Cmd'] == args and item['HostConfig']['NetworkMode'] == network and
                         len(item['Mounts']) == 1 and not item['Mounts'][0]['RW'] and
                         os.path.samefile(item['Mounts'][0]['Source'], root / name / 'password'),
                         'CLIENT_IDENTITY_UNKNOWN')
            docker('start', client)
            gate.require(docker('wait', client) == '0' and docker('logs', client) == 'REDIS_CASE_ACL_PASS',
                         'REDIS_CASE_TEST_FAILED')
            gate.require(docker('container', 'rm', client) == client, 'CLIENT_REMOVAL_UNKNOWN')
    with ExitStack() as guards:
        for name in ('a', 'b', 'control'):
            gate.require(guards.enter_context(credential.pinned(root / name, run, name)) == identities[name],
                         'CREDENTIAL_ID_CHANGED')
        sources = {name: root / name / 'password' for name in ('a', 'b', 'control')}
        command = ['python', '-B', '-c', REVOKE_PROGRAM, cases['a'].username, cases['b'].username]
        create = ['create', '--pull=never', '--label', label, '--label', 'ws01.redis.role=revocation',
                  '--name', run + '-revocation', '--network', network]
        for name, source in sources.items():
            create.extend(['--mount', f'type=bind,src={source},dst=/run/ws01/{name},readonly'])
        revocation = docker(*create, python_id, *command)
        print(json.dumps({'client': revocation, 'role': 'revocation'}), flush=True)
        item = inspect('container', revocation)
        gate.require(item['Id'] == revocation and item['Image'] == python_id and
                     item['Config']['Labels'].get('ws01.redis.probe') == run and
                     item['Config']['Cmd'] == command and item['HostConfig']['NetworkMode'] == network and
                     len(item['Mounts']) == len(sources) and all(not mount['RW'] and
                     mount['Destination'].removeprefix('/run/ws01/') in sources and
                     os.path.samefile(mount['Source'], sources[mount['Destination'].removeprefix('/run/ws01/')])
                     for mount in item['Mounts']), 'CLIENT_IDENTITY_UNKNOWN')
        docker('start', revocation)
        gate.require(docker('wait', revocation) == '0' and docker('logs', revocation) == 'REDIS_REVOCATION_PASS',
                     'REDIS_REVOCATION_TEST_FAILED')
        gate.require(docker('container', 'rm', revocation) == revocation, 'CLIENT_REMOVAL_UNKNOWN')
    target = inspect('container', server)
    gate.require(target['Id'] == server and target['Image'] == redis_id and
                 target['Config']['Labels'].get('ws01.redis.probe') == run, 'CONTAINER_IDENTITY_UNKNOWN')
    docker('stop', '--time', '5', server)
    gate.require(docker('container', 'rm', server) == server, 'CONTAINER_REMOVAL_UNKNOWN')
    gate.require(not inspect('network', network)['Containers'], 'NETWORK_NOT_EMPTY')
    docker('network', 'rm', network)
    gate.require(inspect('volume', volume)['Labels'].get('ws01.redis.probe') == run, 'VOLUME_IDENTITY_UNKNOWN')
    docker('volume', 'rm', volume)
    for name in ('a', 'b', 'control'):
        # The credential helper's binding also pins Run and Case.
        with credential.pinned(root / name, run, name) as found:
            gate.require(found == identities[name], 'CREDENTIAL_ID_CHANGED')
        gate.require({p.name for p in (root / name).iterdir()} == set(file_ids[name]), 'FILE_INVENTORY_CHANGED')
        for filename, file_id in file_ids[name].items():
            remove_owned(root / name / filename, file_id)
        remove_owned(root / name, dir_ids[name], directory=True)
    remove_owned(acl, acl_id)
    gate.require(not any(root.iterdir()), 'FILE_INVENTORY_CHANGED')
    remove_owned(root, root_id, directory=True)
    gate.require(not any(Path(temp).iterdir()), 'FILE_INVENTORY_CHANGED')
    remove_owned(Path(temp), temp_id, directory=True)
    print(json.dumps({'result': 'PASS', 'run': run, 'cases': ['a', 'b'],
                      'server': server, 'network_id': network, 'volume': volume}), flush=True)


if __name__ == '__main__':
    main()
