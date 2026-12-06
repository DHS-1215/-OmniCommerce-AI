"""Deterministic Redis Case ACL contract; no provisioning or cleanup side effects."""
from dataclasses import dataclass
import hashlib
import re

import gate


@dataclass(frozen=True)
class RedisCase:
    run: str
    case: str

    def __post_init__(self):
        gate.require(isinstance(self.run, str) and gate.RUN.fullmatch(self.run) is not None and
                     isinstance(self.case, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', self.case) is not None,
                     'REDIS_CASE_IDENTITY_INVALID')

    @property
    def username(self):
        return 'ws01-' + hashlib.sha256((self.run + ':' + self.case).encode('ascii')).hexdigest()[:24]

    @property
    def prefix(self):
        return 'ws01:' + self.run + ':' + self.case + ':'

    def acl_line(self, password_sha256):
        gate.require(isinstance(password_sha256, str) and
                     re.fullmatch(r'[0-9a-f]{64}', password_sha256) is not None,
                     'REDIS_CREDENTIAL_DIGEST_INVALID')
        return (f'user {self.username} reset on #{password_sha256} resetkeys ~{self.prefix}* '
                f'resetchannels &{self.prefix}* -@all +ping +get +set +publish +subscribe +unsubscribe +acl|whoami')
