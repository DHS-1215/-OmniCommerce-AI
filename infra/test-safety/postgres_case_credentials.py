"""PostgreSQL Case wire adapter. Transport authentication belongs to the Broker.

Bind each adapter to a trusted broker session. The broker must authorize reserve,
verifier, activate and revoke for the provisioner, and derive runtime identity
from the authenticated peer when answering password requests (empty request).
"""
import asyncio
import re

from postgres_case import Refused, require

VERIFIER = re.compile(r'SCRAM-SHA-256\$4096:[A-Za-z0-9+/]{22}==\$[A-Za-z0-9+/]{43}=:[A-Za-z0-9+/]{43}=')
PASSWORD = re.compile(r'[A-Za-z0-9_-]{43,128}')
IDENTIFIER = re.compile(r'[a-zA-Z0-9_-]{16,96}')


async def request(transport, operation, body, case, credential_id, states, material=None):
    try:
        async with asyncio.timeout(5):
            response = await transport(operation, body)
    except Exception:
        # Transport errors may include a response body or request diagnostics.
        response = None
    if type(response) is not dict or response.get('status') not in states:
        raise Refused('CASE_BROKER_REFUSED')
    actual_id = response.get('credential_id')
    require(response.get('run') == case.run and response.get('case_id') == case.case_id and
            isinstance(actual_id, str) and IDENTIFIER.fullmatch(actual_id) and
            (credential_id is None or credential_id == actual_id), 'CASE_BROKER_BINDING_MISMATCH')
    expected = {'run', 'case_id', 'credential_id', 'status'}
    if material is None:
        require(set(response) == expected, 'CASE_BROKER_RESPONSE_INVALID')
        return actual_id
    name, pattern = material
    value = response.get(name)
    require(set(response) == expected | {name} and isinstance(value, str) and pattern.fullmatch(value),
            'CASE_BROKER_RESPONSE_INVALID')
    return value


class ProvisionerCredentials:
    def __init__(self, authenticated_request):
        self._transport = authenticated_request

    async def reserve(self, case):
        # Idempotent for the Run/Case tuple. A revoked tuple cannot be reissued.
        return await self._call('reserve', case, None, ('RESERVED', 'ACTIVE'))

    async def verifier(self, case, credential_id):
        return await self._call('verifier', case, credential_id, ('RESERVED', 'ACTIVE'), ('verifier', VERIFIER))

    async def activate(self, case, credential_id):
        await self._call('activate', case, credential_id, ('ACTIVE',))

    async def revoke(self, case, credential_id):
        # A repeated revoke must return the same credential tombstone.
        await self._call('revoke', case, credential_id, ('REVOKED',))

    async def _call(self, operation, case, credential_id, states, material=None):
        body = {'run': case.run, 'case_id': case.case_id}
        if credential_id is not None:
            body['credential_id'] = credential_id
        return await request(self._transport, operation, body, case, credential_id, states, material)


class RuntimeCredentials:
    def __init__(self, authenticated_request):
        self._transport = authenticated_request

    async def password(self, case, credential_id):
        require(isinstance(credential_id, str) and IDENTIFIER.fullmatch(credential_id),
                'CASE_BROKER_BINDING_MISMATCH')
        return await request(self._transport, 'password', {}, case, credential_id,
                             ('ACTIVE',), ('password', PASSWORD))
