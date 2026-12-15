import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langgraph.graph import StateGraph, END
from typing import TypedDict, Any

from app.agents.task_tracking import TrackedTaskService, invoke_workflow
from app.services.agent_log_transaction import AgentAuditError


class State(TypedDict):
    tracker: Any
    tenant: Any


@pytest.fixture
def anyio_backend(): return "asyncio"


def workflow():
    async def start(state):
        await state["tracker"].create_task(tenant_id=state["tenant"])
        return state
    async def fail(state):
        await asyncio.sleep(0)
        raise ValueError("node failure")
    graph = StateGraph(State)
    graph.add_node("start", start)
    graph.add_node("fail", fail)
    graph.set_entry_point("start")
    graph.add_edge("start", "fail")
    graph.add_edge("fail", END)
    return graph.compile()


@pytest.mark.anyio
async def test_workflow_exception_tracks_each_concurrent_task():
    recorded = []
    async def run():
        tenant, task_id = uuid4(), uuid4()
        task = SimpleNamespace(id=task_id, tenant_id=tenant, status="running")
        async def failed(**kwargs): recorded.append(kwargs["task"].id)
        service = SimpleNamespace(create_task=AsyncMock(return_value=task), get_by_id=AsyncMock(return_value=task), mark_failed=AsyncMock(side_effect=failed))
        tracker = TrackedTaskService(service)
        with pytest.raises(ValueError, match="node failure"):
            await invoke_workflow(workflow(), {"tracker": tracker, "tenant": tenant}, tracker)
        service.mark_failed.assert_awaited_once()
        return task_id
    ids = await asyncio.gather(run(), run(), run())
    assert set(ids) == set(recorded) and len(set(ids)) == 3


@pytest.mark.anyio
async def test_terminal_audit_failure_preserves_original_cause():
    task = SimpleNamespace(id=uuid4(), tenant_id=uuid4(), status="running")
    service = SimpleNamespace(create_task=AsyncMock(return_value=task), get_by_id=AsyncMock(return_value=task), mark_failed=AsyncMock(side_effect=RuntimeError("database failure")))
    tracker = TrackedTaskService(service)
    with pytest.raises(AgentAuditError) as caught:
        await invoke_workflow(workflow(), {"tracker": tracker, "tenant": task.tenant_id}, tracker)
    assert isinstance(caught.value.__cause__, ValueError)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer_service", "shopping_guide", "operation_copilot"])
async def test_agent_service_failure_uses_its_own_created_task(monkeypatch, kind):
    from app.agents.customer_service import service as customer
    from app.agents.shopping_guide import service as shopping
    from app.agents.operation_copilot import service as operation
    from app.schemas.agent import CustomerServiceChatRequest
    from app.schemas.shopping_guide import ShoppingGuideChatRequest
    from app.schemas.operation_copilot import OperationCopilotChatRequest

    tenant = uuid4()
    task = SimpleNamespace(id=uuid4(), tenant_id=tenant, status="running")
    audit = SimpleNamespace(create_task=AsyncMock(return_value=task), get_by_id=AsyncMock(return_value=task), mark_failed=AsyncMock())
    class Workflow:
        def __init__(self, tracker=None): self.tracker = tracker
        async def ainvoke(self, state):
            tracker = self.tracker or state["runtime"]["agent_task_service"]
            await tracker.create_task(tenant_id=tenant)
            raise ValueError("workflow failed")

    request_values = {"tenant_id": tenant, "session_id": "s", "message": "hi"}
    if kind == "customer_service":
        monkeypatch.setattr(customer, "AgentTaskService", lambda: audit)
        monkeypatch.setattr(customer, "build_customer_service_workflow", lambda **kw: Workflow(kw["agent_task_service"]))
        service, request = customer.CustomerServiceAgentService(object()), CustomerServiceChatRequest(**request_values)
    else:
        cls, schema = (shopping.ShoppingGuideAgentService, ShoppingGuideChatRequest) if kind == "shopping_guide" else (operation.OperationCopilotAgentService, OperationCopilotChatRequest)
        service = cls.__new__(cls)
        service.db, service.agent_task_service, service.workflow = object(), audit, Workflow()
        for name in ("recommendation_service", "recommendation_tools", "prompt_service", "model_gateway", "step_log_service", "tool_call_log_service", "metric_service", "sql_guard_service", "bi_tools"):
            setattr(service, name, object())
        request = schema(**request_values)
    with pytest.raises(ValueError, match="workflow failed"):
        await service.chat(request=request)
    audit.get_by_id.assert_awaited_once_with(tenant_id=tenant, task_id=task.id)
    audit.mark_failed.assert_awaited_once()
