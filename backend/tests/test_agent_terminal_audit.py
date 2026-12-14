from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.agents.customer_service import nodes as customer
from app.agents.shopping_guide import nodes as shopping
from app.agents.operation_copilot import nodes as operation
from app.services.agent_log_transaction import AgentAuditError


@pytest.fixture
def anyio_backend():
    return "asyncio"


def service(task):
    return SimpleNamespace(get_by_id=AsyncMock(return_value=task),
                           mark_success=AsyncMock(), mark_failed=AsyncMock(),
                           mark_handoff_required=AsyncMock())


def state(task, log_service):
    return {"tenant_id": uuid4(), "agent_task_id": task.id if task else None,
            "runtime": {"agent_task_service": log_service}, "message": "hello",
            "answer": "done", "intent": "test"}


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer", "shopping", "operation"])
async def test_missing_task_id_fails_closed(kind):
    svc = service(None)
    current = state(None, svc)
    with pytest.raises(AgentAuditError) as caught:
        if kind == "customer":
            await customer.finalize_task_node(current, agent_task_service=svc)
        else:
            await (shopping if kind == "shopping" else operation).finalize_task_node(current)
    assert caught.value.code == "AGENT_AUDIT_PERSISTENCE_FAILED"
    svc.mark_success.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer", "shopping", "operation"])
async def test_missing_task_record_fails_closed(kind):
    task = SimpleNamespace(id=uuid4())
    svc = service(None)
    current = state(task, svc)
    if kind != "customer":
        current["runtime"]["agent_task"] = None
    with pytest.raises(AgentAuditError):
        if kind == "customer":
            await customer.finalize_task_node(current, agent_task_service=svc)
        else:
            await (shopping if kind == "shopping" else operation).finalize_task_node(current)
    svc.mark_success.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer", "shopping", "operation"])
@pytest.mark.parametrize("failure", [False, True])
async def test_terminal_success_and_commit_failure(kind, failure):
    task = SimpleNamespace(id=uuid4())
    original = RuntimeError("terminal commit failed")
    audit_error = AgentAuditError()
    audit_error.__cause__ = original
    svc = service(task)
    if failure:
        svc.mark_success.side_effect = audit_error
    current = state(task, svc)
    current["runtime"]["agent_task"] = task
    async def run():
        if kind == "customer":
            return await customer.finalize_task_node(current, agent_task_service=svc)
        return await (shopping if kind == "shopping" else operation).finalize_task_node(current)
    if failure:
        with pytest.raises(AgentAuditError) as caught:
            await run()
        assert caught.value is audit_error and caught.value.__cause__ is original
    else:
        assert await run() is current
    svc.mark_success.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer", "shopping", "operation"])
async def test_real_service_terminal_commit_failure_rolls_back_log_only(kind):
    from app.services.agent_task_service import AgentTaskService
    tenant = uuid4()
    task = SimpleNamespace(id=uuid4(), tenant_id=tenant, status="running")
    created = []
    class LogSession:
        def __init__(self):
            self.rollback = AsyncMock()
            self.flush = AsyncMock()
            self.commit = AsyncMock(side_effect=RuntimeError("terminal commit failed")
                                    if kind != "customer" or created else None)
            self.closed = False
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            self.closed = True
        async def get(self, model, identifier):
            return task
    def factory():
        result = LogSession()
        created.append(result)
        return result
    svc = AgentTaskService(session_factory=factory)
    current = state(task, svc)
    current["tenant_id"] = tenant
    current["runtime"]["agent_task"] = task
    with pytest.raises(AgentAuditError) as caught:
        if kind == "customer":
            await customer.finalize_task_node(current, agent_task_service=svc)
        else:
            await (shopping if kind == "shopping" else operation).finalize_task_node(current)
    assert isinstance(caught.value.__cause__, RuntimeError)
    created[-1].rollback.assert_awaited_once()
    assert all(item.closed for item in created)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer", "shopping", "operation"])
async def test_real_service_missing_database_task_fails(kind):
    from app.services.agent_task_service import AgentTaskService
    tenant = uuid4()
    task = SimpleNamespace(id=uuid4(), tenant_id=tenant)
    session = SimpleNamespace(get=AsyncMock(return_value=None), commit=AsyncMock(), rollback=AsyncMock())
    class Context:
        async def __aenter__(self):
            return session
        async def __aexit__(self, *args):
            pass
    svc = AgentTaskService(session_factory=Context)
    current = state(task, svc)
    current["tenant_id"] = tenant
    current["runtime"]["agent_task"] = task
    business = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    current["runtime"]["db"] = business
    with pytest.raises(AgentAuditError):
        if kind == "customer":
            await customer.finalize_task_node(current, agent_task_service=svc)
        else:
            await (shopping if kind == "shopping" else operation).finalize_task_node(current)
    business.commit.assert_not_awaited()
    business.rollback.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("module", [shopping, operation])
async def test_task_creation_without_service_fails(module):
    current = {"runtime": {}, "metadata": {}, "message": "hello"}
    with pytest.raises(AgentAuditError):
        await module.create_agent_task_node(current)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer", "shopping", "operation"])
async def test_task_creation_without_id_fails(kind):
    svc = SimpleNamespace(create_task=AsyncMock(return_value=SimpleNamespace(id=None, task_no="x")))
    current = {"tenant_id": uuid4(), "session_id": "s", "message": "hello",
               "runtime": {"agent_task_service": svc}, "metadata": {}}
    with pytest.raises(AgentAuditError):
        if kind == "customer":
            await customer.create_agent_task_node(current, agent_task_service=svc)
        else:
            await (shopping if kind == "shopping" else operation).create_agent_task_node(current)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["customer", "shopping", "operation"])
async def test_service_and_api_propagate_terminal_audit(monkeypatch, kind):
    from app.agents.customer_service import service as service_module
    from app.agents.shopping_guide import service as shopping_service
    from app.agents.operation_copilot import service as operation_service
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.main import app

    tenant = uuid4()
    actor = CurrentUser(uuid4(), uuid4(), "u", "u", tenant, "viewer")
    svc = service(None)
    async def invoke(initial):
        initial["agent_task_id"] = uuid4()
        if kind == "customer":
            return await customer.finalize_task_node(initial, agent_task_service=svc)
        return await (shopping if kind == "shopping" else operation).finalize_task_node(initial)
    target, name, path = {
        "customer": (service_module, "build_customer_service_workflow", "customer-service"),
        "shopping": (shopping_service, "build_shopping_guide_workflow", "shopping-guide"),
        "operation": (operation_service, "build_operation_copilot_workflow", "operation-copilot"),
    }[kind]
    monkeypatch.setattr(target, name, lambda **kwargs: SimpleNamespace(ainvoke=invoke))
    async def user():
        return actor
    async def session():
        yield SimpleNamespace(info={})
    app.dependency_overrides[require_current_user] = user
    app.dependency_overrides[get_db_session] = session
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(f"/api/v1/agents/{path}/chat", json={
                "tenant_id": str(tenant), "session_id": "s", "message": "hello"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["code"] == "AGENT_AUDIT_PERSISTENCE_FAILED"
