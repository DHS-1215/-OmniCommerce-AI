"""Customer Agent -> evaluator -> Case, with fake persistence, no database."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.agents.customer_service import service as agent_service
from app.agents.customer_service.nodes import call_tool_with_log
from app.models.agent import ToolCallLog
from app.schemas.evaluation import AgentEvaluationRunRequest
from app.services import evaluation_service
from app.evaluations import agent_eval
from app.services.agent_log_transaction import AgentAuditError
from app.services.tool_call_log_service import ToolCallLogService
from test_agent_log_isolation import Store


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("audit_failure", [False, True])
async def test_denial_reaches_case_and_audit_failure_stops_execution(monkeypatch, audit_failure):
    tenant = uuid4()
    case = SimpleNamespace(id=uuid4(), case_no="case", case_type="agent_customer_service",
        input_json={"message": "create a ticket"}, metadata_json={}, expected_output_json={}, reference_context_json={})
    store = Store()
    store.fail = audit_failure
    tool = AsyncMock()
    persisted = []

    class CaseSession:
        def __init__(self): self.info, self.pending = {}, None
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def commit(self): persisted.append(self.pending)
        async def refresh(self, item): pass
        async def rollback(self): self.pending = None

    def build_workflow(**dependencies):
        class Workflow:
            async def ainvoke(self, state):
                state["agent_task_id"] = uuid4()
                result = await call_tool_with_log(state, tool_call_log_service=dependencies["tool_call_log_service"],
                    tool_name="create_customer_service_ticket", tool_type="ticket", tool_input={}, tool_func=tool)
                state.update(intent="human_handoff", answer="operation denied", error_code=result.error_code)
                return state
        return Workflow()

    async def create_result(db, **fields):
        db.pending = SimpleNamespace(id=uuid4(), created_at=datetime.now(timezone.utc), **fields)
        return db.pending

    monkeypatch.setattr(agent_service, "build_customer_service_workflow", build_workflow)
    monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(get_by_id=AsyncMock(return_value=SimpleNamespace(status="failed", error_message="EVALUATION_TOOL_FORBIDDEN"))))
    monkeypatch.setattr(agent_service, "ToolCallLogService", lambda: ToolCallLogService(session_factory=store.factory))
    monkeypatch.setattr(evaluation_service, "AsyncSessionLocal", CaseSession)
    svc = evaluation_service.EvaluationService()
    svc._load_cases = AsyncMock(return_value=[case])
    svc.repository.create_result = AsyncMock(side_effect=create_result)
    payload = AgentEvaluationRunRequest(tenant_id=tenant, agent_type="customer_service")
    if audit_failure:
        with pytest.raises(AgentAuditError):
            await svc._run_agent_unversioned_compat(SimpleNamespace(info={}), payload=payload)
        assert persisted == []
    else:
        result = await svc._run_agent_unversioned_compat(SimpleNamespace(info={}), payload=payload)
        assert (result.success_count, result.failed_count) == (0, 1)
        assert persisted[0].status == "failed"
        assert "EVALUATION_TOOL_FORBIDDEN" in persisted[0].error_message
        assert "EVALUATION_TOOL_FORBIDDEN" in persisted[0].output_summary
        assert persisted[0].agent_task_success_rate == 0
        log = next(item for (model, _), item in store.rows.items() if model is ToolCallLog)
        assert log.status == "failed" and "EVALUATION_TOOL_FORBIDDEN" in log.output_summary
    tool.assert_not_awaited()
