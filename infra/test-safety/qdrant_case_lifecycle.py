"""Qdrant provider for the lock-held, attested V3 Case entry."""
from http.client import HTTPException, HTTPResponse
from io import BytesIO
import json
import os
import re
import secrets
import subprocess
import time
import uuid

import gate
from qdrant_case_identity import QdrantCase, issue_token
from v3_case import publish, read


VECTOR = {'size': 4, 'distance': 'Dot'}
DENIED = (401, 403)
STATES = ('CREATING', 'BINDING', 'ISSUING', 'ACTIVATING', 'READY',
          'REVOKING', 'REVOKED', 'CLEANING', 'CLEANED')


class QdrantHTTP:
    def __init__(self, backend, container, key):
        self.backend, self.container, self.key = backend, container, key

    def call(self, method, path, body=None, *, key=None, statuses=(200,)):
        data = json.dumps(body).encode('ascii') if body is not None else b''
        credential = self.key if key is None else key
        request = (f'{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n'
                   f'api-key: {credential}\r\nContent-Type: application/json\r\n'
                   f'Content-Length: {len(data)}\r\n\r\n').encode('ascii') + data
        try:
            result = subprocess.run(self.backend.command(
                'exec', '-i', self.container, 'bash', '-ec',
                'exec 3<>/dev/tcp/127.0.0.1/6333; cat >&3; cat <&3'),
                input=request, capture_output=True, env=self.backend.env, timeout=20)
            gate.require(result.returncode == 0 and not result.stderr, 'QDRANT_TRANSPORT_FAILED')

            class Output:
                def makefile(self, *_args, **_kwargs):
                    return BytesIO(result.stdout)

            with HTTPResponse(Output(), method=method) as response:
                response.begin()
                gate.require(response.status in statuses, 'QDRANT_HTTP_' + str(response.status))
                if response.status != 200:
                    return None
                payload = json.loads(response.read())
            gate.require(payload.get('status') == 'ok' and 'result' in payload,
                         'QDRANT_RESPONSE_INVALID')
            return payload['result']
        except (ValueError, HTTPException, subprocess.TimeoutExpired):
            raise gate.Refused('QDRANT_RESPONSE_INVALID') from None


