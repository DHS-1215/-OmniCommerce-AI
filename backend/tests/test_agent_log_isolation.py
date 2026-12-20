import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.agents.customer_service.nodes import call_tool_with_log
from app.agents.step_audit import audit_node
from app.agents.shopping_guide.nodes import _log_tool_call as shopping_diagnostic
from app.agents.shopping_guide.nodes import _log_step as shopping_step
from app.agents.operation_copilot.nodes import _log_tool_call as operation_diagnostic
from app.agents.operation_copilot.nodes import _log_step as operation_step
from app.db.session import AsyncSessionLocal
from app.services.agent_log_transaction import AgentAuditError, AgentLogSessionFactory
from app.services.agent_step_log_service import AgentStepLogService
from app.services.agent_task_service import AgentTaskService
from app.services.tool_call_log_service import ToolCallLogService
from app.tools.base import ToolResult


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_agent_graphs_compile_with_audit_wrappers():
    from app.agents.shopping_guide.workflow import build_shopping_guide_workflow
    from app.agents.operation_copilot.workflow import build_operation_copilot_workflow
    assert build_shopping_guide_workflow() is not None
    assert build_operation_copilot_workflow() is not None


class Store:
    def __init__(self):
        self.rows = {}
        self.sessions = []
        self.fail = False

    def factory(self):
        session = Session(self)
        self.sessions.append(session)
        return session


class Session:
    def __init__(self, store):
        self.store, self.pending = store, []
        self.closed = False
        self.rollbacks = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    def add(self, item):
        self.pending.append(item)

    async def get(self, model, identifier):
        item = self.store.rows.get((model, identifier))
        item = copy.deepcopy(item) if item else None
        if item:
            self.pending.append(item)
        return item

    async def flush(self):
        for item in self.pending:
            if item.id is None:
                item.id = uuid4()

    async def refresh(self, item):
        pass

    async def commit(self):
        if self.store.fail:
            raise RuntimeError("audit commit failed")
        for item in self.pending:
            self.store.rows[(type(item), item.id)] = copy.deepcopy(item)
        self.pending.clear()

    async def rollback(self):
        self.rollbacks += 1
        self.pending.clear()


@pytest.mark.anyio
@pytest.mark.parametrize("audit_fails", [False, True])
async def test_denied_tool_is_audited_without_execution(audit_fails):
    from app.models.agent import ToolCallLog
    from app.tools.evaluation_policy import evaluation_active
    store = Store()
    store.fail = audit_fails
    operation = AsyncMock()
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4()}
    token = evaluation_active.set(True)
    try:
        if audit_fails:
            with pytest.raises(AgentAuditError):
                await call_tool_with_log(state, tool_call_log_service=ToolCallLogService(session_factory=store.factory), tool_name="create_customer_service_ticket", tool_type="ticket", tool_input={}, tool_func=operation)
        else:
            result = await call_tool_with_log(state, tool_call_log_service=ToolCallLogService(session_factory=store.factory), tool_name="create_customer_service_ticket", tool_type="ticket", tool_input={}, tool_func=operation)
            assert result.error_code == "EVALUATION_TOOL_FORBIDDEN"
            assert state["tool_results"][0]["error_code"] == result.error_code
            log = next(value for (model, _), value in store.rows.items() if model is ToolCallLog)
            assert log.status == "failed" and "EVALUATION_TOOL_FORBIDDEN" in log.output_summary
    finally:
        evaluation_active.reset(token)
    operation.assert_not_awaited()


@pytest.mark.anyio
async def test_agent_logs_commit_independently_and_close():
    store = Store()
    business = Session(store)
    from app.models.agent import AgentTask
    unrelated = AgentTask(id=uuid4(), tenant_id=uuid4(), agent_type="business", status="running")
    business.add(unrelated)
    tenant = uuid4()
    task_service = AgentTaskService(session_factory=store.factory)
    step_service = AgentStepLogService(session_factory=store.factory)
    tool_service = ToolCallLogService(session_factory=store.factory)
    task = await task_service.create_task(tenant_id=tenant, agent_type="customer_service",
                                          session_id="s", input_summary="test")
    step = await step_service.create_step(tenant_id=tenant, agent_task_id=task.id,
                                          step_name="tool", step_order=1, status="running")
    log = await tool_service.create_tool_call_log(tenant_id=tenant, agent_task_id=task.id,
                                                  agent_step_log_id=step.id, tool_name="read", tool_type="business")
    await step_service.mark_success(step=step, output_summary="done")
    await task_service.mark_success(task=task, output_summary="done")
    assert (type(unrelated), unrelated.id) not in store.rows
    assert business.pending == [unrelated] and business.rollbacks == 0 and not business.closed
    assert store.rows[(type(task), task.id)].status == "success"
    assert store.rows[(type(step), step.id)].status == "success"
    assert store.rows[(type(log), log.id)].tool_name == "read"
    assert all(s.closed and s is not business for s in store.sessions)
    from app.db.session import AuditSessionLocal
    assert AgentLogSessionFactory is AuditSessionLocal
    assert AgentLogSessionFactory is not AsyncSessionLocal


@pytest.mark.anyio
async def test_failed_audit_rolls_back_only_audit_session(caplog):
    store = Store()
    business = Session(store)
    business.pending.append(object())
    store.fail = True
    with pytest.raises(AgentAuditError):
        await AgentTaskService(session_factory=store.factory).create_task(
            tenant_id=uuid4(), agent_type="customer_service", session_id="s", input_summary="x")
    assert len(business.pending) == 1 and business.rollbacks == 0
    assert store.sessions[0].rollbacks == 1 and store.sessions[0].closed
    assert not store.rows and "Agent audit persistence failed" in caplog.text


