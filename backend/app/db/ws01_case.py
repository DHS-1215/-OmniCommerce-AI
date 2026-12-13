"""Fail-closed PostgreSQL connections for explicitly selected WS-01 test Cases."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
from dataclasses import dataclass

import asyncpg


class CaseConnectionError(RuntimeError):
    """A non-secret error identifying a refused test connection."""


@dataclass(frozen=True)
class CaseIdentity:
    run: str
    case: str
    database_oid: int
    role_oid: int

    @classmethod
    def from_environment(cls, environ):
        names = ('WS01_CASE_RUN', 'WS01_CASE_ID', 'WS01_CASE_DATABASE_OID', 'WS01_CASE_ROLE_OID')
        if not any(name in environ for name in (*names, 'WS01_TEST_RUN_ID')):
            return None
        values = [environ.get(name, '') for name in names]
        if (not re.fullmatch(r'ws01st[0-9a-f]{24}', values[0]) or
                not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', values[1]) or
                (environ.get('WS01_TEST_RUN_ID') is not None and
                 environ['WS01_TEST_RUN_ID'] != values[0]) or
                not all(re.fullmatch(r'[1-9][0-9]{0,9}', value) and int(value) <= 4294967295
                        for value in values[2:])):
            raise CaseConnectionError('WS01_CASE_IDENTITY_INVALID')
        return cls(values[0], values[1], int(values[2]), int(values[3]))

    @property
    def key(self):
        return hashlib.sha256(f'{self.run}:{self.case}'.encode('ascii')).hexdigest()[:40]

    @property
    def database(self):
        return 'ws01_db_' + self.key

    @property
    def role(self):
        return 'ws01_rt_' + self.key


def read_case_password(path=Path('/run/ws01/case/password')):
    flags = os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            data = os.read(fd, 129)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not re.fullmatch(rb'[A-Za-z0-9_-]{43,128}', data):
                raise CaseConnectionError('WS01_CASE_CREDENTIAL_INVALID')
            return data.decode('ascii')
        finally:
            os.close(fd)
    except OSError:
        raise CaseConnectionError('WS01_CASE_CREDENTIAL_UNAVAILABLE') from None


async def connect_case(identity, *, connect=None, password_path=Path('/run/ws01/case/password')):
    password = read_case_password(password_path)
    try:
        connection = await (connect or asyncpg.connect)(host='postgres', port=5432,
                         database=identity.database, user=identity.role, password=password,
                         ssl=False, timeout=5, command_timeout=3)
    except Exception:
        raise CaseConnectionError('WS01_CASE_CONNECTION_REFUSED') from None
    try:
        row = await connection.fetchrow('''SELECT current_database() AS db, current_user AS role,
            (SELECT oid::bigint FROM pg_catalog.pg_database WHERE datname=current_database()) AS db_oid,
            (SELECT oid::bigint FROM pg_catalog.pg_roles WHERE rolname=current_user) AS role_oid''')
        if (row is None or row['db'] != identity.database or row['role'] != identity.role or
                row['db_oid'] != identity.database_oid or row['role_oid'] != identity.role_oid):
            raise CaseConnectionError('WS01_CASE_DATABASE_IDENTITY_MISMATCH')
        return connection
    except Exception:
        await connection.close()
        raise CaseConnectionError('WS01_CASE_DATABASE_IDENTITY_MISMATCH') from None