class QdrantLifecycle:
    def __init__(self, root, run, container, case_id, http, *, ttl=3600):
        self.root, self.run, self.container, self.case_id, self.http = root, run, container, case_id, http
        self.ttl = ttl
        self.path = root / f'{run}.qdrant.{case_id}.json'
        self.fixed = {'run': run, 'container': container, 'case': case_id}
        self.record = self.load() if os.path.lexists(self.path) else None

    def load(self):
        record = json.loads(read(self.root, self.path))
        gate.require(type(record) is dict and set(record) == set(self.fixed) |
                     {'binding', 'state', 'generation', 'issued', 'previous'} and
                     all(record[key] == value for key, value in self.fixed.items()) and
                     record['state'] in STATES and record['binding'] is not None and
                     type(record['issued']) is int and record['issued'] > 0, 'QDRANT_CASE_RECORD_INVALID')
        self.identity(record)
        previous = record['previous']
        if previous is not None:
            gate.require(type(previous) is dict and set(previous) == {'generation', 'issued'} and
                         type(previous['issued']) is int and 0 < previous['issued'] <= record['issued'] and
                         previous['generation'] != record['generation'], 'QDRANT_PREVIOUS_GENERATION_INVALID')
            self.identity(dict(record, **previous))
        return record

    def save(self, state, **changes):
        self.record = dict(self.record or self.fixed, state=state, **changes)
        publish(self.root, self.path, json.dumps(self.record, sort_keys=True).encode('ascii'))

    def identity(self, record=None):
        row = self.record if record is None else record
        return QdrantCase(self.run, self.case_id, row['generation'], row['binding'])

    def collection(self, name):
        result = self.http.call('GET', '/collections/' + name, statuses=(200, 404))
        if result is not None:
            gate.require(result['config']['params']['vectors'] == VECTOR and
                         result['config']['params']['shard_number'] == 1,
                         'QDRANT_COLLECTION_CONTRACT_CHANGED')
        return result

    def create_collection(self, name):
        if self.collection(name) is None:
            self.http.call('PUT', '/collections/' + name, {'vectors': VECTOR, 'shard_number': 1})
        gate.require(self.collection(name) is not None, 'QDRANT_COLLECTION_NOT_CREATED')

    @property
    def point_id(self):
        return str(uuid.UUID(hex=self.identity().binding))

    @property
    def registry(self):
        return '/collections/' + self.identity().registry

    @property
    def target(self):
        return '/collections/' + self.identity().collection

    def payload(self, state, generation=None):
        identity = self.identity()
        return dict(case=self.case_id, run=self.run, binding=identity.binding,
                    collection=identity.collection, state=state,
                    generation=generation or identity.generation)

    def grant(self):
        if self.collection(self.identity().registry) is None:
            return None
        found = self.http.call('GET', self.registry + '/points/' + self.point_id, statuses=(200, 404))
        if found is None:
            return None
        payload = found['payload']
        gate.require(found['id'] == self.point_id and payload['state'] in ('inactive', 'active', 'revoked') and
                     payload == self.payload(payload['state'], payload['generation']),
                     'QDRANT_GRANT_BINDING_CHANGED')
        return payload

    def write_grant(self, state):
        self.http.call('PUT', self.registry + '/points?wait=true',
                       {'points': [{'id': self.point_id, 'vector': [1, 0, 0, 0],
                                    'payload': self.payload(state)}]})
        gate.require(self.grant() == self.payload(state), 'QDRANT_GRANT_NOT_PERSISTED')

    def token(self, previous=False):
        row = dict(self.record, **self.record['previous']) if previous else self.record
        return issue_token(self.http.key.encode('ascii'), self.identity(row), now=row['issued'], ttl=self.ttl)

    def expired(self):
        return time.time() >= self.record['issued'] + self.ttl

    @property
    def credential(self):
        return self.path.with_suffix('.token')

    def deny(self, key, path, method='GET', body=None):
        self.http.call(method, path, body, key=key, statuses=DENIED)

    def verify(self, peer=None):
        gate.require(self.grant() == self.payload('active') and
                     self.collection(self.identity().collection) is not None, 'QDRANT_CASE_NOT_ACTIVE')
        token = self.token()
        gate.require(read(self.root, self.credential) == token.encode('ascii'), 'QDRANT_CREDENTIAL_CHANGED')
        gate.require(not self.expired(), 'QDRANT_CREDENTIAL_EXPIRED')
        sample = {'id': self.point_id, 'vector': [1, 0, 0, 0],
                  'payload': {'ws01_verification': self.identity().binding}}
        sample_path = self.target + '/points/' + sample['id']
        current = self.http.call('GET', sample_path, key=token, statuses=(200, 404))
        gate.require(current is None or current['payload'] == sample['payload'],
                     'QDRANT_VERIFICATION_POINT_OCCUPIED')
        self.http.call('PUT', self.target + '/points?wait=true', {'points': [sample]}, key=token)
        observed = self.http.call('GET', sample_path, key=token)
        gate.require(observed['id'] == sample['id'] and observed['payload'] == sample['payload'],
                     'QDRANT_RUNTIME_READ_MISMATCH')
        self.deny('invalid-test-key', self.target)
        self.deny(token, self.registry)
        if peer is not None:
            other = QdrantLifecycle(self.root, self.run, self.container, peer, self.http, ttl=self.ttl)
            gate.require(other.record is not None and other.record['state'] == 'READY' and
                         other.grant() == other.payload('active'), 'QDRANT_PEER_NOT_READY')
            self.deny(token, other.target + '/points/' + other.point_id)
            self.deny(token, other.target + '/points?wait=true', 'PUT', {'points': [sample]})
        if self.record['previous'] is not None:
            self.deny(self.token(previous=True), self.target)

    def boundary(self, name, effect):
        """Keep named side effects available to the opt-in process-kill test."""
        effect()

    def replace_expired_pending(self):
        grant = self.grant()
        allowed = ('inactive', 'revoked') if self.record['state'] == 'ISSUING' else (
            'inactive', 'active', 'revoked')
        gate.require(grant in tuple(self.payload(state) for state in allowed),
                     'QDRANT_EXPIRED_GRANT_NOT_RECONCILABLE')
        token = self.token()
        present = os.path.lexists(self.credential)
        if present:
            gate.require(read(self.root, self.credential) == token.encode('ascii'), 'QDRANT_CREDENTIAL_CHANGED')
        elif self.record['state'] == 'ACTIVATING':
            gate.require(grant == self.payload('revoked'), 'QDRANT_CREDENTIAL_MISSING')
        if grant != self.payload('revoked'):
            self.write_grant('revoked')
        self.deny(token, self.target)
        if present:
            self.credential.unlink()
        previous = {key: self.record[key] for key in ('generation', 'issued')}
        self.save('BINDING', generation=secrets.token_hex(16), issued=int(time.time()), previous=previous)

    def provision(self):
        if not self.provision_pending():
            self.replace_expired_pending()
            gate.require(self.provision_pending(), 'QDRANT_REPLACEMENT_CREDENTIAL_EXPIRED')

    def provision_pending(self):
        state = self.record['state']
        if state == 'CREATING':
            self.boundary('create', lambda: self.create_collection(self.identity().collection))
            self.save('BINDING')
            state = 'BINDING'
        gate.require(self.collection(self.identity().collection) is not None, 'QDRANT_COLLECTION_MISSING')
        if state == 'BINDING':
            def bind():
                self.create_collection(self.identity().registry)
                grant = self.grant()
                previous = self.record['previous']
                allowed = (None, self.payload('inactive')) if previous is None else (
                    self.payload('revoked', previous['generation']), self.payload('inactive'))
                gate.require(grant in allowed, 'QDRANT_BINDING_NOT_RECONCILABLE')
                self.write_grant('inactive')
            self.boundary('bind', bind)
            self.save('ISSUING')
            state = 'ISSUING'
        if state == 'ISSUING':
            if self.expired():
                return False
            gate.require(self.grant() == self.payload('inactive'), 'QDRANT_GRANT_NOT_INACTIVE')
            def issue():
                token = self.token().encode('ascii')
                if os.path.lexists(self.credential):
                    gate.require(read(self.root, self.credential) == token, 'QDRANT_CREDENTIAL_CHANGED')
                else:
                    publish(self.root, self.credential, token)
                self.deny(token.decode('ascii'), self.target)
            self.boundary('issue', issue)
            self.save('ACTIVATING')
            state = 'ACTIVATING'
        if state == 'ACTIVATING':
            if self.expired():
                return False
            gate.require(self.grant() in (self.payload('inactive'), self.payload('active')),
                         'QDRANT_ACTIVATION_NOT_RECONCILABLE')
            gate.require(read(self.root, self.credential) == self.token().encode('ascii'),
                         'QDRANT_CREDENTIAL_UNUSABLE')
            try:
                self.boundary('activate', lambda: self.write_grant('active'))
                self.verify()
            except gate.Refused:
                # A failed verification must not leave an issued token active.
                self.write_grant('inactive')
                raise
            self.save('READY')
        else:
            gate.require(state == 'READY', 'QDRANT_PROVISION_STATE_INVALID')
            self.verify()
        return True

    def revoke(self):
        state = self.record['state']
        gate.require(state in ('READY', 'REVOKING', 'REVOKED'), 'QDRANT_REVOKE_STATE_INVALID')
        gate.require(self.collection(self.identity().collection) is not None, 'QDRANT_COLLECTION_MISSING')
        if state != 'REVOKED':
            self.save('REVOKING')
            gate.require(self.grant() in (self.payload('active'), self.payload('revoked')),
                         'QDRANT_REVOKE_NOT_RECONCILABLE')
            self.boundary('revoke', lambda: self.write_grant('revoked'))
        gate.require(self.grant() == self.payload('revoked'), 'QDRANT_GRANT_NOT_REVOKED')
        self.deny(self.token(), self.target)
        if os.path.lexists(self.credential):
            gate.require(read(self.root, self.credential) == self.token().encode('ascii'),
                         'QDRANT_CREDENTIAL_CHANGED')
            self.credential.unlink()
        if state != 'REVOKED':
            self.save('REVOKED')

    def cleanup(self):
        state = self.record['state']
        if state not in ('CLEANING', 'CLEANED'):
            self.revoke()
            self.save('CLEANING')
        identity = self.identity()
        def remove():
            grant = self.grant()
            if self.collection(identity.collection) is not None:
                gate.require(grant == self.payload('revoked'), 'QDRANT_DELETE_BINDING_UNKNOWN')
                self.http.call('DELETE', self.target)
            gate.require(self.collection(identity.collection) is None, 'QDRANT_COLLECTION_REMAINS')
            if grant is not None:
                gate.require(grant == self.payload('revoked'), 'QDRANT_DELETE_GRANT_UNKNOWN')
                self.http.call('POST', self.registry + '/points/delete?wait=true', {'points': [self.point_id]})
            if self.collection(identity.registry) is not None:
                count = self.http.call('POST', self.registry + '/points/count', {'exact': True})['count']
                if count == 0:
                    self.http.call('DELETE', self.registry)
        if state != 'CLEANED':
            self.boundary('cleanup', remove)
        gate.require(self.collection(identity.collection) is None and self.grant() is None and
                     not os.path.lexists(self.credential), 'QDRANT_CASE_RESOURCES_REMAIN')
        self.deny(self.token(), self.target)
        if state != 'CLEANED':
            self.save('CLEANED')

    def execute(self, action, peer):
        if self.record is None:
            gate.require(action == 'provision', 'QDRANT_CASE_UNREGISTERED')
            self.save('CREATING', binding=secrets.token_hex(16), generation=secrets.token_hex(16),
                      issued=int(time.time()), previous=None)
        if action == 'recover':
            state = self.record['state']
            action = ('provision' if state in STATES[:4] else
                      'verify' if state == 'READY' else
                      'revoke' if state in ('REVOKING', 'REVOKED') else 'cleanup')
        if action == 'rotate':
            if self.record['state'] == 'REVOKED':
                self.revoke()
                previous = {key: self.record[key] for key in ('generation', 'issued')}
                self.save('BINDING', generation=secrets.token_hex(16), issued=int(time.time()), previous=previous)
            else:
                gate.require(self.record['previous'] is not None and self.record['state'] in
                             ('BINDING', 'ISSUING', 'ACTIVATING', 'READY'), 'QDRANT_ROTATE_STATE_INVALID')
            action = 'provision'
        if action == 'provision':
            self.provision()
        elif action == 'verify':
            gate.require(self.record['state'] == 'READY', 'QDRANT_CASE_NOT_READY')
            self.verify(peer)
        elif action == 'revoke':
            self.revoke()
        elif action == 'cleanup':
            self.cleanup()
        else:
            raise gate.Refused('QDRANT_ACTION_INVALID')
        identity = self.identity()
        return dict(self.record, service='qdrant', collection=identity.collection,
                    registry=identity.registry, grant_point=self.point_id)


def execute_qdrant(store, backend, resources, case_id, action, peer, *, test_ttl=None):
    gate.require(getattr(backend, 'qdrant_key_bound', False), 'QDRANT_BOOTSTRAP_UNBOUND')
    gate.require(test_ttl is None or (type(test_ttl) is int and 15 <= test_ttl <= 120), 'QDRANT_TEST_TTL_INVALID')
    container = resources['container_id']
    http = QdrantHTTP(backend, container, backend.env['WS01_TEST_QDRANT_API_KEY'])
    return QdrantLifecycle(store.root, backend.run, container, case_id, http,
                           ttl=3600 if test_ttl is None else test_ttl).execute(action, peer)
