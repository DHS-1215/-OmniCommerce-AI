"""Opt-in disposable Qdrant collection ACL probe; preserve resources on failure."""
import json
import os
from pathlib import Path
import secrets
import tempfile

import gate
import run_inputs
from qdrant_case_identity import QdrantCase, issue_token
from ws01_redis_case_probe import docker, inspect, remove_owned, PYTHON

IMAGE = 'sha256:89d9d35757eb57c62973c193c96b5b50ca73bbaff7fa282ef81f7fd155a3747d'
PROVISION = '''import json,sys,time,urllib.request
key=open('/run/ws01/key').read()
for _ in range(60):
 try:
  req=urllib.request.Request('http://qdrant:6333/readyz')
  urllib.request.urlopen(req,timeout=1).read();break
 except Exception: time.sleep(.25)
else: raise RuntimeError('NOT_READY')
for name in sys.argv[1:4]:
 body=json.dumps({'vectors':{'size':4,'distance':'Dot'}}).encode()
 req=urllib.request.Request('http://qdrant:6333/collections/'+name,data=body,method='PUT',headers={'api-key':key,'Content-Type':'application/json'})
 assert urllib.request.urlopen(req,timeout=5).status==200
registry=sys.argv[3]
body=json.dumps({'points':[{'id':1,'vector':[1,0,0,0],'payload':{'case':'a','state':'active','generation':sys.argv[4]}},
                           {'id':2,'vector':[0,1,0,0],'payload':{'case':'b','state':'active','generation':sys.argv[5]}}]}).encode()
req=urllib.request.Request('http://qdrant:6333/collections/'+registry+'/points?wait=true',data=body,method='PUT',headers={'api-key':key,'Content-Type':'application/json'})
assert urllib.request.urlopen(req,timeout=5).status==200
print('QDRANT_PROVISION_PASS')
'''
CLIENT = '''import json,sys,urllib.request,urllib.error
key=open('/run/ws01/key').read()
def request(path,method='GET',body=None,key_value=key):
 data=None if body is None else json.dumps(body).encode()
 req=urllib.request.Request('http://qdrant:6333'+path,data=data,method=method,headers={'api-key':key_value,'Content-Type':'application/json'})
 try:
  with urllib.request.urlopen(req,timeout=5) as r:return r.status
 except urllib.error.HTTPError as e:return e.code
own='/collections/'+sys.argv[1];other='/collections/'+sys.argv[2]
assert request(own)==200
assert request(own+'/points?wait=true','PUT',{'points':[{'id':1,'vector':[1,0,0,0]}]})==200
assert request(own+'/points/1')==200
assert request(other) in (401,403)
assert request(other+'/points?wait=true','PUT',{'points':[{'id':2,'vector':[1,0,0,0]}]}) in (401,403)
assert request('/collections/unapproved','PUT',{'vectors':{'size':4,'distance':'Dot'}}) in (401,403)
assert request(own,key_value='invalid') in (401,403)
print('QDRANT_CASE_ACL_PASS')
'''
REVOKE = '''import json,sys,urllib.request
key=open('/run/ws01/key').read()
body=json.dumps({'payload':{'state':'revoked'},'points':[1]}).encode()
req=urllib.request.Request('http://qdrant:6333/collections/'+sys.argv[1]+'/points/payload?wait=true',data=body,method='POST',headers={'api-key':key,'Content-Type':'application/json'})
assert urllib.request.urlopen(req,timeout=5).status==200
print('QDRANT_REVOKE_PASS')
'''
REISSUE = '''import json,sys,urllib.request
key=open('/run/ws01/key').read()
body=json.dumps({'payload':{'state':'active','generation':sys.argv[2]},'points':[1]}).encode()
req=urllib.request.Request('http://qdrant:6333/collections/'+sys.argv[1]+'/points/payload?wait=true',data=body,method='POST',headers={'api-key':key,'Content-Type':'application/json'})
assert urllib.request.urlopen(req,timeout=5).status==200
print('QDRANT_REISSUE_PASS')
'''
AFTER_REVOKE = '''import sys,urllib.request,urllib.error
key=open('/run/ws01/key').read()
req=urllib.request.Request('http://qdrant:6333/collections/'+sys.argv[1],headers={'api-key':key})
try:
 with urllib.request.urlopen(req,timeout=5) as response:status=response.status
except urllib.error.HTTPError as error:status=error.code
assert status in ((401,403) if sys.argv[2]=='revoked' else (200,))
print('QDRANT_REVOCATION_CHECK_PASS')
'''


