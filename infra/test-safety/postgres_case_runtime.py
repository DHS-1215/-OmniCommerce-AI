"""One-request PostgreSQL Runtime. Client identity arrives only over stdin."""
import asyncio
import json
import os
import sys

import asyncpg

from postgres_case import Case, require
from postgres_case_credentials import IDENTIFIER, RuntimeCredentials
from secret_broker import HEX, LIMIT
from secret_broker_transport import RuntimeTransport


BROKER = ('host.docker.internal', 54947)
BROKER_NAME = '127.0.0.1'
MATERIAL = ('certificate', 'private_key', 'trust')


def decode_packet(raw):
    require(0 < len(raw) <= LIMIT and raw.endswith(b'\n') and raw.count(b'\n') == 1,
            'RUNTIME_PACKET_INVALID')
    packet = json.loads(raw)
    require(type(packet) is dict and set(packet) == {
        'run', 'case_id', 'credential_id', 'container_id', *MATERIAL
    } and all(type(value) is str and value for value in packet.values()), 'RUNTIME_PACKET_INVALID')
    require(IDENTIFIER.fullmatch(packet['credential_id']) and HEX.fullmatch(packet['container_id']),
            'RUNTIME_PACKET_INVALID')
    return Case(packet['run'], packet['case_id']), packet


async def verify_database(raw):
    case, packet = decode_packet(raw)
    transport = RuntimeTransport(BROKER, BROKER_NAME, {key: packet[key] for key in MATERIAL})
    password = await RuntimeCredentials(transport).password(case, packet['credential_id'])
    async with asyncio.timeout(8):
        conn = await asyncpg.connect(host='postgres', port=5432, database=case.db,
                                     user=case.runtime, password=password, ssl=False,
                                     timeout=5, command_timeout=3)
        try:
            row = await conn.fetchrow('SELECT current_database() AS db, current_user AS username')
            require((row['db'], row['username']) == (case.db, case.runtime), 'RUNTIME_SQL_IDENTITY_MISMATCH')
        finally:
            await conn.close(timeout=2)


def main():
    try:
        require(not sys.stdin.isatty(), 'RUNTIME_TTY_REFUSED')
        raw = sys.stdin.buffer.read(LIMIT + 1)
        # Close fd 0 itself: sys.stdin is normally constructed with closefd=False.
        os.close(0)
        asyncio.run(verify_database(raw))
    except Exception:
        print('WS01_RUNTIME_REFUSED', file=sys.stderr)
        return 1
    print('WS01_RUNTIME_SQL_IDENTITY_OK')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
