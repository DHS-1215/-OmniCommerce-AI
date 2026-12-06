"""Scoped Qdrant test-Case identity and generation-bound JWT contract.

This module does not provision, persist, revoke or clean up any Qdrant resource.
Callers must first attest the V3 Run and protect the signing key.
"""
import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import time

import gate


@dataclass(frozen=True)
class QdrantCase:
    run: str
    case: str
    generation: str
    binding: str | None = None

    def __post_init__(self):
        gate.require(isinstance(self.run, str) and gate.RUN.fullmatch(self.run) is not None and
                     isinstance(self.case, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', self.case) is not None and
                     isinstance(self.generation, str) and re.fullmatch(r'[0-9a-f]{32}', self.generation) is not None and
                     (self.binding is None or (isinstance(self.binding, str) and
                      re.fullmatch(r'[0-9a-f]{32}', self.binding) is not None)),
                     'QDRANT_CASE_IDENTITY_INVALID')

    @property
    def collection(self):
        return self.run + '_case_' + self.case + ('_' + self.binding if self.binding else '')

    @property
    def registry(self):
        return self.run + '_grants'


def _base64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=')


def issue_token(signing_key, case, *, now=None, ttl=3600):
    gate.require(isinstance(case, QdrantCase) and isinstance(signing_key, bytes) and len(signing_key) >= 32 and
                 type(ttl) is int and 1 <= ttl <= 3600, 'QDRANT_TOKEN_INPUT_INVALID')
    now = int(time.time()) if now is None else now
    gate.require(type(now) is int and now > 0, 'QDRANT_TOKEN_INPUT_INVALID')
    payload = {'access': [{'collection': case.collection, 'access': 'rw'}],
               'value_exists': {'collection': case.registry, 'matches': [
                   {'key': 'case', 'value': case.case}, {'key': 'state', 'value': 'active'},
                   {'key': 'generation', 'value': case.generation}]}, 'exp': now + ttl}
    header = _base64(b'{"alg":"HS256","typ":"JWT"}')
    body = _base64(json.dumps(payload, separators=(',', ':')).encode('ascii'))
    signed = header + b'.' + body
    return (signed + b'.' + _base64(hmac.digest(signing_key, signed, hashlib.sha256))).decode('ascii')
