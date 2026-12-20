"""Evaluator maps persisted audit terminal states without network or DB."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.evaluations import agent_eval
from app.services.agent_log_transaction import AgentAuditError
from app.services import evaluation_service
from app.schemas.evaluation import AgentEvaluationRunRequest
from datetime import datetime, timezone


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("agent_type,service_name", [
    ("customer_service", "CustomerServiceAgentService"),
    ("shopping_guide", "ShoppingGuideAgentService"),
    ("operation_copilot", "OperationCopilotAgentService"),
])
@pytest.mark.parametrize("terminal", ["success", "failed"])
async def test_evaluator_uses_audited_status_even_with_answer(monkeypatch, agent_type, service_name, terminal):
    task_id, tenant = uuid4(), uuid4()
    class Service:
        def __init__(self, db): pass
        async def chat(self, **kwargs):
            return {"agent_task_id": str(task_id), "answer": "answer exists", "tool_calls": []}

    lookup = AsyncMock(return_value=SimpleNamespace(status=terminal, error_message="execution failed"))
    monkeypatch.setattr(agent_eval, service_name, Service)
    monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(get_by_id=lookup))
    case = SimpleNamespace(case_no="1", input_json={"message": "hello"}, metadata_json={}, expected_output_json={}, reference_context_json={})
    response, metrics, _, error = await agent_eval.AgentEvaluator().run_case(object(), case=case, tenant_id=tenant, agent_type=agent_type)
    assert response["answer"] == "answer exists"
    assert bool(error) == (terminal == "failed")
    assert float(metrics["agent_task_success_rate"]) == (0 if terminal == "failed" else 1)
    lookup.assert_awaited_once_with(tenant_id=tenant, task_id=task_id)


@pytest.mark.anyio
@pytest.mark.parametrize("task", [None, SimpleNamespace(status="running")])
async def test_missing_terminal_audit_fails_closed(monkeypatch, task):
    class Service:
        def __init__(self, db): pass
        async def chat(self, **kwargs): return {"agent_task_id": str(uuid4()), "answer": "answer"}
    monkeypatch.setattr(agent_eval, "CustomerServiceAgentService", Service)
    monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(get_by_id=AsyncMock(return_value=task)))
    case = SimpleNamespace(case_no="1", input_json={"message": "hello"}, metadata_json={})
    with pytest.raises(AgentAuditError):
        await agent_eval.AgentEvaluator().run_case(object(), case=case, tenant_id=uuid4(), agent_type="customer_service")


@pytest.mark.anyio
@pytest.mark.parametrize("agent_type,service_name", [
    ("customer_service", "CustomerServiceAgentService"),
    ("shopping_guide", "ShoppingGuideAgentService"),
    ("operation_copilot", "OperationCopilotAgentService"),
])
@pytest.mark.parametrize("terminal", ["success", "failed"])
async def test_audited_terminal_maps_to_case(monkeypatch, agent_type, service_name, terminal):
    task_id, tenant = uuid4(), uuid4()
    class Service:
        def __init__(self, db): pass
        async def chat(self, **kwargs): return {"agent_task_id": str(task_id), "answer": "answer", "tool_calls": []}
    class CaseSession:
        def __init__(self): self.info, self.pending = {}, None
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def commit(self): pass
        async def refresh(self, item): pass
        async def rollback(self): pass
    async def persist(db, **fields):
        return SimpleNamespace(id=uuid4(), created_at=datetime.now(timezone.utc), **fields)
    monkeypatch.setattr(agent_eval, service_name, Service)
    monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(get_by_id=AsyncMock(return_value=SimpleNamespace(status=terminal, error_message="execution failed"))))
    monkeypatch.setattr(evaluation_service, "AsyncSessionLocal", CaseSession)
    svc = evaluation_service.EvaluationService()
    case = SimpleNamespace(id=uuid4(), case_no="1", case_type="agent", input_json={"message": "hello"}, metadata_json={}, expected_output_json={}, reference_context_json={})
    svc._load_cases = AsyncMock(return_value=[case])
    svc.repository.create_result = AsyncMock(side_effect=persist)
    result = await svc._run_agent_unversioned_compat(SimpleNamespace(info={}), payload=AgentEvaluationRunRequest(tenant_id=tenant, agent_type=agent_type))
    assert result.results[0].status == terminal
    assert bool(result.results[0].error_message) == (terminal == "failed")
    assert float(result.results[0].agent_task_success_rate) == (0 if terminal == "failed" else 1)


@pytest.mark.anyio
async def test_operation_sql_denial_sets_failure_and_terminal_audit(monkeypatch):
    from app.agents.operation_copilot import nodes
    from app.tools.bi_tools import BITools
    from app.tools.evaluation_policy import evaluation_active, evaluation_tools
    monkeypatch.setattr(nodes, "_log_step", AsyncMock())
    monkeypatch.setattr(nodes, "_log_tool_call", AsyncMock())
    task = SimpleNamespace(id=uuid4())
    audit = SimpleNamespace(mark_failed=AsyncMock(), mark_success=AsyncMock())
    token = evaluation_active.set(True)
    try:
        state = {"tenant_id": uuid4(), "message": "report", "agent_task_id": task.id,
                 "sql": "select x", "sql_guard": {"passed": True},
                 "runtime": {"bi_tools": evaluation_tools(BITools(db=object())), "agent_task_service": audit, "agent_task": task}}
        await nodes.execute_sql_node(state)
        await nodes.finalize_task_node(state)
    finally:
        evaluation_active.reset(token)
    assert state["error_code"] == "EVALUATION_TOOL_FORBIDDEN"
    audit.mark_failed.assert_awaited_once()
    audit.mark_success.assert_not_awaited()


@pytest.mark.anyio
async def test_operation_report_exception_sets_failure(monkeypatch):
    from app.agents.operation_copilot import nodes
    monkeypatch.setattr(nodes, "_log_step", AsyncMock())
    prompts = SimpleNamespace(render_prompt=AsyncMock(side_effect=ValueError("failed")))
    state = {"tenant_id": uuid4(), "message": "report", "intent": "operation_report",
             "query_result": {"rows": [{"value": 1}]}, "metrics": [],
             "runtime": {"prompt_service": prompts, "model_gateway": object(), "db": object()}}
    await nodes.generate_answer_node(state)
    assert state["error_code"] == "OPERATION_REPORT_GENERATION_FAILED"


@pytest.mark.anyio
@pytest.mark.parametrize("terminal,expected,success", [
    ("success", {"intent": "order"}, True),
    ("success", {"intent": "product"}, False),
    ("success", {"expected_tools": ["missing"]}, False),
    ("success", {"forbidden_tools": ["read"]}, False),
    ("handoff", {"handoff_required": True}, True),
    ("handoff", {"handoff_required": False}, False),
    ("handoff", {}, False),
])
async def test_task_terminal_does_not_override_case_expectations(monkeypatch, terminal, expected, success):
    class Service:
        def __init__(self, db): pass
        async def chat(self, **kwargs):
            return {"agent_task_id": str(uuid4()), "answer": "answer", "intent": "order", "handoff_required": terminal == "handoff", "tool_calls": [{"tool_name": "read", "success": True}]}
    monkeypatch.setattr(agent_eval, "CustomerServiceAgentService", Service)
    monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(get_by_id=AsyncMock(return_value=SimpleNamespace(status=terminal))))
    case = SimpleNamespace(case_no="1", input_json={"message": "hi"}, metadata_json={}, expected_output_json=expected, reference_context_json={})
    _, values, _, error = await agent_eval.AgentEvaluator().run_case(object(), case=case, tenant_id=uuid4(), agent_type="customer_service")
    assert (error is None) is success
    if not success:
        if terminal == "handoff" and not expected:
            assert values["agent_task_success_rate"] is None and values["score"] is None
        else:
            assert float(values["agent_task_success_rate"]) < 1
