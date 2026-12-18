"""Write Tool transaction and audit fault injection; no database or network."""
from contextlib import asynccontextmanager
import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.tools import ticket_tools, aftersale_tools
from app.core.idempotency_runtime import _ROOT_KEY
from app.core.resource_authorization import AuthorizationContext, _CONTEXT
from app.schemas.ticket import CustomerServiceTicketCreateRequest
from app.schemas.aftersale import AfterSaleCreateRequest
from app.services import idempotent_customer_creation
from test_idempotency_transaction_service import Session as IdempotencySession, Store


def tool_inputs():
    tenant = uuid4()
    principal = AuthorizationContext(uuid4(), tenant, "operator")
    caller = SimpleNamespace(info={_CONTEXT: principal, _ROOT_KEY: "stable-key"})
    return caller, CustomerServiceTicketCreateRequest(tenant_id=tenant, category="other", title="test"), AfterSaleCreateRequest(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="r")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
@pytest.mark.parametrize("fault,expected", [
    ("factory", "UNKNOWN"), ("begin", "UNKNOWN"),
    ("write", "NOT_COMMITTED"), ("flush", "NOT_COMMITTED"),
    ("rejected", "NOT_COMMITTED"), ("commit", "UNKNOWN"),
    ("close", "COMMITTED"), ("convert", "COMMITTED"), ("none", "COMMITTED"),
])
async def test_write_outcome(monkeypatch, kind, fault, expected, caplog):
    module = ticket_tools if kind == "ticket" else aftersale_tools
    operations = []
    persisted = []
    store = Store()
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))
    caller, ticket_payload, aftersale_payload = tool_inputs()

    class Session(IdempotencySession):
        def __init__(self):
            super().__init__(store)
            self.info = {}
        async def __aenter__(self):
            operations.append("open")
            return self
        async def __aexit__(self, *args):
            operations.append("close")
            if fault == "close": raise OSError("close")
        async def flush(self):
            operations.append("flush")
            if fault == "flush": raise ValueError("flush")
        @asynccontextmanager
        async def begin(self):
            operations.append("begin")
            if fault == "begin": raise ValueError("begin")
            try:
                async with super().begin():
                    yield
                    operations.append("commit")
                    if fault == "rejected":
                        raise IntegrityError("commit", {}, SimpleNamespace(sqlstate="23505"))
                    if fault == "commit": raise ConnectionError("unknown commit")
            except BaseException:
                operations.append("rollback")
                raise
            persisted.append("row")

    def factory():
        if fault == "factory": raise ValueError("factory")
        return Session()

    async def write(session, *, request):
        operations.append("write")
        if fault == "write": raise ValueError(fault)
        return SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"id": "row"})

    monkeypatch.setattr(module, "AsyncSessionLocal", factory)
    if fault == "convert":
        def fail_convert(value): raise ValueError("convert")
        monkeypatch.setattr(module, "to_plain_data", fail_convert)
    service = SimpleNamespace(create_ticket=write, create_after_sale_ticket=write)
    tool = (module.TicketTools if kind == "ticket" else module.AftersaleTools)(caller, service)
    result = await (tool.create_customer_service_ticket(payload=ticket_payload) if kind == "ticket"
                    else tool.create_aftersale_ticket(payload=aftersale_payload))
    assert result.business_commit_status == expected
    assert result.success == (fault == "none")
    assert bool(persisted) == (expected == "COMMITTED")
    assert operations.count("write") <= 1
    if fault != "none":
        assert any(record.exc_info for record in caplog.records)
    if fault in {"write", "flush"}: assert "rollback" in operations
    if fault == "flush": assert operations.count("flush") == 1
    if fault != "factory": assert "close" in operations


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
@pytest.mark.parametrize("server_committed", [False, True])
async def test_disconnect_has_unknown_outcome_for_both_server_results(monkeypatch, kind, server_committed):
    module = ticket_tools if kind == "ticket" else aftersale_tools
    database, calls = [], []
    store = Store(); caller, ticket_payload, aftersale_payload = tool_inputs()
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))

    class Session(IdempotencySession):
        def __init__(self): super().__init__(store); self.info = {}
        async def __aenter__(self): return self
        async def __aexit__(self, *args): calls.append("close")
        @asynccontextmanager
        async def begin(self):
            async with super().begin():
                yield
                calls.append("commit")
                if server_committed: database.append("row")
                raise ConnectionError("same client-side disconnect")

    async def write(session, *, request):
        calls.append("write")
        return SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"id": "row"})

    monkeypatch.setattr(module, "AsyncSessionLocal", Session)
    service = SimpleNamespace(create_ticket=write, create_after_sale_ticket=write)
    tool = (module.TicketTools if kind == "ticket" else module.AftersaleTools)(caller, service)
    result = await (tool.create_customer_service_ticket(payload=ticket_payload) if kind == "ticket" else tool.create_aftersale_ticket(payload=aftersale_payload))
    assert result.business_commit_status == "UNKNOWN" and not result.success
    assert bool(database) is server_committed
    assert calls == ["write", "commit", "close"]


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
@pytest.mark.parametrize("phase,expected", [("write", "NOT_COMMITTED"), ("commit", "UNKNOWN"), ("close", "COMMITTED")])
async def test_actual_task_cancel_at_transaction_boundary(monkeypatch, kind, phase, expected):
    module = ticket_tools if kind == "ticket" else aftersale_tools
    waiting = asyncio.Event()
    calls, database = [], []
    store = Store(); caller, ticket_payload, aftersale_payload = tool_inputs()
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))

    async def pause(name):
        if phase == name:
            waiting.set()
            await asyncio.Event().wait()

    class Session(IdempotencySession):
        def __init__(self): super().__init__(store); self.info = {}
        async def __aenter__(self): return self
        async def __aexit__(self, *args):
            calls.append("close")
            await pause("close")
        @asynccontextmanager
        async def begin(self):
            try:
                async with super().begin():
                    yield
                    calls.append("commit")
                    await pause("commit")
            except BaseException:
                calls.append("rollback")
                raise
            database.append("row")

    async def write(session, *, request):
        calls.append("write")
        await pause("write")
        return SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"id": "row"})

    monkeypatch.setattr(module, "AsyncSessionLocal", Session)
    service = SimpleNamespace(create_ticket=write, create_after_sale_ticket=write)
    tool = (module.TicketTools if kind == "ticket" else module.AftersaleTools)(caller, service)
    task = asyncio.create_task(tool.create_customer_service_ticket(payload=ticket_payload) if kind == "ticket" else tool.create_aftersale_ticket(payload=aftersale_payload))
    await asyncio.wait_for(waiting.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError) as caught: await task
    assert caught.value.business_commit_status == expected
    assert calls.count("write") == 1 and calls.count("close") == 1
    assert bool(database) == (phase == "close")
    if phase == "write": assert "rollback" in calls


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
async def test_cancel_during_commit_survives_close_error(monkeypatch, kind, caplog):
    module = ticket_tools if kind == "ticket" else aftersale_tools
    waiting = asyncio.Event()
    calls = []
    store = Store(); caller, ticket_payload, aftersale_payload = tool_inputs()
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))
    class Session(IdempotencySession):
        def __init__(self): super().__init__(store); self.info = {}
        async def __aenter__(self): return self
        async def __aexit__(self, *args):
            calls.append("close")
            raise OSError("close failure")
        @asynccontextmanager
        async def begin(self):
            async with super().begin():
                yield
                waiting.set()
                await asyncio.Event().wait()
    async def write(session, *, request):
        calls.append("write")
        return SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"id": "row"})
    monkeypatch.setattr(module, "AsyncSessionLocal", Session)
    service = SimpleNamespace(create_ticket=write, create_after_sale_ticket=write)
    tool = (module.TicketTools if kind == "ticket" else module.AftersaleTools)(caller, service)
    task = asyncio.create_task(tool.create_customer_service_ticket(payload=ticket_payload) if kind == "ticket" else tool.create_aftersale_ticket(payload=aftersale_payload))
    await asyncio.wait_for(waiting.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError) as caught: await task
    assert caught.value.business_commit_status == "UNKNOWN"
    assert isinstance(caught.value.__cause__, OSError)
    assert calls == ["write", "close"]
    assert any(record.exc_info for record in caplog.records)


