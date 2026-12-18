"""Orchestration substitutes only: these do not prove PostgreSQL semantics."""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects.postgresql.dml import Insert
from sqlalchemy.sql.selectable import Select
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.idempotency_command import AuditContext, DomainCommand
from app.core.resource_authorization import AuthorizationContext
from app.services.idempotency_transaction_service import IdempotencyError, IdempotencyTransactionService


@pytest.fixture
def anyio_backend(): return "asyncio"


class Result:
    def __init__(self, value): self.value = value
    def scalar_one(self): return self.value
    def scalar_one_or_none(self): return self.value


class Store:
    def __init__(self): self.records = {}; self.lock = asyncio.Lock(); self.resources = {}


class Session:
    def __init__(self, store, *, commit_failure=False, timeout=False):
        self.store, self.commit_failure, self.timeout = store, commit_failure, timeout
        self.active = False; self.pending = None; self.pending_resource = None; self.acquired = False; self.rollbacks = 0; self.commits = 0
    def in_transaction(self): return self.active
    @asynccontextmanager
    async def begin(self):
        self.active = True
        try:
            yield
            if self.commit_failure == "after" and self.pending:
                self.store.records[self.scope] = self.pending
            if self.commit_failure: raise ConnectionError("commit result unknown")
            if self.pending: self.store.records[self.scope] = self.pending
            if self.pending_resource: self.store.resources[self.pending_resource.id] = self.pending_resource
            self.commits += 1
        except BaseException:
            self.rollbacks += 1
            raise
        finally:
            self.active = False
            if self.acquired: self.store.lock.release()
    async def execute(self, stmt, params=None):
        if isinstance(stmt, Insert):
            if self.timeout:
                raise DBAPIError("insert", {}, SimpleNamespace(sqlstate="55P03"))
            await self.store.lock.acquire(); self.acquired = True
            values = stmt.compile().params
            self.scope = (values["tenant_id"], values["principal_id"], values["operation"], values["key_hash"])
            record = self.store.records.get(self.scope)
            if record is not None: return Result(None)
            self.pending = SimpleNamespace(**values)
            return Result(values["id"])
        if isinstance(stmt, Select):
            return Result(self.pending or self.store.records.get(self.scope))
        return Result("0")
    async def flush(self): pass


@pytest.fixture
def context():
    return AuthorizationContext(uuid4(), uuid4(), "operator")


def arguments(context, *, root="root", fields=None, keys=None, version="v1"):
    return dict(principal=context, root_key=root, command=DomainCommand("ticket.create", fields or {"title": "x"}),
                audit=AuditContext({}), key_version=version, keys=keys or {"v1": b"key"},
                make_snapshot=lambda resource: {"id": str(resource.id)})


@pytest.mark.anyio
async def test_first_replay_conflict_and_different_key(context):
    store = Store(); service = IdempotencyTransactionService()
    resource = SimpleNamespace(id=uuid4())
    create = AsyncMock(return_value=resource); read = AsyncMock(return_value=resource)
    one = await service.execute(Session(store), **arguments(context), create=create, read_authorized=read)
    replay = await service.execute(Session(store), **arguments(context), create=create, read_authorized=read)
    assert one.business_commit_status == replay.business_commit_status == "COMMITTED"
    assert not one.replayed and replay.replayed and replay.resource == one.resource == {"id": str(resource.id)}
    create.assert_awaited_once(); read.assert_awaited_once()
    with pytest.raises(IdempotencyError) as error:
        await service.execute(Session(store), **arguments(context, fields={"title": "different"}), create=create, read_authorized=read)
    assert error.value.code == "IDEMPOTENCY_KEY_CONFLICT"
    await service.execute(Session(store), **arguments(context, root="other"), create=create, read_authorized=read)
    assert create.await_count == 2 and len(store.records) == 2


@pytest.mark.anyio
async def test_simulated_competition_calls_business_once(context):
    store = Store(); resource = SimpleNamespace(id=uuid4()); calls = []
    async def create(*args): calls.append(1); await asyncio.sleep(0.02); return resource
    service = IdempotencyTransactionService()
    results = await asyncio.gather(*(service.execute(Session(store), **arguments(context), create=create,
                                    read_authorized=AsyncMock(return_value=resource)) for _ in range(2)))
    assert len(calls) == 1 and sorted(item.replayed for item in results) == [False, True]


