"""Durable creation intent for one local Provisioner helper."""
import json
import hashlib
import os
from pathlib import Path
import secrets
import re

import gate
import run_inputs


class Intent:
    def __init__(self, root, run):
        self.root = Path(root).absolute()
        self.path = self.root / (run + '.local-intent.json')
        self.run = run

    def begin(self, case_id, batch, action, image_id, network_id):
        run_inputs.state_acl(self.root)
        record = {'version': 1, 'run': self.run, 'case': case_id, 'batch': batch,
                  'action': action, 'image': image_id, 'network': network_id,
                  'state': 'CREATE_INTENT', 'container_id': None}
        try:
            with self.path.open('x', encoding='utf-8', newline='\n') as stream:
                json.dump(record, stream, sort_keys=True, separators=(',', ':'))
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            raise gate.Refused('UNRESOLVED_INTENT_REQUIRES_REVIEW') from None
        run_inputs.state_acl(self.root, self.path)
        return record

    def read(self, case_id, action, image_id, network_id):
        run_inputs.state_acl(self.root, self.path)
        with run_inputs.guard(self.path):
            try:
                record = json.loads(self.path.read_bytes())
            except (ValueError, OSError):
                raise gate.Refused('INTENT_INVALID') from None
        fields = {'version', 'run', 'case', 'batch', 'action', 'image', 'network',
                  'state', 'container_id'}
        complete = type(record) is dict and record.get('state') == 'COMPLETED'
        if complete:
            fields |= {'exit_code', 'result', 'result_sha256'}
        gate.require(type(record) is dict and set(record) == fields and
                     record['version'] == 1 and record['run'] == self.run and
                     record['case'] == case_id and record['action'] == action and
                     record['image'] == image_id and record['network'] == network_id and
                     isinstance(record['batch'], str) and
                     re.fullmatch(r'[0-9a-f]{32}', record['batch']) is not None and
                     record['state'] in ('CREATE_INTENT', 'CREATED', 'COMPLETED'), 'INTENT_MISMATCH')
        cid = record['container_id']
        gate.require((record['state'] == 'CREATE_INTENT' and cid is None) or
                     (record['state'] in ('CREATED', 'COMPLETED') and isinstance(cid, str) and
                      re.fullmatch(r'[0-9a-f]{64}', cid) is not None), 'INTENT_INVALID')
        if complete:
            result = record['result']
            gate.require(type(record['exit_code']) is int and record['exit_code'] == 0 and
                         isinstance(result, str) and len(result) <= 1024 and
                         isinstance(record['result_sha256'], str) and
                         re.fullmatch(r'[0-9a-f]{64}', record['result_sha256']) is not None and
                         hashlib.sha256(result.encode('utf-8')).hexdigest() == record['result_sha256'],
                         'INTENT_RESULT_INVALID')
        return record

    def register(self, record, container_id):
        gate.require(record['state'] == 'CREATE_INTENT' and
                     isinstance(container_id, str) and len(container_id) == 64 and
                     all(c in '0123456789abcdef' for c in container_id), 'HELPER_ID_INVALID')
        return self._publish(record, dict(record, state='CREATED', container_id=container_id))

    def complete(self, record, result):
        gate.require(record['state'] == 'CREATED' and isinstance(result, str) and len(result) <= 1024,
                     'INTENT_RESULT_INVALID')
        updated = dict(record, state='COMPLETED', exit_code=0, result=result,
                       result_sha256=hashlib.sha256(result.encode('utf-8')).hexdigest())
        return self._publish(record, updated)

    def _publish(self, record, updated):
        run_inputs.state_acl(self.root, self.path)
        with run_inputs.guard(self.path):
            gate.require(json.loads(self.path.read_bytes()) == record, 'INTENT_CHANGED')
        temporary = self.root / ('.' + self.run + '.intent.' + secrets.token_hex(12) + '.tmp')
        try:
            with temporary.open('x', encoding='utf-8', newline='\n') as stream:
                json.dump(updated, stream, sort_keys=True, separators=(',', ':'))
                stream.flush()
                os.fsync(stream.fileno())
            run_inputs.state_acl(self.root, temporary)
            os.replace(temporary, self.path)
            run_inputs.state_acl(self.root, self.path)
            gate.require(json.loads(self.path.read_bytes()) == updated, 'INTENT_CHANGED')
        finally:
            if temporary.exists():
                temporary.unlink()
        return updated