@pytest.mark.anyio
async def test_unknown_prevents_later_write_and_response_contains_status(monkeypatch):
    from app.agents.customer_service import nodes
    from app.agents.customer_service.workflow import route_after_validate
    from app.agents.customer_service.service import CustomerServiceAgentService
    from app.schemas.agent import CustomerServiceChatRequest
    from app.tools.base import ToolResult

    step = SimpleNamespace(id=uuid4())
    audit = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_failed=AsyncMock(), mark_success=AsyncMock())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: audit)
    logs = SimpleNamespace(session_factory=object(), create_tool_call_log=AsyncMock())
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "tool_results": [], "handoff_required": True}
    unknown = ToolResult.fail("create_aftersale_ticket", "ERROR", "unknown")
    unknown.business_commit_status = "UNKNOWN"
    first, second = AsyncMock(return_value=unknown), AsyncMock()
    await nodes.call_tool_with_log(state, tool_call_log_service=logs, tool_name="create_aftersale_ticket", tool_type="aftersale", tool_input={}, tool_func=first)
    blocked = await nodes.call_tool_with_log(state, tool_call_log_service=logs, tool_name="create_customer_service_ticket", tool_type="ticket", tool_input={}, tool_func=second)
    assert blocked.business_commit_status == "NOT_COMMITTED"
    first.assert_awaited_once()
    second.assert_not_awaited()
    assert route_after_validate(state) == "generate_answer"
    response = CustomerServiceAgentService._build_response(None, request=CustomerServiceChatRequest(tenant_id=state["tenant_id"], session_id="s", message="m"), state=state)
    assert response.tool_calls[0].business_commit_status == "UNKNOWN"


