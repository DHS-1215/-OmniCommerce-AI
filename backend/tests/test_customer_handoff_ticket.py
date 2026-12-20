"""Exercise the Agent ticket creation path with in-memory persistence."""
import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.agents.customer_service import nodes
from app.core.idempotency_runtime import _ROOT_KEY
from app.core.resource_authorization import AuthorizationContext, _CONTEXT
from app.services import idempotent_customer_creation
from app.services.ticket_service import CustomerServiceTicketService
from app.tools import ticket_tools
from test_idempotency_transaction_service import Session, Store


@pytest.mark.parametrize(("message", "category"), [
    ("请帮我转人工客服", "other"),
    ("我要投诉", "complaint"),
])
def test_handoff_category_reaches_ticket_repository(monkeypatch, message, category):
    tenant = uuid4()
    caller = SimpleNamespace(info={
        _CONTEXT: AuthorizationContext(uuid4(), tenant, "operator"),
        _ROOT_KEY: "handoff-regression",
    })
    store = Store()
    writes = []

    class Db(Session):
        def __init__(self):
            super().__init__(store)
            self.info = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def create(db, *, ticket):
        writes.append(ticket)
        ticket.id = uuid4()
        ticket.created_at = ticket.updated_at = datetime.now(UTC)
        return ticket

    service = CustomerServiceTicketService()
    monkeypatch.setattr(service.ticket_repository, "create", create)
    monkeypatch.setattr(ticket_tools, "AsyncSessionLocal", Db)
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))
    steps = SimpleNamespace(create_step=AsyncMock(return_value=SimpleNamespace(id=uuid4())),
                            mark_success=AsyncMock(), mark_failed=AsyncMock())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: steps)
    logs = SimpleNamespace(session_factory=None, create_tool_call_log=AsyncMock())

    state = asyncio.run(nodes.handoff_tool_node(
        {"tenant_id": tenant, "agent_task_id": uuid4(), "message": message},
        ticket_tools=ticket_tools.TicketTools(caller, service),
        step_log_service=steps,
        tool_call_log_service=logs,
    ))

    assert state.get("error_code") is None, state.get("error_message")
    assert state["handoff_required"] and state["metadata"]["handoff_ticket_created"]
    assert state["tool_results"][0]["business_commit_status"] == "COMMITTED"
    assert len(writes) == 1
    assert writes[0].category == category
    assert writes[0].metadata_json["handoff_reason"] == state["handoff_reason"]
