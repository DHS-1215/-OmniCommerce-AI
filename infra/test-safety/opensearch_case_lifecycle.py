"""OpenSearch Case state and Security Plugin operations under the V3 Run lock."""
import base64
import json
import os
import re
import secrets

from cryptography import x509
from cryptography.x509.oid import NameOID

import gate
from opensearch_v3 import OpenSearchHTTP, admin_bundle, cluster_identity, mint, seal, unseal
from v3_case import publish, read


DENIED = (401, 403)
STATES = ('CREATING', 'BINDING', 'ISSUING', 'ACTIVATING', 'READY',
          'REVOKING', 'REVOKED', 'CLEANING', 'CLEANED')
ID = re.compile(r'[0-9a-f]{32}')
UUID = re.compile(r'[A-Za-z0-9_-]{22}')


class OpenSearchCases:
    def __init__(self, root, run, container, cluster, name, http, issuer):
        self.root, self.http, self.issuer = root, http, issuer
        self.run, self.name = run, name
        self.fixed = {'run': run, 'container': container, 'cluster': cluster, 'case': name}
        self.path = root / f'{run}.opensearch.{name}.json'
        self.row = None
        if os.path.lexists(self.path):
            row = json.loads(read(root, self.path))
            gate.require(type(row) is dict and set(row) == set(self.fixed) |
                         {'binding', 'index_uuid', 'generation', 'retired', 'state'} and
                         all(row[k] == v for k, v in self.fixed.items()) and row['state'] in STATES and
                         all(type(row[k]) is str and ID.fullmatch(row[k]) for k in ('binding', 'generation')) and
                         type(row['retired']) is list and
                         all(type(x) is str and ID.fullmatch(x) for x in row['retired']) and
                         len(set(row['retired'])) == len(row['retired']) and row['generation'] not in row['retired'] and
                         ((row['state'] in ('CREATING', 'BINDING') and row['index_uuid'] is None) or
                          (type(row['index_uuid']) is str and UUID.fullmatch(row['index_uuid']))),
                         'OPENSEARCH_CASE_RECORD_INVALID')
            self.row = row

    def save(self, state, **updates):
        self.row = dict(self.row or self.fixed, state=state, **updates)
        publish(self.root, self.path, json.dumps(self.row, sort_keys=True).encode('ascii'))

    def boundary(self, name, effect):
        effect()

    @property
    def index(self):
        return f"{self.run}-case-{self.name}-{self.row['binding']}"

    @property
    def role(self):
        return 'ws01-case-' + self.row['binding']

    @staticmethod
    def principal(generation):
        return 'ws01-runtime-' + generation

    @property
    def generation(self):
        return self.row['generation']

    def credential(self, generation):
        return self.path.with_suffix('.' + generation + '.cert')

    def client(self, generation):
        data = unseal(self.run, read(self.root, self.credential(generation)))
        cert, key = (base64.b64decode(line, validate=True) for line in data.splitlines())
        names = x509.load_pem_x509_certificate(cert).subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        gate.require(len(names) == 1 and names[0].value == self.principal(generation),
                     'OPENSEARCH_CREDENTIAL_BINDING_CHANGED')
        return cert, key

    @property
    def mapping(self):
        return {'dynamic': 'strict', '_meta': {'ws01_binding': self.row['binding']},
                'properties': {'value': {'type': 'keyword'}}}

    def index_identity(self):
        _, data = self.http.request('GET', '/' + self.index + '?flat_settings=true', statuses=(200, 404))
        if data is None:
            return None
        gate.require(set(data) == {self.index}, 'OPENSEARCH_INDEX_ALIAS_OR_ID_CHANGED')
        index = data[self.index]
        settings = index['settings']
        gate.require(index['mappings'] == self.mapping and not index['aliases'] and
                     settings['index.number_of_shards'] == '1' and settings['index.number_of_replicas'] == '0' and
                     UUID.fullmatch(settings['index.uuid']) and
                     self.row['index_uuid'] in (None, settings['index.uuid']), 'OPENSEARCH_INDEX_BINDING_CHANGED')
        return settings['index.uuid']

    @property
    def role_spec(self):
        return {'cluster_permissions': ['indices:data/write/bulk'],
                'index_permissions': [{'index_patterns': [self.index],
                                       'allowed_actions': ['indices:data/read/*', 'indices:data/write/*']}],
                'tenant_permissions': []}

    def security(self, kind, method='GET', body=None):
        status, result = self.http.request(method, '/_plugins/_security/api/' + kind + '/' + self.role,
                                           body, statuses=(200, 404) if method == 'GET' else (200, 201))
        if method == 'GET' and status == 200:
            gate.require(set(result) == {self.role}, 'OPENSEARCH_SECURITY_IDENTITY_CHANGED')
            return result[self.role]
        return None

    def role_present(self):
        found = self.security('roles')
        if found is None:
            return False
        row = found['index_permissions'][0] if len(found['index_permissions']) == 1 else {}
        spec = self.role_spec
        gate.require(not any(found.get(k) for k in ('reserved', 'hidden', 'static')) and
                     found['cluster_permissions'] == spec['cluster_permissions'] and
                     not found.get('tenant_permissions') and
                     row.get('index_patterns') == [self.index] and
                     row.get('allowed_actions') == spec['index_permissions'][0]['allowed_actions'] and
                     not any(row.get(k) for k in ('dls', 'fls', 'masked_fields')),
                     'OPENSEARCH_ROLE_BINDING_CHANGED')
        return True

    def mapped(self):
        found = self.security('rolesmapping')
        if found is None:
            return False
        gate.require(found['users'] == [self.principal(self.generation)] and
                     not any(found.get(key) for key in ('backend_roles', 'and_backend_roles', 'hosts',
                                                        'reserved', 'hidden', 'static')),
                     'OPENSEARCH_MAPPING_BINDING_CHANGED')
        return True

    def deny(self, client, path, method='GET', body=None):
        self.http.request(method, path, body, client=client, statuses=DENIED)

    def unmap(self):
        if self.mapped():
            self.security('rolesmapping', 'DELETE')

    def verify(self, peer=None):
        gate.require(self.index_identity() == self.row['index_uuid'] and self.role_present() and self.mapped(),
                     'OPENSEARCH_CASE_NOT_ACTIVE')
        client = self.client(self.generation)
        _, account = self.http.request('GET', '/_plugins/_security/authinfo', client=client)
        gate.require(account['user_name'] == self.principal(self.generation) and
                     set(account['roles']) == {self.role}, 'OPENSEARCH_RUNTIME_IDENTITY_CHANGED')
        target = '/' + self.index + '/_doc/' + self.row['binding']
        sample = {'value': self.row['binding']}
        self.http.request('PUT', target + '?refresh=true', sample, client=client, statuses=(200, 201))
        _, result = self.http.request('GET', target, client=client)
        gate.require(result['_index'] == self.index and result['_source'] == sample, 'OPENSEARCH_READ_MISMATCH')
        self.deny((), target)
        self.deny(client, '/_plugins/_security/api/roles')
        self.deny(client, '/_cluster/settings')
        if peer:
            other = OpenSearchCases(self.root, self.run, self.fixed['container'], self.fixed['cluster'],
                                    peer, self.http, self.issuer)
            gate.require(other.row is not None and other.row['state'] == 'READY' and
                         other.index_identity() == other.row['index_uuid'], 'OPENSEARCH_PEER_NOT_READY')
            cross = '/' + other.index + '/_doc/' + other.row['binding']
            self.deny(client, cross)
            self.deny(client, cross, 'PUT', sample)
        for generation in self.row['retired']:
            self.deny(self.client(generation), target)

    def provision(self):
        if self.row['state'] == 'CREATING':
            def create():
                if self.index_identity() is None:
                    self.http.request('PUT', '/' + self.index,
                                      {'settings': {'number_of_shards': 1, 'number_of_replicas': 0},
                                       'mappings': self.mapping})
                gate.require(self.index_identity() is not None, 'OPENSEARCH_INDEX_MISSING')
            self.boundary('create', create)
            self.save('BINDING')
        if self.row['state'] == 'BINDING':
            index_uuid = self.index_identity()
            gate.require(index_uuid is not None and not self.mapped(), 'OPENSEARCH_BINDING_UNKNOWN')
            def bind():
                if not self.role_present():
                    self.security('roles', 'PUT', self.role_spec)
                gate.require(self.role_present(), 'OPENSEARCH_ROLE_MISSING')
            self.boundary('bind', bind)
            self.save('ISSUING', index_uuid=index_uuid)
        if self.row['state'] == 'ISSUING':
            gate.require(self.index_identity() == self.row['index_uuid'] and self.role_present() and
                         not self.mapped(), 'OPENSEARCH_ISSUANCE_STATE_UNKNOWN')
            def issue():
                path = self.credential(self.generation)
                if not os.path.lexists(path):
                    cert = mint(self.principal(self.generation), self.issuer)
                    data = b'\n'.join(base64.b64encode(value) for value in cert)
                    publish(self.root, path, seal(self.run, data))
                self.deny(self.client(self.generation), '/' + self.index + '/_doc/' + self.row['binding'])
            self.boundary('issue', issue)
            self.save('ACTIVATING')
        if self.row['state'] == 'ACTIVATING':
            gate.require(self.index_identity() == self.row['index_uuid'] and self.role_present(),
                         'OPENSEARCH_ACTIVATION_STATE_UNKNOWN')
            self.client(self.generation)
            def activate():
                if not self.mapped():
                    self.security('rolesmapping', 'PUT', {'users': [self.principal(self.generation)]})
            self.boundary('activate', activate)
            try:
                self.verify()
            except gate.Refused:
                # The Run lock and mapping identity check limit rollback to
                # this activation. Leave the durable intent available to retry.
                self.unmap()
                raise
            self.save('READY')
        else:
            gate.require(self.row['state'] == 'READY', 'OPENSEARCH_PROVISION_STATE_INVALID')
            self.verify()

    def revoke(self):
        state = self.row['state']
        gate.require(state in ('READY', 'REVOKING', 'REVOKED') and self.role_present() and
                     self.index_identity() == self.row['index_uuid'], 'OPENSEARCH_REVOCATION_STATE_UNKNOWN')
        if state != 'REVOKED':
            self.save('REVOKING')
            self.boundary('revoke', self.unmap)
        gate.require(not self.mapped(), 'OPENSEARCH_ROLE_MAPPING_REMAINS')
        self.deny(self.client(self.generation), '/' + self.index + '/_doc/' + self.row['binding'])
        if state != 'REVOKED':
            self.save('REVOKED')

    def cleanup(self):
        if self.row['state'] not in ('CLEANING', 'CLEANED'):
            self.revoke()
            self.save('CLEANING')
        gate.require(not self.mapped(), 'OPENSEARCH_CLEANUP_STILL_AUTHORIZED')
        def remove():
            if self.index_identity() is not None:
                self.http.request('DELETE', '/' + self.index)
            if self.role_present():
                self.security('roles', 'DELETE')
            for generation in (self.generation, *self.row['retired']):
                path = self.credential(generation)
                if os.path.lexists(path):
                    self.deny(self.client(generation), '/' + self.index + '/_doc/' + self.row['binding'])
                    path.unlink()
        if self.row['state'] != 'CLEANED':
            self.boundary('cleanup', remove)
        gate.require(self.index_identity() is None and not self.role_present() and not self.mapped() and
                     all(not os.path.lexists(self.credential(g)) for g in (self.generation, *self.row['retired'])),
                     'OPENSEARCH_CASE_RESOURCES_REMAIN')
        if self.row['state'] != 'CLEANED':
            self.save('CLEANED')

    def execute(self, operation, peer):
        if self.row is None:
            gate.require(operation == 'provision', 'OPENSEARCH_CASE_UNREGISTERED')
            self.save('CREATING', binding=secrets.token_hex(16), generation=secrets.token_hex(16),
                      index_uuid=None, retired=[])
        if operation == 'recover':
            state = self.row['state']
            operation = ('provision' if state in STATES[:4] else 'verify' if state == 'READY' else
                         'revoke' if state in ('REVOKING', 'REVOKED') else 'cleanup')
        if operation == 'rotate':
            if self.row['state'] == 'REVOKED':
                self.revoke()
                self.save('ISSUING', generation=secrets.token_hex(16),
                          retired=[*self.row['retired'], self.generation])
            else:
                gate.require(self.row['retired'] and self.row['state'] in ('ISSUING', 'ACTIVATING', 'READY'),
                             'OPENSEARCH_ROTATION_STATE_INVALID')
            operation = 'provision'
        if operation == 'provision':
            self.provision()
        elif operation == 'verify':
            gate.require(self.row['state'] == 'READY', 'OPENSEARCH_CASE_NOT_READY')
            self.verify(peer)
        elif operation == 'revoke':
            self.revoke()
        elif operation == 'cleanup':
            self.cleanup()
        else:
            raise gate.Refused('OPENSEARCH_ACTION_INVALID')
        return dict(self.row, service='opensearch', index=self.index, role=self.role,
                    principal=self.principal(self.generation))


def execute_opensearch(store, backend, manifest, case, action, peer):
    gate.require(hasattr(backend, 'opensearch_files'), 'OPENSEARCH_BOOTSTRAP_UNBOUND')
    admin, issuer = admin_bundle(backend)
    cid = manifest['resources']['container_id']
    http = OpenSearchHTTP(backend, cid, admin)
    cluster = cluster_identity(http)
    gate.require(cluster == manifest['opensearch_cluster'], 'OPENSEARCH_CLUSTER_IDENTITY_CHANGED')
    return OpenSearchCases(store.root, backend.run, cid, cluster, case, http, issuer).execute(action, peer)