@pytest.mark.anyio
@pytest.mark.parametrize("status", ["COMMITTED", "UNKNOWN", "NOT_COMMITTED"])
async def test_failed_audit_retains_write_outcome(monkeypatch, status):
    from app.agents.customer_service import nodes
    from app.services.agent_log_transaction import AgentAuditError
    from app.tools.base import ToolResult

    step = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: SimpleNamespace(create_step=AsyncMock(return_value=step)))
    logs = SimpleNamespace(session_factory=object(), create_tool_call_log=AsyncMock(side_effect=AgentAuditError("audit")))
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4()}
    result = ToolResult.fail("create_customer_service_ticket", "ERROR", "write")
    result.business_commit_status = status
    write = AsyncMock(return_value=result)
    with pytest.raises(AgentAuditError) as error:
        await nodes.call_tool_with_log(state, tool_call_log_service=logs, tool_name="create_customer_service_ticket", tool_type="ticket", tool_input={}, tool_func=write)
    assert error.value.data["business_commit_status"] == status
    assert isinstance(error.value.__cause__, AgentAuditError)
    write.assert_awaited_once()


@pytest.mark.anyio
async def test_partial_success_includes_committed_failure_and_unknown():
    from app.agents.customer_service.nodes import finalize_task_node
    service = SimpleNamespace(get_by_id=AsyncMock(return_value=object()), mark_failed=AsyncMock(),
                              mark_success=AsyncMock(), mark_handoff_required=AsyncMock())
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "metadata": {}, "tool_results": [
        {"tool_name": "A", "success": False, "business_commit_status": "COMMITTED"},
        {"tool_name": "B", "success": False, "business_commit_status": "UNKNOWN"},
    ]}
    result = await finalize_task_node(state, agent_task_service=service)
    assert result["metadata"]["committed_tools"] == ["A"]
    assert result["metadata"]["failed_tools"] == ["A", "B"]
    service.mark_failed.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("second_fault", ["write", "unknown", "close", "convert", "audit", "audit_unknown"])
