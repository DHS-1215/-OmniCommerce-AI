"""Start a Case session using a single read-only mounted credential file."""
import asyncio
import os
from pathlib import Path
import re
import stat
import sys

import asyncpg

from postgres_case import Case, Refused, require


CREDENTIAL = Path('/run/ws01/case/password')
PASSWORD = re.compile(rb'[A-Za-z0-9_-]{43,128}\Z')


def read_password(path=CREDENTIAL):
    flags = os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'CASE_CREDENTIAL_INVALID')
            password = os.read(fd, 129)
            require(PASSWORD.fullmatch(password) is not None, 'CASE_CREDENTIAL_INVALID')
            return password.decode('ascii')
        finally:
            os.close(fd)
    except OSError:
        raise Refused('CASE_CREDENTIAL_UNAVAILABLE') from None


async def open_case(run, case_id, database, runtime, *, connect=asyncpg.connect):
    case = Case(run, case_id)
    require(database == case.db and runtime == case.runtime, 'CASE_IDENTITY_MISMATCH')
    password = read_password()
    try:
        conn = await connect(host='postgres', port=5432, database=database, user=runtime,
                             password=password, ssl=False, timeout=5, command_timeout=3)
    except Exception:
        raise Refused('CASE_CONNECTION_REFUSED') from None
    try:
        observed = await conn.fetchrow(
            'SELECT current_database() AS db, current_user AS username')
        require(observed is not None and observed['db'] == case.db and
                observed['username'] == case.runtime, 'CASE_IDENTITY_MISMATCH')
    except Exception:
        await conn.close()
        raise
    return conn


async def verify(run, case_id, database, runtime):
    conn = await open_case(run, case_id, database, runtime)
    await conn.close()


def main():
    try:
        require(len(sys.argv) == 5, 'CASE_ARGUMENT_INVALID')
        asyncio.run(verify(*sys.argv[1:]))
    except Exception:
        print('CASE_RUNTIME_REFUSED', file=sys.stderr)
        return 1
    print('CASE_RUNTIME_IDENTITY_OK')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
