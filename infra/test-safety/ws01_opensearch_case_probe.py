"""Opt-in isolated OpenSearch TLS/Case test; retain evidence on failure."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

import gate
import run_inputs
from ws01_redis_case_probe import docker, inspect, remove_owned, PYTHON

IMAGE = 'sha256:cbca8e35fb333af938289ac0f370abdcbde46dbe7629acc1af0cd4219da85b62'
SOURCE = Path(__file__).resolve().parents[1] / 'opensearch-test'
READINESS = '''import ssl,time,urllib.request,urllib.error
c=ssl.create_default_context(cafile='/run/ws01/ca.pem')
for _ in range(120):
 try:
  urllib.request.urlopen('https://opensearch:9200/',context=c,timeout=2).read();break
 except urllib.error.HTTPError:break
 except Exception:time.sleep(1)
else:raise RuntimeError('OPENSEARCH_NOT_READY')
print('TLS_READY')
'''
CLIENT = '''import json,ssl,sys,urllib.request,urllib.error
c=ssl.create_default_context(cafile='/run/ws01/ca.pem');c.load_cert_chain('/run/ws01/client.pem','/run/ws01/client-key.pem')
def call(path,method='GET',body=None):
 d=None if body is None else json.dumps(body).encode()
 r=urllib.request.Request('https://opensearch:9200'+path,data=d,method=method,headers={'Content-Type':'application/json'})
 try:
  with urllib.request.urlopen(r,context=c,timeout=10) as response:return response.status
 except urllib.error.HTTPError as error:return error.code
own='/'+sys.argv[1];other='/'+sys.argv[2]
assert call(own+'/_doc/1?refresh=true','PUT',{'value':'fixture'}) in (200,201)
assert call(own+'/_doc/1')==200
assert call(other+'/_doc/1')==403
assert call(other+'/_doc/1','PUT',{'value':'forbidden'})==403
print('OPENSEARCH_CASE_ACL_PASS')
'''
PROVISION = '''import ssl,sys,urllib.request
c=ssl.create_default_context(cafile='/run/ws01/ca.pem');c.load_cert_chain('/run/ws01/client.pem','/run/ws01/client-key.pem')
for name in sys.argv[1:]:
 r=urllib.request.Request('https://opensearch:9200/'+name,data=b'{"mappings":{"dynamic":"strict","properties":{"value":{"type":"keyword"}}}}',method='PUT',headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(r,context=c,timeout=10) as response:assert response.status==200
print('OPENSEARCH_PROVISION_PASS')
'''


def create_cert(cn, ca_key=None, ca_cert=None, node=False):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'OmniCommerce-Test'),
                         x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(timezone.utc)
    builder = (x509.CertificateBuilder().subject_name(subject)
               .issuer_name(ca_cert.subject if ca_cert else subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5))
               .not_valid_after(now+timedelta(days=2))
               .add_extension(x509.BasicConstraints(ca=ca_cert is None, path_length=None), critical=True))
    if ca_cert:
        usages = [ExtendedKeyUsageOID.CLIENT_AUTH]
        if node:
            usages.append(ExtendedKeyUsageOID.SERVER_AUTH)
            builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName('opensearch')]), False)
        builder = builder.add_extension(x509.ExtendedKeyUsage(usages), False)
    cert = builder.sign(ca_key or key, hashes.SHA256())
    return (key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()), cert.public_bytes(serialization.Encoding.PEM), cert, key)


def main():
    run = 'ws01st' + secrets.token_hex(12)
    label = 'ws01.opensearch.probe=' + run
    netname, volname = run + '-search-net', run + '-search-data'
    print(json.dumps({'run': run, 'network': netname, 'volume': volname}), flush=True)
    gate.require(not docker('ps', '-aq', '--filter', 'label=' + label) and
                 not docker('network', 'ls', '-q', '--filter', 'name=^' + netname + '$') and
                 not docker('volume', 'ls', '-q', '--filter', 'name=^' + volname + '$'), 'RESOURCE_EXISTS')
    gate.require(docker('image', 'inspect', 'opensearchproject/opensearch:2.11.1',
                        '--format', '{{.Id}}') == IMAGE, 'IMAGE_CHANGED')
    workspace = tempfile.TemporaryDirectory(prefix='ws01-opensearch-')
    workspace._finalizer.detach()
    temp = Path(workspace.name).absolute(); root = temp / 'private'; security = root / 'security'
    run_inputs.state_acl(root, create=True); run_inputs.state_acl(security, create=True)
    print(json.dumps({'temporary_root': str(temp)}), flush=True)
    _, ca_pem, ca_cert, ca_key = create_cert('ws01-test-ca')
    data = {'ca.pem': ca_pem}
    for label_name, cn in (('node', 'opensearch'), ('admin', 'ws01-admin'), ('a', 'ws01-a'), ('b', 'ws01-b')):
        key, cert, _, _ = create_cert(cn, ca_key, ca_cert, node=label_name == 'node')
        data[label_name + '.pem'] = cert; data[label_name + '-key.pem'] = key
    data['opensearch.yml'] = (SOURCE / 'opensearch.yml').read_bytes()
    for name, content in data.items():
        path = root / name
        with path.open('xb') as stream: stream.write(content); stream.flush(); os.fsync(stream.fileno())
        run_inputs.state_acl(root, path)
    indexes = {'a': run + '-a', 'b': run + '-b'}
    for source in (SOURCE / 'security').iterdir():
        if source.name in ('roles.yml', 'roles_mapping.yml'): continue
        path = security / source.name; path.write_bytes(source.read_bytes()); run_inputs.state_acl(security, path)
    roles = "_meta:\n  type: roles\n  config_version: 2\n"
    mappings = "_meta:\n  type: rolesmapping\n  config_version: 2\n"
    for name in ('a', 'b'):
        roles += (f"case_{name}:\n  cluster_permissions: ['indices:data/write/bulk']\n"
                  f"  index_permissions:\n    - index_patterns: ['{indexes[name]}']\n"
                  "      allowed_actions: ['indices:data/read/*', 'indices:data/write/*']\n")
        mappings += f"case_{name}:\n  users: ['ws01-{name}']\n"
    for name, text in (('roles.yml', roles), ('roles_mapping.yml', mappings)):
        path = security / name; path.write_text(text, encoding='utf-8'); run_inputs.state_acl(security, path)
    files = {p: (p.stat().st_dev, p.stat().st_ino) for p in root.rglob('*') if p.is_file()}
    security_id = (security.stat().st_dev, security.stat().st_ino)
    root_id = (root.stat().st_dev, root.stat().st_ino); temp_id = (temp.stat().st_dev, temp.stat().st_ino)
    network = docker('network', 'create', '--internal', '--label', label, netname)
    n = inspect('network', network)
    gate.require(n['Internal'] and n['Labels'].get('ws01.opensearch.probe') == run, 'NETWORK_IDENTITY_UNKNOWN')
    volume = docker('volume', 'create', '--label', label, volname)
    gate.require(volume == volname and inspect('volume', volume)['Labels'].get('ws01.opensearch.probe') == run,
                 'VOLUME_IDENTITY_UNKNOWN')
    create = ['create','--pull=never','--label',label,'--label','ws01.opensearch.role=server',
              '--name',run+'-server','--network',network,'--network-alias','opensearch',
              '--env','DISABLE_SECURITY_PLUGIN=false','--env','DISABLE_INSTALL_DEMO_CONFIG=true',
              '--env','OPENSEARCH_JAVA_OPTS=-Xms512m -Xmx512m',
              '--mount',f'type=volume,src={volume},dst=/usr/share/opensearch/data']
    for name, dest in (('opensearch.yml','/usr/share/opensearch/config/opensearch.yml'),
                       ('ca.pem','/usr/share/opensearch/config/ws01/public/ca.pem'),
                       ('node.pem','/usr/share/opensearch/config/ws01/node/node.pem'),
                       ('node-key.pem','/usr/share/opensearch/config/ws01/node/node-key.pem')):
        create.extend(['--mount', f'type=bind,src={root/name},dst={dest},readonly'])
    server = docker(*create, IMAGE)
    print(json.dumps({'server':server,'network_id':network}),flush=True)
    target = inspect('container',server)
    gate.require(target['Id']==server and target['Image']==IMAGE and
                 target['Config']['Labels'].get('ws01.opensearch.probe')==run and
                 target['HostConfig']['NetworkMode']==network and not target['HostConfig'].get('PortBindings') and
                 len(target['Mounts'])==5 and any(m['Type']=='volume' and m['Name']==volume for m in target['Mounts']),
                 'SERVER_IDENTITY_UNKNOWN')
    docker('start',server)
    def client(role,image,cmd,mounts,entrypoint=None):
        options=['create','--pull=never','--label',label,'--label','ws01.opensearch.role='+role,
                 '--name',run+'-'+role,'--network',network]
        if entrypoint: options.extend(['--entrypoint',entrypoint])
        for source,dest in mounts: options.extend(['--mount',f'type=bind,src={source},dst={dest},readonly'])
        cid=docker(*options,image,*cmd);print(json.dumps({'client':cid,'role':role}),flush=True)
        item=inspect('container',cid)
        gate.require(item['Id']==cid and item['Image']==image and item['Config']['Labels'].get('ws01.opensearch.probe')==run and
                     item['HostConfig']['NetworkMode']==network and len(item['Mounts'])==len(mounts) and
                     all(not m['RW'] and any(m['Destination']==dest and os.path.samefile(m['Source'],source)
                         for source,dest in mounts) for m in item['Mounts']), 'CLIENT_IDENTITY_UNKNOWN')
        docker('start',cid); gate.require(docker('wait',cid)=='0','CLIENT_FAILED')
        return cid
    ready=client('ready',PYTHON,['python','-B','-c',READINESS],[(root/'ca.pem','/run/ws01/ca.pem')])
    gate.require(docker('logs',ready)=='TLS_READY','TLS_UNKNOWN');docker('container','rm',ready)
    bootstrap_mounts=[(security,'/run/ws01/security'),(root/'ca.pem','/run/ws01/ca.pem'),
                      (root/'admin.pem','/run/ws01/admin.pem'),(root/'admin-key.pem','/run/ws01/admin-key.pem')]
    bootstrap_cmd=['/usr/share/opensearch/plugins/opensearch-security/tools/securityadmin.sh','-h','opensearch','-p','9200',
                   '-cn','ws01-opensearch-test','-ff','-cacert','/run/ws01/ca.pem','-cert','/run/ws01/admin.pem',
                   '-key','/run/ws01/admin-key.pem','-cd','/run/ws01/security/']
    boot=client('bootstrap',IMAGE,bootstrap_cmd,bootstrap_mounts,'/bin/sh')
    docker('container','rm',boot)
    certs=lambda role:[(root/'ca.pem','/run/ws01/ca.pem'),(root/(role+'.pem'),'/run/ws01/client.pem'),
                       (root/(role+'-key.pem'),'/run/ws01/client-key.pem')]
    provision=client('provision',PYTHON,['python','-B','-c',PROVISION,indexes['a'],indexes['b']],certs('admin'))
    gate.require(docker('logs',provision)=='OPENSEARCH_PROVISION_PASS','PROVISION_UNKNOWN');docker('container','rm',provision)
    for role,other in (('a','b'),('b','a')):
        cid=client(role,PYTHON,['python','-B','-c',CLIENT,indexes[role],indexes[other]],certs(role))
        gate.require(docker('logs',cid)=='OPENSEARCH_CASE_ACL_PASS','CASE_TEST_UNKNOWN');docker('container','rm',cid)
    target=inspect('container',server)
    gate.require(target['Id']==server and target['Image']==IMAGE and target['Config']['Labels'].get('ws01.opensearch.probe')==run,
                 'SERVER_IDENTITY_UNKNOWN')
    docker('stop','--time','10',server);gate.require(docker('container','rm',server)==server,'SERVER_REMOVAL_UNKNOWN')
    gate.require(not inspect('network',network)['Containers'],'NETWORK_NOT_EMPTY');docker('network','rm',network)
    gate.require(inspect('volume',volume)['Labels'].get('ws01.opensearch.probe')==run,'VOLUME_IDENTITY_UNKNOWN');docker('volume','rm',volume)
    gate.require({p for p in root.rglob('*') if p.is_file()}==set(files),'FILE_INVENTORY_CHANGED')
    for path, identity in files.items(): remove_owned(path,identity)
    remove_owned(security,security_id,directory=True);remove_owned(root,root_id,directory=True);remove_owned(temp,temp_id,directory=True)
    print(json.dumps({'result':'PASS','run':run,'network_id':network,'volume':volume}),flush=True)


if __name__=='__main__': main()