async def test_real_tools_through_agent_coordinator(monkeypatch, second_fault):
    from app.agents.customer_service import nodes
    from app.services.agent_log_transaction import AgentAuditError

    committed, attempts, closed = [], [], []
    store = Store(); caller, ticket_payload, aftersale_payload = tool_inputs()
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))
    class Session(IdempotencySession):
        def __init__(self): super().__init__(store); self.info = {}; self.kind = None
        async def __aenter__(self): return self
        async def __aexit__(self, *args):
            closed.append(self.kind)
            if self.kind == "aftersale" and second_fault == "close": raise OSError("close failed")
        @asynccontextmanager
        async def begin(self):
            try:
                async with super().begin():
                    yield
                    if self.kind == "aftersale" and second_fault in {"unknown", "audit_unknown"}: raise ConnectionError("commit unknown")
            except BaseException:
                attempts.append(f"rollback:{self.kind}")
                raise
            committed.append(self.kind)

    async def ticket_write(session, *, request):
        session.kind = "ticket"; attempts.append("ticket")
        return SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"id": "ticket"})
    async def aftersale_write(session, *, request):
        session.kind = "aftersale"; attempts.append("aftersale")
        if second_fault == "write": raise ValueError("write")
        return SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"id": "aftersale"})

    monkeypatch.setattr(ticket_tools, "AsyncSessionLocal", Session)
    monkeypatch.setattr(aftersale_tools, "AsyncSessionLocal", Session)
    if second_fault == "convert":
        def fail_convert(value): raise ValueError("conversion failed")
        monkeypatch.setattr(aftersale_tools, "to_plain_data", fail_convert)
    ticket = ticket_tools.TicketTools(caller, SimpleNamespace(create_ticket=ticket_write))
    aftersale = aftersale_tools.AftersaleTools(caller, SimpleNamespace(create_after_sale_ticket=aftersale_write))
    step = SimpleNamespace(id=uuid4())
    audit = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_success=AsyncMock(), mark_failed=AsyncMock())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: audit)
    logs = SimpleNamespace(session_factory=object(), create_tool_call_log=AsyncMock())
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "tool_results": [], "metadata": {}}

    async def call(name, func):
        return await nodes.call_tool_with_log(state, tool_call_log_service=logs, tool_name=name, tool_type="test", tool_input={}, tool_func=func)

    first = await call("create_customer_service_ticket", lambda: ticket.create_customer_service_ticket(payload=ticket_payload))
    assert first.business_commit_status == "COMMITTED" and first.success
    if second_fault in {"audit", "audit_unknown"}:
        logs.create_tool_call_log.side_effect = AgentAuditError("audit failed")
        with pytest.raises(AgentAuditError) as caught:
            await call("create_aftersale_ticket", lambda: aftersale.create_aftersale_ticket(payload=aftersale_payload))
        assert caught.value.data["business_commit_status"] == ("UNKNOWN" if second_fault == "audit_unknown" else "COMMITTED")
        assert isinstance(caught.value.__cause__, AgentAuditError)
    else:
        second = await call("create_aftersale_ticket", lambda: aftersale.create_aftersale_ticket(payload=aftersale_payload))
        assert second.business_commit_status == {"write": "NOT_COMMITTED", "unknown": "UNKNOWN", "close": "COMMITTED", "convert": "COMMITTED"}[second_fault]
        assert not second.success
        terminal = SimpleNamespace(get_by_id=AsyncMock(return_value=object()), mark_failed=AsyncMock(), mark_success=AsyncMock(), mark_handoff_required=AsyncMock())
        await nodes.finalize_task_node(state, agent_task_service=terminal)
        assert "create_customer_service_ticket" in state["metadata"]["committed_tools"]
        if second_fault in {"close", "convert"}: assert "create_aftersale_ticket" in state["metadata"]["committed_tools"]
        if second_fault == "unknown":
            later = AsyncMock()
            blocked = await call("create_customer_service_ticket", later)
            assert blocked.error_code == "WRITE_BLOCKED_UNKNOWN_COMMIT"
            later.assert_not_awaited()
    assert attempts.count("ticket") == attempts.count("aftersale") == 1
    assert committed == (["ticket", "aftersale"] if second_fault in {"close", "convert", "audit"} else ["ticket"])
    assert closed == ["ticket", "aftersale"]


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
async def test_real_tool_commits_before_audit_fails(monkeypatch, kind):
    from app.agents.customer_service import nodes
    from app.services.agent_log_transaction import AgentAuditError
    module = ticket_tools if kind == "ticket" else aftersale_tools
    name = "create_customer_service_ticket" if kind == "ticket" else "create_aftersale_ticket"
    effects, calls = [], []
    store = Store(); caller, ticket_payload, aftersale_payload = tool_inputs()
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))
    class Session(IdempotencySession):
        def __init__(self): super().__init__(store); self.info = {}
        async def __aenter__(self): return self
        async def __aexit__(self, *args): calls.append("close")
        @asynccontextmanager
        async def begin(self):
            async with super().begin():
                yield
            effects.append("committed")
    async def write(session, *, request):
        calls.append("write")
        return SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"id": "row"})
    monkeypatch.setattr(module, "AsyncSessionLocal", Session)
    service = SimpleNamespace(create_ticket=write, create_after_sale_ticket=write)
    tool = (module.TicketTools if kind == "ticket" else module.AftersaleTools)(caller, service)
    execute = (lambda: tool.create_customer_service_ticket(payload=ticket_payload)) if kind == "ticket" else (lambda: tool.create_aftersale_ticket(payload=aftersale_payload))
    step = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: SimpleNamespace(create_step=AsyncMock(return_value=step)))
    logs = SimpleNamespace(session_factory=object(), create_tool_call_log=AsyncMock(side_effect=AgentAuditError("audit")))
    with pytest.raises(AgentAuditError) as caught:
        await nodes.call_tool_with_log({"tenant_id": uuid4(), "agent_task_id": uuid4()}, tool_call_log_service=logs, tool_name=name, tool_type=kind, tool_input={}, tool_func=execute)
    assert caught.value.data["business_commit_status"] == "COMMITTED"
    assert effects == ["committed"] and calls == ["write", "close"]
