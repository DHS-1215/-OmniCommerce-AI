"""No database: pool wiring, budget and transaction lifecycle contracts."""
import asyncio
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.pool import QueuePool

from app.core.config import Settings
from app.db import session
from app.services.agent_log_transaction import AgentAuditError, AgentLogSessionFactory, agent_log_session
from app.services.model_call_log_service import ModelCallLogService


def test_factories_bind_distinct_pools():
    assert session.engine is not session.audit_engine
    assert session.engine.sync_engine.pool is not session.audit_engine.sync_engine.pool
    assert session.engine.sync_engine.hide_parameters and session.audit_engine.sync_engine.hide_parameters
    assert session.AsyncSessionLocal.kw['bind'] is session.engine
    assert session.AuditSessionLocal.kw['bind'] is session.audit_engine
    assert AgentLogSessionFactory is session.AuditSessionLocal
    assert ModelCallLogService().session_factory is session.AuditSessionLocal
    assert session.engine.sync_engine.pool.size() + session.engine.sync_engine.pool._max_overflow + \
        session.audit_engine.sync_engine.pool.size() + session.audit_engine.sync_engine.pool._max_overflow <= \
        session.settings.db_worker_connection_budget


@pytest.mark.parametrize('values', [
    {'DB_BUSINESS_POOL_SIZE': 0}, {'DB_AUDIT_MAX_OVERFLOW': -1},
    {'DB_AUDIT_POOL_TIMEOUT': 0}, {'DB_AUDIT_POOL_TIMEOUT': math.inf},
    {'DB_BUSINESS_POOL_SIZE': 11},
])
def test_budget_rejects_invalid_or_excess_capacity(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, JWT_SECRET_KEY='test-secret', **values)


def test_sql_echo_hides_sensitive_parameters(monkeypatch, caplog, capsys):
    engines = Mock()
    monkeypatch.setattr(session, "create_async_engine", engines)
    monkeypatch.setattr(session, "case_identity", None)
    monkeypatch.setattr(session, "settings", Settings(_env_file=None, APP_DEBUG=True, DB_SQL_ECHO=False))
    session._create_engine(pool_size=1, max_overflow=0, pool_timeout=1)
    assert engines.call_args.kwargs["echo"] is False
    monkeypatch.setattr(session, "settings", Settings(_env_file=None, APP_DEBUG=False, DB_SQL_ECHO=True))
    session._create_engine(pool_size=1, max_overflow=0, pool_timeout=1)
    options = engines.call_args.kwargs
    assert options["echo"] is True and options["hide_parameters"] is True

    # Exercise real SQLAlchemy statement logging with a fake DBAPI connection.
    dbapi = Mock()
    cursor = dbapi.cursor.return_value
    cursor.fetchone.return_value = (0,)
    cursor.description = None
    engine = create_engine("sqlite://", creator=lambda: dbapi, echo=options["echo"],
                           hide_parameters=options["hide_parameters"])
    marker = "WS03_SECRET_INPUT_SENTINEL"
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT :value"), {"value": marker})
    finally:
        engine.dispose()
    cursor.execute.assert_any_call("SELECT ?", (marker,))
    assert "SELECT ?" in caplog.text and "SQL parameters hidden" in caplog.text
    assert marker not in caplog.text
    output = capsys.readouterr()
    assert marker not in output.out + output.err


@pytest.mark.anyio
async def test_case_creator_and_factories_share_verified_identity(monkeypatch):
    identity = object()
    connect = AsyncMock(return_value=object())
    monkeypatch.setattr(session, 'case_identity', identity)
    monkeypatch.setattr(session, 'connect_case', connect)
    await session._case_connection()
    connect.assert_awaited_once_with(identity)
    captured = []
    monkeypatch.setattr(session, 'create_async_engine', lambda url, **kw: captured.append((url, kw)) or object())
    session._create_engine(pool_size=2, max_overflow=0, pool_timeout=1)
    session._create_engine(pool_size=1, max_overflow=0, pool_timeout=1)
    assert all(url == 'postgresql+asyncpg://' and options['async_creator'] is session._case_connection
               and options['hide_parameters'] for url, options in captured)


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.mark.anyio
async def test_lifespan_disposes_both_even_if_one_fails(monkeypatch):
    from app import main
    audit, business = AsyncMock(side_effect=RuntimeError('audit dispose')), AsyncMock()
    monkeypatch.setattr(main, 'audit_engine', SimpleNamespace(dispose=audit))
    monkeypatch.setattr(main, 'engine', SimpleNamespace(dispose=business))
    with pytest.raises(RuntimeError, match='audit dispose'):
        async with main.lifespan(main.app):
            pass
    audit.assert_awaited_once()
    business.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize('cancel', [False, True])
async def test_audit_failure_or_cancellation_rolls_back_and_closes(cancel):
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock(), closed=False)
    class Resource:
        async def __aenter__(self): return db
        async def __aexit__(self, *_): db.closed = True
    with pytest.raises(asyncio.CancelledError if cancel else AgentAuditError):
        async with agent_log_session(Resource):
            if cancel: raise asyncio.CancelledError()
            raise ValueError('audit failure')
    assert db.closed
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


def test_audit_pool_exhaustion_is_bounded_and_business_pool_independent():
    class Connection:
        def rollback(self): pass
        def close(self): pass
    business = QueuePool(Connection, pool_size=1, max_overflow=0, timeout=.05)
    audit = QueuePool(Connection, pool_size=1, max_overflow=0, timeout=.05)
    one = business.connect()
    two = audit.connect()
    try:
        with pytest.raises(PoolTimeout): audit.connect()
        assert business.checkedout() == 1 and audit.checkedout() == 1
    finally:
        one.close(); two.close()
        assert business.checkedout() == audit.checkedout() == 0
        business.dispose(); audit.dispose()


@pytest.mark.anyio
async def test_audit_checkout_timeout_preserves_exception_contract():
    class Resource:
        async def __aenter__(self): raise PoolTimeout('bounded checkout')
        async def __aexit__(self, *_): pass
    with pytest.raises(AgentAuditError) as caught:
        async with agent_log_session(Resource):
            pytest.fail('checkout must fail first')
    assert isinstance(caught.value.__cause__, PoolTimeout)