@pytest.mark.anyio
async def test_timeout_and_commit_failure_are_unknown(context):
    store = Store(); service = IdempotencyTransactionService()
    create = AsyncMock(return_value=SimpleNamespace(id=uuid4())); read = AsyncMock()
    with pytest.raises(IdempotencyError) as timeout:
        await service.execute(Session(store, timeout=True), **arguments(context), create=create, read_authorized=read)
    assert timeout.value.code == "IDEMPOTENCY_IN_PROGRESS" and timeout.value.business_commit_status == "UNKNOWN"
    create.assert_not_awaited()
    with pytest.raises(IdempotencyError) as error:
        await service.execute(Session(store, commit_failure=True), **arguments(context), create=create, read_authorized=read)
    assert error.value.business_commit_status == "UNKNOWN" and isinstance(error.value.__cause__, ConnectionError)
    assert not store.records


@pytest.mark.anyio
async def test_failed_business_write_rolls_back_and_can_retry(context):
    store = Store(); service = IdempotencyTransactionService(); session = Session(store)
    with pytest.raises(ValueError):
        await service.execute(session, **arguments(context), create=AsyncMock(side_effect=ValueError("write")), read_authorized=AsyncMock())
    assert session.rollbacks == 1 and not store.records
    result = await service.execute(Session(store), **arguments(context), create=AsyncMock(return_value=SimpleNamespace(id=uuid4())), read_authorized=AsyncMock())
    assert not result.replayed and len(store.records) == 1


@pytest.mark.anyio
async def test_history_key_required_and_replay_authorization(context):
    store = Store(); service = IdempotencyTransactionService(); resource = SimpleNamespace(id=uuid4())
    create = AsyncMock(return_value=resource)
    await service.execute(Session(store), **arguments(context, keys={"old": b"old"}, version="old"), create=create, read_authorized=AsyncMock())
    with pytest.raises(ValueError, match="unavailable"):
        await service.execute(Session(store), **arguments(context, keys={"new": b"new"}, version="new"), create=create, read_authorized=AsyncMock())
    denied = AsyncMock(side_effect=PermissionError("denied"))
    with pytest.raises(PermissionError):
        await service.execute(Session(store), **arguments(context, keys={"new": b"new", "old": b"old"}, version="new"), create=create, read_authorized=denied)
    create.assert_awaited_once(); denied.assert_awaited_once()
    result = await service.execute(Session(store), **arguments(context, keys={"new": b"new", "old": b"old"}, version="new"), create=create, read_authorized=AsyncMock(return_value=resource))
    assert result.replayed and result.resource == {"id": str(resource.id)}


@pytest.mark.anyio
async def test_unknown_committed_then_same_key_replays(context):
    store = Store(); service = IdempotencyTransactionService(); resource = SimpleNamespace(id=uuid4())
    create = AsyncMock(return_value=resource)
    with pytest.raises(IdempotencyError) as error:
        await service.execute(Session(store, commit_failure="after"), **arguments(context), create=create, read_authorized=AsyncMock())
    assert error.value.business_commit_status == "UNKNOWN"
    replay = await service.execute(Session(store), **arguments(context), create=create, read_authorized=AsyncMock(return_value=resource))
    assert replay.replayed and create.await_count == 1


@pytest.mark.anyio
async def test_principal_isolation_and_unresolved_record(context):
    store = Store(); service = IdempotencyTransactionService()
    create = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    await service.execute(Session(store), **arguments(context), create=create, read_authorized=AsyncMock())
    other = AuthorizationContext(uuid4(), context.tenant_id, "operator")
    await service.execute(Session(store), **arguments(other), create=create, read_authorized=AsyncMock())
    assert create.await_count == 2
    next(iter(store.records.values())).status = "processing"
    with pytest.raises(IdempotencyError) as error:
        await service.execute(Session(store), **arguments(context), create=create, read_authorized=AsyncMock())
    assert error.value.code == "IDEMPOTENCY_OUTCOME_UNRESOLVED" and create.await_count == 2


