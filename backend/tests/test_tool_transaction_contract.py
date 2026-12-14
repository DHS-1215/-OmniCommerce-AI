"""Transaction-boundary tests using substitutes; no database connection."""
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.tools import ticket_tools
from app.tools.evaluation_policy import evaluation_active, evaluation_scope, evaluation_tools, tool_allowed


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Session:
    def __init__(self):
        self.info = {}
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    @asynccontextmanager
    async def begin(self):
        try:
            yield
        except BaseException:
            self.rollbacks += 1
            raise
        else:
            self.commits += 1


@pytest.mark.anyio
@pytest.mark.parametrize("fail", [False, True])
async def test_ticket_tool_owns_transaction_and_preserves_context(monkeypatch, fail):
    session = Session()
    monkeypatch.setattr(ticket_tools, "AsyncSessionLocal", lambda: session)
    business = SimpleNamespace(info={"principal": "trusted"})
    service = SimpleNamespace(create_ticket=AsyncMock())
    if fail:
        service.create_ticket.side_effect = ValueError("failure")
    else:
        service.create_ticket.return_value = {"ticket_no": "T1"}
    result = await ticket_tools.TicketTools(business, service).create_customer_service_ticket(payload=object())
    assert result.success is not fail
    assert session.commits == (0 if fail else 1)
    assert session.rollbacks == (1 if fail else 0)
    assert session.closed and session.info == business.info
    assert service.create_ticket.await_args.args[0] is session


@pytest.mark.anyio
async def test_evaluation_scope_rejects_write_and_unknown_and_resets():
    @evaluation_scope
    async def execute():
        assert tool_allowed("get_order_detail")
        assert not tool_allowed("unknown")
        assert not tool_allowed("create_customer_service_ticket")
        raise ValueError("end")

    with pytest.raises(ValueError):
        await execute()
    assert not evaluation_active.get()


@pytest.mark.anyio
async def test_write_tool_evaluation_rejected_before_session_or_service(monkeypatch):
    monkeypatch.setattr(ticket_tools, "AsyncSessionLocal", lambda: pytest.fail("session created"))
    service = SimpleNamespace(create_ticket=AsyncMock())
    tool = ticket_tools.TicketTools(SimpleNamespace(info={}), service)
    token = evaluation_active.set(True)
    try:
        result = await tool.create_customer_service_ticket(payload=object())
    finally:
        evaluation_active.reset(token)
    assert not result.success and result.error_code == "EVALUATION_TOOL_FORBIDDEN"
    service.create_ticket.assert_not_awaited()


@pytest.mark.anyio
async def test_evaluation_unknown_tool_method_is_denied():
    class NewTool:
        async def write(self):
            pytest.fail("unknown tool was executed")

    token = evaluation_active.set(True)
    try:
        result = await evaluation_tools(NewTool()).write()
    finally:
        evaluation_active.reset(token)
    assert not result.success and result.error_code == "EVALUATION_TOOL_FORBIDDEN"


@pytest.mark.anyio
async def test_terminal_audit_reports_committed_tool_and_later_failure():
    from app.agents.customer_service.nodes import finalize_task_node

    task = object()
    service = SimpleNamespace(get_by_id=AsyncMock(return_value=task),
                              mark_failed=AsyncMock(), mark_success=AsyncMock(),
                              mark_handoff_required=AsyncMock())
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "metadata": {},
             "tool_results": [{"tool_name": "A", "success": True, "business_result": "committed"},
                              {"tool_name": "B", "success": False}]}
    result = await finalize_task_node(state, agent_task_service=service)
    assert result["metadata"]["committed_tools"] == ["A"]
    assert result["metadata"]["failed_tools"] == ["B"]
    assert result["error_code"] == "AGENT_PARTIAL_SUCCESS"
    service.mark_failed.assert_awaited_once()
    service.mark_success.assert_not_awaited()