def main():
    run = 'ws01st' + secrets.token_hex(12)
    label = 'ws01.qdrant.probe=' + run
    network_name, volume_name = run + '-qdrant-net', run + '-qdrant-data'
    print(json.dumps({'run': run, 'network': network_name, 'volume': volume_name}), flush=True)
    gate.require(not docker('ps', '-aq', '--filter', 'label=' + label) and
                 not docker('network', 'ls', '-q', '--filter', 'name=^' + network_name + '$') and
                 not docker('volume', 'ls', '-q', '--filter', 'name=^' + volume_name + '$'),
                 'RESOURCE_ALREADY_EXISTS')
    gate.require(docker('image', 'inspect', 'qdrant/qdrant:v1.12.6', '--format', '{{.Id}}') == IMAGE,
                 'IMAGE_ID_CHANGED')
    workspace = tempfile.TemporaryDirectory(prefix='ws01-qdrant-')
    workspace._finalizer.detach()
    temp = Path(workspace.name).absolute()
    print(json.dumps({'temporary_root': str(temp)}), flush=True)
    root = temp / 'private'
    run_inputs.state_acl(root, create=True)
    key = secrets.token_hex(32).encode('ascii')
    generations = {name: secrets.token_hex(16) for name in ('a', 'b', 'a2')}
    identities = {name: QdrantCase(run, name, generations[name]) for name in ('a', 'b')}
    replacement = QdrantCase(run, 'a', generations['a2'])
    collections = {name: identity.collection for name, identity in identities.items()}
    registry = identities['a'].registry
    values = {'production.yaml': 'service:\n  api_key: "' + key.decode() + '"\n  jwt_rbac: true\n',
              'admin.key': key.decode(), 'a.key': issue_token(key, identities['a']),
              'a2.key': issue_token(key, replacement), 'b.key': issue_token(key, identities['b'])}
    identities = {}
    for name, content in values.items():
        path = root / name
        with path.open('x', encoding='ascii', newline='\n') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        run_inputs.state_acl(root, path)
        info = path.stat()
        identities[name] = (info.st_dev, info.st_ino)
    root_id = (root.stat().st_dev, root.stat().st_ino)
    temp_id = (temp.stat().st_dev, temp.stat().st_ino)
    network = docker('network', 'create', '--internal', '--label', label, network_name)
    net = inspect('network', network)
    gate.require(net['Internal'] and net['Labels'].get('ws01.qdrant.probe') == run, 'NETWORK_IDENTITY_UNKNOWN')
    volume = docker('volume', 'create', '--label', label, volume_name)
    gate.require(volume == volume_name and inspect('volume', volume)['Labels'].get('ws01.qdrant.probe') == run,
                 'VOLUME_IDENTITY_UNKNOWN')
    server = docker('create', '--pull=never', '--label', label, '--label', 'ws01.qdrant.role=server',
                    '--name', run + '-qdrant', '--network', network, '--network-alias', 'qdrant',
                    '--env', 'RUN_MODE=production',
                    '--mount', f'type=bind,src={root / "production.yaml"},dst=/qdrant/config/production.yaml,readonly',
                    '--mount', f'type=volume,src={volume},dst=/qdrant/storage', IMAGE)
    print(json.dumps({'server': server, 'network_id': network}), flush=True)
    target = inspect('container', server)
    mounts = {item['Destination']: item for item in target['Mounts']}
    gate.require(target['Id'] == server and target['Image'] == IMAGE and
                 target['Config']['Labels'].get('ws01.qdrant.probe') == run and
                 target['HostConfig']['NetworkMode'] == network and not target['HostConfig'].get('PortBindings') and
                 set(mounts) == {'/qdrant/config/production.yaml', '/qdrant/storage'} and
                 not mounts['/qdrant/config/production.yaml']['RW'] and
                 os.path.samefile(mounts['/qdrant/config/production.yaml']['Source'], root / 'production.yaml') and
                 mounts['/qdrant/storage']['Name'] == volume, 'SERVER_IDENTITY_UNKNOWN')
    docker('start', server)
    for role, keyname, program, arguments in (
        ('provision', 'admin.key', PROVISION,
         [collections['a'], collections['b'], registry, generations['a'], generations['b']]),
        ('a', 'a.key', CLIENT, [collections['a'], collections['b']]),
        ('b', 'b.key', CLIENT, [collections['b'], collections['a']]),
        ('revoke', 'admin.key', REVOKE, [registry]),
        ('a-revoked', 'a.key', AFTER_REVOKE, [collections['a'], 'revoked']),
        ('b-retained', 'b.key', AFTER_REVOKE, [collections['b'], 'active']),
        ('reissue', 'admin.key', REISSUE, [registry, generations['a2']]),
        ('a-old-revoked', 'a.key', AFTER_REVOKE, [collections['a'], 'revoked']),
        ('a-new-active', 'a2.key', AFTER_REVOKE, [collections['a'], 'active']),
        ('b-still-active', 'b.key', AFTER_REVOKE, [collections['b'], 'active']),
    ):
        source = root / keyname
        with run_inputs.guard(source) as found:
            gate.require(found == identities[keyname], 'CREDENTIAL_ID_CHANGED')
            command = ['python', '-B', '-c', program, *arguments]
            client = docker('create', '--pull=never', '--label', label, '--label', 'ws01.qdrant.role=' + role,
                            '--name', run + '-' + role, '--network', network,
                            '--mount', f'type=bind,src={source},dst=/run/ws01/key,readonly', PYTHON, *command)
            print(json.dumps({'client': client, 'role': role}), flush=True)
            item = inspect('container', client)
            gate.require(item['Id'] == client and item['Image'] == PYTHON and
                         item['Config']['Labels'].get('ws01.qdrant.probe') == run and
                         item['Config']['Cmd'] == command and item['HostConfig']['NetworkMode'] == network and
                         len(item['Mounts']) == 1 and not item['Mounts'][0]['RW'] and
                         os.path.samefile(item['Mounts'][0]['Source'], source), 'CLIENT_IDENTITY_UNKNOWN')
            docker('start', client)
            expected = {'provision': 'QDRANT_PROVISION_PASS', 'a': 'QDRANT_CASE_ACL_PASS',
                        'b': 'QDRANT_CASE_ACL_PASS', 'revoke': 'QDRANT_REVOKE_PASS',
                        'a-revoked': 'QDRANT_REVOCATION_CHECK_PASS',
                        'b-retained': 'QDRANT_REVOCATION_CHECK_PASS',
                        'reissue': 'QDRANT_REISSUE_PASS',
                        'a-old-revoked': 'QDRANT_REVOCATION_CHECK_PASS',
                        'a-new-active': 'QDRANT_REVOCATION_CHECK_PASS',
                        'b-still-active': 'QDRANT_REVOCATION_CHECK_PASS'}[role]
            gate.require(docker('wait', client) == '0' and docker('logs', client) == expected, 'QDRANT_TEST_FAILED')
            gate.require(docker('container', 'rm', client) == client, 'CLIENT_REMOVAL_UNKNOWN')
    target = inspect('container', server)
    gate.require(target['Id'] == server and target['Image'] == IMAGE and
                 target['Config']['Labels'].get('ws01.qdrant.probe') == run, 'SERVER_IDENTITY_UNKNOWN')
    docker('stop', '--time', '5', server)
    gate.require(docker('container', 'rm', server) == server, 'SERVER_REMOVAL_UNKNOWN')
    gate.require(not inspect('network', network)['Containers'], 'NETWORK_NOT_EMPTY')
    docker('network', 'rm', network)
    gate.require(inspect('volume', volume)['Labels'].get('ws01.qdrant.probe') == run, 'VOLUME_IDENTITY_UNKNOWN')
    docker('volume', 'rm', volume)
    gate.require({p.name for p in root.iterdir()} == set(identities), 'FILE_INVENTORY_CHANGED')
    for name, identity in identities.items():
        remove_owned(root / name, identity)
    gate.require(not any(root.iterdir()), 'FILE_INVENTORY_CHANGED')
    remove_owned(root, root_id, directory=True)
    gate.require(not any(temp.iterdir()), 'FILE_INVENTORY_CHANGED')
    remove_owned(temp, temp_id, directory=True)
    print(json.dumps({'result': 'PASS', 'run': run, 'server': server, 'network_id': network,
                      'volume': volume, 'cases': ['a', 'b']}), flush=True)


if __name__ == '__main__':
    main()