@pytest.mark.anyio
async def test_existing_transaction_is_not_implicitly_committed(context):
    session = Session(Store()); session.active = True
    create = AsyncMock()
    with pytest.raises(IdempotencyError) as error:
        await IdempotencyTransactionService().execute(session, **arguments(context), create=create, read_authorized=AsyncMock())
    assert error.value.code == "IDEMPOTENCY_TRANSACTION_ALREADY_ACTIVE"
    assert session.commits == session.rollbacks == 0
    create.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("fault,status", [(None, "COMMITTED"), ("write", "NOT_COMMITTED"), ("commit", "UNKNOWN"), ("close", "COMMITTED")])
async def test_tool_session_adapter_uses_one_transaction(context, fault, status):
    from app.tools.write_transaction import execute_idempotent_write_tool
    store = Store(); session = Session(store, commit_failure=fault == "commit")
    session.info = {}
    async def enter(): return session
    class ToolSession:
        async def __aenter__(self): return await enter()
        async def __aexit__(self, *args):
            if fault == "close": raise OSError("close failure")
    attempts = []
    async def create(db, command, audit):
        attempts.append(1)
        assert db is session and db.active
        if fault == "write": raise ValueError("write failure")
        db.pending_resource = SimpleNamespace(id=uuid4())
        return db.pending_resource
    async def operation(db):
        return await IdempotencyTransactionService().execute(db, **arguments(context), create=create, read_authorized=AsyncMock())
    result = await execute_idempotent_write_tool(name="create_customer_service_ticket", factory=ToolSession,
                                                  caller=SimpleNamespace(info={"principal": "trusted"}),
                                                  operation=operation, convert=lambda value: value)
    assert result.business_commit_status == status
    assert result.success == (fault is None)
    assert attempts == [1] and session.info == {"principal": "trusted"}
    assert session.commits == (1 if fault in {None, "close"} else 0)
    assert session.rollbacks == (1 if fault in {"write", "commit"} else 0)
    assert bool(store.records) == bool(store.resources) == (fault in {None, "close"})


@pytest.mark.anyio
async def test_snapshot_failure_rolls_back_business_and_record(context):
    store = Store(); session = Session(store)
    async def create(db, command, audit):
        db.pending_resource = SimpleNamespace(id=uuid4())
        return db.pending_resource
    args = arguments(context)
    args["make_snapshot"] = lambda resource: {"unserializable": object()}
    with pytest.raises(TypeError) as error:
        await IdempotencyTransactionService().execute(session, **args, create=create, read_authorized=AsyncMock())
    assert error.value.business_commit_status == "NOT_COMMITTED"
    assert session.rollbacks == 1 and not store.records and not store.resources


@pytest.mark.anyio
async def test_tool_adapter_same_key_replays_without_second_create(context):
    from app.tools.write_transaction import execute_idempotent_write_tool
    store = Store(); sessions = []
    class ToolSession:
        async def __aenter__(self):
            self.db = Session(store); self.db.info = {}; sessions.append(self.db); return self.db
        async def __aexit__(self, *args): pass
    create = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    async def operation(db):
        return await IdempotencyTransactionService().execute(db, **arguments(context), create=create, read_authorized=AsyncMock(return_value=object()))
    async def invoke():
        return await execute_idempotent_write_tool(name="create_customer_service_ticket", factory=ToolSession,
                                                   caller=SimpleNamespace(info={}), operation=operation, convert=lambda x: x)
    first, second = await invoke(), await invoke()
    assert first.success and second.success and first.data == second.data
    assert first.business_commit_status == second.business_commit_status == "COMMITTED"
    assert create.await_count == 1 and [item.commits for item in sessions] == [1, 1]


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["missing_key", "invalid_root", "history_key", "restore", "query"])
async def test_unverified_history_never_claims_not_committed(context, fault):
    store = Store(); service = IdempotencyTransactionService()
    resource = SimpleNamespace(id=uuid4()); create = AsyncMock(return_value=resource)
    await service.execute(Session(store), **arguments(context, keys={"old": b"old"}, version="old"),
                          create=create, read_authorized=AsyncMock())
    class FaultSession(Session):
        def __init__(self): super().__init__(store); self.settings = 0
        async def execute(self, stmt, params=None):
            if params and "timeout" in params:
                self.settings += 1
                if fault == "restore" and self.settings == 2:
                    raise RuntimeError("restore failed")
            if fault == "query" and isinstance(stmt, Select):
                raise RuntimeError("history query failed")
            return await super().execute(stmt, params)
    args = arguments(context, keys={"new": b"new"}, version="new")
    if fault == "missing_key": args["keys"] = {}
    if fault == "invalid_root": args["root_key"] = ""
    with pytest.raises((ValueError, RuntimeError)) as caught:
        await service.execute(FaultSession(), **args, create=create, read_authorized=AsyncMock())
    assert caught.value.business_commit_status == "UNKNOWN"
    if fault in {"missing_key", "invalid_root"}:
        assert caught.value.attempt_commit_status == "NOT_COMMITTED"
        assert caught.value.historical_commit_status == "UNKNOWN"
    assert create.await_count == 1 and len(store.records) == 1