@pytest.mark.anyio
async def test_write_tool_blocks_when_start_audit_fails():
    store = Store()
    store.fail = True
    tool = AsyncMock()
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "request_id": "r"}
    with pytest.raises(AgentAuditError):
        await call_tool_with_log(state, tool_call_log_service=ToolCallLogService(session_factory=store.factory),
                                 tool_name="create_customer_service_ticket", tool_type="ticket",
                                 tool_input={}, tool_func=tool)
    tool.assert_not_awaited()


@pytest.mark.anyio
async def test_committed_tool_result_audit_failure_is_explicit():
    store = Store()
    async def tool():
        store.fail = True
        return ToolResult.ok(tool_name="create_customer_service_ticket", data={"id": "committed"}).model_copy(update={"business_commit_status": "COMMITTED"})
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "request_id": "r"}
    with pytest.raises(AgentAuditError) as caught:
        await call_tool_with_log(state, tool_call_log_service=ToolCallLogService(session_factory=store.factory),
                                 tool_name="create_customer_service_ticket", tool_type="ticket",
                                 tool_input={}, tool_func=tool)
    assert caught.value.data == {"tool_name": "create_customer_service_ticket", "business_result": "committed", "business_commit_status": "COMMITTED"}
    assert len(store.rows) == 1 and all(s.closed for s in store.sessions)


@pytest.mark.anyio
async def test_write_tool_start_and_result_are_linked():
    from app.models.agent import AgentStepLog, ToolCallLog
    store = Store()
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "request_id": "r"}
    async def tool():
        assert len(store.rows) == 1
        assert next(iter(store.rows.values())).status == "running"
        return ToolResult.ok(tool_name="create_aftersale_ticket", data={"id": "ok"}).model_copy(update={"business_commit_status": "COMMITTED"})
    result = await call_tool_with_log(state, tool_call_log_service=ToolCallLogService(session_factory=store.factory),
                                      tool_name="create_aftersale_ticket", tool_type="aftersale",
                                      tool_input={}, tool_func=tool)
    step = next(v for (model, _), v in store.rows.items() if model is AgentStepLog)
    log = next(v for (model, _), v in store.rows.items() if model is ToolCallLog)
    assert result.success and step.status == log.status == "success"
    assert log.agent_step_log_id == step.id


@pytest.mark.anyio
async def test_step_start_failure_blocks_node():
    store = Store()
    store.fail = True
    node = AsyncMock()
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "message": "x",
             "runtime": {"step_log_service": AgentStepLogService(session_factory=store.factory)}}
    with pytest.raises(AgentAuditError):
        await audit_node(node, "example", 1)(state)
    node.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("diagnostic", [shopping_diagnostic, operation_diagnostic])
async def test_read_tool_diagnostic_failure_is_observable_and_nonfatal(diagnostic, caplog):
    store = Store()
    store.fail = True
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(),
             "runtime": {"tool_call_log_service": ToolCallLogService(session_factory=store.factory)}}
    await diagnostic(state, tool_name="read", input_summary="x", output_summary="y",
                     status="success", latency_ms=1)
    assert state["metadata"]["tool_call_log_errors"]
    assert "Optional read tool diagnostic logging failed" in caplog.text
    assert store.sessions[0].closed and store.sessions[0].rollbacks == 1


@pytest.mark.anyio
@pytest.mark.parametrize("step_logger", [shopping_step, operation_step])
async def test_workflow_step_starts_before_node_and_reuses_record(step_logger):
    store = Store()
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "message": "x",
             "runtime": {"step_log_service": AgentStepLogService(session_factory=store.factory)}}
    async def node(current):
        assert len(store.rows) == 1
        assert next(iter(store.rows.values())).status == "running"
        await step_logger(current, step_name="example", step_order=1, input_summary="x",
                          output_summary="done", status="success", latency_ms=1)
        return current
    assert await audit_node(node, "example", 1)(state) is state
    assert len(store.rows) == 1 and next(iter(store.rows.values())).status == "success"
    assert "_active_audit_step" not in state["runtime"]


@pytest.mark.anyio
async def test_workflow_node_error_marks_started_step_failed():
    store = Store()
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "message": "x",
             "runtime": {"step_log_service": AgentStepLogService(session_factory=store.factory)}}
    async def node(current):
        raise ValueError("node failure")
    with pytest.raises(ValueError, match="node failure"):
        await audit_node(node, "example", 1)(state)
    assert len(store.rows) == 1 and next(iter(store.rows.values())).status == "failed"


@pytest.mark.anyio
async def test_evaluation_does_not_hide_critical_audit_failure(monkeypatch):
    from app.schemas.evaluation import AgentEvaluationRunRequest
    from app.services.evaluation_service import EvaluationService
    service = EvaluationService()
    service._load_cases = AsyncMock(return_value=[object(), object()])
    service.agent_evaluator.run_case = AsyncMock(side_effect=AgentAuditError())
    class CaseSession:
        info = {}
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
    monkeypatch.setattr("app.services.evaluation_service.AsyncSessionLocal", CaseSession)
    db = SimpleNamespace(info={}, rollback=AsyncMock(), commit=AsyncMock())
    with pytest.raises(AgentAuditError):
        await service._run_agent_unversioned_compat(db, payload=AgentEvaluationRunRequest(
            tenant_id=uuid4(), agent_type="customer_service"))
    service.agent_evaluator.run_case.assert_awaited_once()
    db.rollback.assert_not_awaited()
    db.commit.assert_not_awaited()
