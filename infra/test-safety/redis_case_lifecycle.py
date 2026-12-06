"""Redis Case authorization operations for an already attested test instance.

The caller owns durable Case state and must serialize operations on each Case.
The attestation callback must raise if the connected server is not the bound run.
"""
import hashlib
from itertools import islice
import re
import secrets

import gate
from redis_case_identity import RedisCase


class RedisCases:
    def __init__(self, run, admin, attest):
        gate.require(isinstance(run, str) and gate.RUN.fullmatch(run) is not None and callable(attest),
                     'REDIS_BINDING_INVALID')
        self.run, self.admin, self.attest = run, admin, attest

    def _case(self, case_id):
        self.attest(self.admin, self.run)
        return RedisCase(self.run, case_id)

    def configure(self, case_id, password):
        """Replace the Case ACL and immediately invalidate any previous password."""
        case = self._case(case_id)
        gate.require(isinstance(password, str) and
                     re.fullmatch(r'[A-Za-z0-9_-]{43,128}', password) is not None,
                     'REDIS_CREDENTIAL_INVALID')
        digest = hashlib.sha256(password.encode('ascii')).hexdigest()
        # Send individual arguments: redis-py does not parse an ACL file line.
        self.admin.execute_command('ACL', 'SETUSER', case.username,
                                   *case.acl_line(digest).split()[2:])
        self.admin.execute_command('CLIENT', 'KILL', 'USER', case.username)
        return case

    def verify_runtime(self, case_id, client):
        """Check the authenticated user and a scoped round trip on the attested server.

        The verification key remains within the Case namespace until cleanup.
        The caller supplies a client connected to the same attested instance.
        """
        case = self._case(case_id)
        self.attest(client, self.run)
        user = client.execute_command('ACL', 'WHOAMI')
        if isinstance(user, bytes):
            user = user.decode('ascii', errors='replace')
        gate.require(user == case.username, 'REDIS_RUNTIME_IDENTITY_MISMATCH')
        key = case.prefix + 'verify:' + secrets.token_hex(16)
        value = secrets.token_hex(16)
        gate.require(bool(client.set(key, value)), 'REDIS_RUNTIME_WRITE_FAILED')
        actual = client.get(key)
        gate.require(actual == value or actual == value.encode('ascii'), 'REDIS_RUNTIME_READ_FAILED')

    def revoke(self, case_id):
        case = self._case(case_id)
        # Killing existing connections is necessary: ACL changes alone do not
        # terminate already authenticated connections.
        self.admin.execute_command('ACL', 'SETUSER', case.username, 'off', 'resetpass')
        self.admin.execute_command('CLIENT', 'KILL', 'USER', case.username)

    def cleanup(self, case_id):
        case = self._case(case_id)
        self.revoke(case_id)
        # Restart SCAN after each bounded batch: deletion while scanning can skip
        # keys. The Case must remain quiescent during cleanup.
        while True:
            keys = list(islice(self.admin.scan_iter(match=case.prefix + '*', count=256), 256))
            if not keys:
                break
            for offset in range(0, len(keys), 256):
                self.admin.delete(*keys[offset:offset + 256])
        self.admin.execute_command('ACL', 'DELUSER', case.username)