@pytest.mark.anyio
async def test_tool_session_creation_failure_keeps_history_unknown():
    from app.tools.write_transaction import execute_idempotent_write_tool
    operation = AsyncMock()
    def factory(): raise OSError("session unavailable")
    result = await execute_idempotent_write_tool(name="ticket", factory=factory,
        caller=SimpleNamespace(info={}), operation=operation, convert=lambda value: value)
    assert not result.success and result.business_commit_status == "UNKNOWN"
    operation.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("adapter", [False, True])
@pytest.mark.parametrize("phase,cleanup_failure,expected", [
    ("write", False, "NOT_COMMITTED"), ("write", True, "NOT_COMMITTED"),
    ("commit", False, "UNKNOWN"), ("commit", True, "UNKNOWN"),
])
async def test_cancellation_survives_transaction_exit(context, adapter, phase, cleanup_failure, expected):
    from app.tools.write_transaction import execute_idempotent_write_tool
    store = Store(); waiting = asyncio.Event(); calls = []
    class CancelSession(Session):
        def __init__(self): super().__init__(store); self.info = {}; self.closed = False
        async def __aenter__(self): return self
        async def __aexit__(self, *args): self.closed = True
        @asynccontextmanager
        async def begin(self):
            self.active = True
            try:
                try:
                    yield
                    if phase == "commit":
                        waiting.set(); await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.rollbacks += 1
                    if cleanup_failure:
                        raise DBAPIError("rollback", {}, RuntimeError("cleanup"))
                    raise
            finally:
                self.active = False
                if self.acquired: self.store.lock.release()
    session = CancelSession()
    async def create(*args):
        calls.append("create")
        if phase == "write":
            waiting.set(); await asyncio.Event().wait()
        return SimpleNamespace(id=uuid4())
    async def operation(db):
        return await IdempotencyTransactionService().execute(db, **arguments(context), create=create, read_authorized=AsyncMock())
    async def invoke():
        if adapter:
            return await execute_idempotent_write_tool(name="ticket", factory=lambda: session,
                caller=SimpleNamespace(info={}), operation=operation, convert=lambda value: value)
        return await operation(session)
    task = asyncio.create_task(invoke())
    await asyncio.wait_for(waiting.wait(), 2); task.cancel()
    with pytest.raises(asyncio.CancelledError) as caught: await task
    assert caught.value.business_commit_status == expected
    assert calls == ["create"] and session.rollbacks == 1 and not session.active
    assert session.closed == adapter
    if cleanup_failure: assert isinstance(caught.value.__cause__, DBAPIError)


@pytest.mark.anyio
@pytest.mark.parametrize("failure,expected", [("rejected", "NOT_COMMITTED"), ("disconnect", "UNKNOWN")])
async def test_commit_error_evidence_controls_status(context, failure, expected):
    store = Store(); calls = []
    class CommitFailure(Session):
        @asynccontextmanager
        async def begin(self):
            self.active = True
            try:
                yield
                if failure == "rejected":
                    raise IntegrityError("commit", {}, SimpleNamespace(sqlstate="23505"))
                raise DBAPIError("commit", {}, ConnectionError("lost"))
            finally:
                self.active = False
                if self.acquired: self.store.lock.release()
    async def create(*args):
        calls.append("create")
        return SimpleNamespace(id=uuid4())
    with pytest.raises(IdempotencyError) as caught:
        await IdempotencyTransactionService().execute(CommitFailure(store), **arguments(context),
                                                       create=create, read_authorized=AsyncMock())
    assert caught.value.business_commit_status == expected
    assert isinstance(caught.value.__cause__, IntegrityError if failure == "rejected" else DBAPIError)
    assert calls == ["create"] and not store.records
