"""Case factory selection tests. These tests never open a database connection."""
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.db.ws01_case import CaseConnectionError, CaseIdentity, connect_case


BACKEND = Path(__file__).resolve().parents[1]
RUN = "ws01st" + "1" * 24
IDENTITY = {
    "WS01_TEST_RUN_ID": RUN,
    "WS01_CASE_RUN": RUN,
    "WS01_CASE_ID": "factory",
    "WS01_CASE_DATABASE_OID": "123",
    "WS01_CASE_ROLE_OID": "456",
}


def run_factory_probe(case_vars, body):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("WS01_CASE_") and k != "WS01_TEST_RUN_ID"}
    env.update({
        "APP_ENV": "test",
        "AUTH_ENABLED": "true",
        "JWT_SECRET_KEY": "test-only-key-for-session-factory-validation",
        "DATABASE_URL": "postgresql+asyncpg://nobody:invalid@invalid.invalid:1/unused",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    env.update(case_vars)
    code = """
import asyncio,sys
sys.path.insert(0, sys.argv[1])
import asyncpg
async def forbidden_connect(*args, **kwargs):
    raise AssertionError("A test attempted a network connection")
asyncpg.connect = forbidden_connect
""" + body
    return subprocess.run(
        [sys.executable, "-B", "-c", code, str(BACKEND)],
        cwd=str(BACKEND), env=env, capture_output=True, text=True, timeout=30,
    )


def test_normal_mode_uses_configured_factory():
    result = run_factory_probe({}, """
import app.db.session as s
from app.services.model_call_log_service import ModelCallLogService
assert s.case_identity is None
assert s.engine.url.host == "invalid.invalid"
assert s.engine.url.database == "unused"
assert s.audit_engine.url == s.engine.url
assert s.engine is not s.audit_engine and s.engine.sync_engine.pool is not s.audit_engine.sync_engine.pool
assert s.AsyncSessionLocal.kw['bind'] is s.engine and s.AuditSessionLocal.kw['bind'] is s.audit_engine
assert ModelCallLogService().session_factory is s.AuditSessionLocal
async def check():
    async with s.AsyncSessionLocal() as business:
        async with ModelCallLogService().session_factory() as log:
            assert business is not log
            assert business.bind is s.engine and log.bind is s.audit_engine
asyncio.run(check())
""")
    assert result.returncode == 0, result.stderr


def test_case_factory_uses_same_identity_for_business_and_log():
    result = run_factory_probe(IDENTITY, """
import app.db.session as s
import inspect
from app.services.model_call_log_service import ModelCallLogService
assert s.case_identity.run == "ws01st" + "1" * 24
assert s.case_identity.case == "factory"
assert s.engine.url.host is None and s.engine.url.database is None
assert s.audit_engine.url.host is None and s.audit_engine.url.database is None
assert s.engine is not s.audit_engine and s.engine.sync_engine.pool is not s.audit_engine.sync_engine.pool
assert s.AsyncSessionLocal.kw['bind'] is s.engine and s.AuditSessionLocal.kw['bind'] is s.audit_engine
assert ModelCallLogService().session_factory is s.AuditSessionLocal
calls=[]
async def fake_connect(identity):
    calls.append(identity)
    return object()
s.connect_case = fake_connect
async def check():
    async with s.AsyncSessionLocal() as business:
        async with ModelCallLogService().session_factory() as log:
            assert business is not log
            assert business.bind is s.engine and log.bind is s.audit_engine
    for engine in (s.engine,s.audit_engine):
        creator=inspect.getclosurevars(engine.sync_engine.pool._creator).nonlocals['async_creator']
        assert creator is s._case_connection
        assert await creator() is not None
    assert calls == [s.case_identity,s.case_identity]
asyncio.run(check())
""")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("changes", [
    {"WS01_TEST_RUN_ID": RUN},
    {"WS01_CASE_RUN": RUN},
    {**IDENTITY, "WS01_CASE_ROLE_OID": ""},
    {**IDENTITY, "WS01_CASE_DATABASE_OID": "0"},
    {**IDENTITY, "WS01_CASE_ID": "../other"},
    {**IDENTITY, "WS01_TEST_RUN_ID": "ws01st" + "2" * 24},
])
def test_partial_or_invalid_case_never_falls_back(changes):
    result = run_factory_probe(changes, """
import app.db.session
raise AssertionError("case selection should have failed")
""")
    assert result.returncode != 0
    assert "WS01_CASE_IDENTITY_INVALID" in result.stderr
    assert "network connection" not in result.stderr


@pytest.mark.anyio
async def test_case_connect_verifies_database_runtime_and_oid_without_network(monkeypatch):
    monkeypatch.setattr("app.db.ws01_case.read_case_password", lambda *args: "not-a-real-credential")
    identity = CaseIdentity.from_environment(IDENTITY)
    valid = {"db": identity.database, "role": identity.role, "db_oid": 123, "role_oid": 456}
    for field in valid:
        conn = AsyncMock()
        conn.fetchrow.return_value = dict(valid, **{field: "wrong"})
        connect = AsyncMock(return_value=conn)
        with pytest.raises(CaseConnectionError, match="DATABASE_IDENTITY_MISMATCH"):
            await connect_case(identity, connect=connect)
        conn.close.assert_awaited_once()
        assert connect.await_args.kwargs["database"] == identity.database
        assert connect.await_args.kwargs["user"] == identity.role
    conn = AsyncMock()
    conn.fetchrow.return_value = valid
    connect = AsyncMock(return_value=conn)
    assert await connect_case(identity, connect=connect) is conn
    assert connect.await_args.kwargs["database"] == identity.database
    assert connect.await_args.kwargs["user"] == identity.role


@pytest.mark.anyio
async def test_missing_credentials_and_connection_failure_do_not_fallback(monkeypatch):
    identity = CaseIdentity.from_environment(IDENTITY)
    connect = AsyncMock()
    monkeypatch.setattr(
        "app.db.ws01_case.read_case_password",
        MockCredentialUnavailable(),
    )
    with pytest.raises(CaseConnectionError, match="CREDENTIAL_UNAVAILABLE"):
        await connect_case(identity, connect=connect)
    connect.assert_not_awaited()

    monkeypatch.setattr("app.db.ws01_case.read_case_password", lambda *args: "test-only")
    connect.side_effect = OSError("connection refused")
    with pytest.raises(CaseConnectionError, match="CASE_CONNECTION_REFUSED"):
        await connect_case(identity, connect=connect)
    connect.assert_awaited_once()
    assert connect.await_args.kwargs["host"] == "postgres"
    assert connect.await_args.kwargs["database"] == identity.database
    assert connect.await_args.kwargs["user"] == identity.role


class MockCredentialUnavailable:
    def __call__(self, *args):
        raise CaseConnectionError("WS01_CASE_CREDENTIAL_UNAVAILABLE")


@pytest.fixture
def anyio_backend():
    return "asyncio"
