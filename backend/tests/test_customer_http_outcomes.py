"""Final HTTP rendering fault injection with request-local write outcomes."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from app.agents.customer_service import service
from app.agents.customer_service.write_outcomes import record_outcome
from app.api.v1.agents import router
from app.api.v1.resource_context import bind_principal
from app.core.auth_dependencies import CurrentUser, require_current_user
from app.core.exceptions import BaseAppException, base_app_exception_handler, unhandled_exception_handler
from app.db.session import get_db_session
from app.tools.base import ToolResult


@pytest.mark.parametrize("outcomes", [
    [("create_customer_service_ticket", "COMMITTED")],
    [("create_aftersale_ticket", "COMMITTED")],
    [("create_customer_service_ticket", "UNKNOWN")],
    [("create_aftersale_ticket", "UNKNOWN")],
    [("create_customer_service_ticket", "COMMITTED"), ("create_aftersale_ticket", "UNKNOWN")],
    [("create_customer_service_ticket", "NOT_COMMITTED"), ("create_aftersale_ticket", "COMMITTED")],
    [],
])
def test_final_render_failure_returns_request_outcomes(monkeypatch, outcomes):
    calls = []
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                for name, status in outcomes:
                    calls.append(name)
                    result = ToolResult.ok(name)
                    result.business_commit_status = status
                    record_outcome(result)
                return state
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    render = JSONResponse.render
    def fail_success(self, content):
        if isinstance(content, dict) and content.get("success") is True:
            raise ValueError("private render failure")
        return render(self, content)
    monkeypatch.setattr(JSONResponse, "render", fail_success)
    tenant = uuid4()
    app = FastAPI()
    app.add_exception_handler(BaseAppException, base_app_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.include_router(router)
    app.dependency_overrides[bind_principal] = lambda: None
    app.dependency_overrides[get_db_session] = lambda: SimpleNamespace(info={})
    app.dependency_overrides[require_current_user] = lambda: CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/customer-service/chat", json={"tenant_id": str(tenant), "session_id": "s", "message": "hello"})
    body = response.json()
    assert response.status_code == 500 and body["code"] == "INTERNAL_SERVER_ERROR"
    if outcomes:
        assert [(item["tool_name"], item["business_commit_status"]) for item in body["data"]["write_tool_outcomes"]] == outcomes
    else:
        assert body["data"] is None
    assert "private render failure" not in response.text
    assert calls == [name for name, _ in outcomes]


def test_concurrent_http_requests_keep_outcomes_separate(monkeypatch):
    import asyncio
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                status = "COMMITTED" if state["session_id"] == "one" else "UNKNOWN"
                result = ToolResult.ok("create_aftersale_ticket")
                result.business_commit_status = status
                record_outcome(result)
                await asyncio.sleep(0.02)
                return state
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    render = JSONResponse.render
    def fail_success(self, content):
        if isinstance(content, dict) and content.get("success") is True: raise ValueError("render")
        return render(self, content)
    monkeypatch.setattr(JSONResponse, "render", fail_success)
    tenant = uuid4()
    app = FastAPI()
    app.add_exception_handler(BaseAppException, base_app_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.include_router(router)
    app.dependency_overrides[bind_principal] = lambda: None
    app.dependency_overrides[get_db_session] = lambda: SimpleNamespace(info={})
    app.dependency_overrides[require_current_user] = lambda: CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    with TestClient(app, raise_server_exceptions=False) as client:
        def send(name):
            return client.post("/customer-service/chat", json={"tenant_id": str(tenant), "session_id": name, "message": "hello"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            one, two = list(pool.map(send, ["one", "two"]))
    assert one.status_code == two.status_code == 500
    assert one.json()["data"]["write_tool_outcomes"][0]["business_commit_status"] == "COMMITTED"
    assert two.json()["data"]["write_tool_outcomes"][0]["business_commit_status"] == "UNKNOWN"


def test_audit_error_http_retains_status(monkeypatch):
    from app.services.agent_log_transaction import AgentAuditError
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                result = ToolResult.ok("create_aftersale_ticket")
                result.business_commit_status = "COMMITTED"
                record_outcome(result)
                raise AgentAuditError("audit failure")
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    tenant = uuid4()
    app = FastAPI()
    app.add_exception_handler(BaseAppException, base_app_exception_handler)
    app.include_router(router)
    app.dependency_overrides[bind_principal] = lambda: None
    app.dependency_overrides[get_db_session] = lambda: SimpleNamespace(info={})
    app.dependency_overrides[require_current_user] = lambda: CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/customer-service/chat", json={"tenant_id": str(tenant), "session_id": "s", "message": "hello"})
    assert response.status_code == 503
    assert response.json()["code"] == "AGENT_AUDIT_PERSISTENCE_FAILED"
    assert response.json()["data"]["write_tool_outcomes"][0]["business_commit_status"] == "COMMITTED"


@pytest.mark.parametrize("outcomes,data", [
    ([("ticket", "COMMITTED")], {"business": "kept"}),
    ([("ticket", "UNKNOWN")], None),
    ([("ticket", "COMMITTED"), ("aftersale", "UNKNOWN")], {"n": 7}),
    ([("ticket", "NOT_COMMITTED"), ("aftersale", "COMMITTED")], ["legacy"]),
    ([], {"business": "unchanged"}),
])
def test_business_error_http_keeps_data_and_outcomes(monkeypatch, outcomes, data):
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                for name, status in outcomes:
                    result = ToolResult.ok(name)
                    result.business_commit_status = status
                    record_outcome(result)
                raise BaseAppException(code="BUSINESS_TEST", message="Business failure", status_code=409, data=data) from ValueError("private cause")
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    tenant = uuid4()
    app = FastAPI()
    app.add_exception_handler(BaseAppException, base_app_exception_handler)
    app.include_router(router)
    app.dependency_overrides[bind_principal] = lambda: None
    app.dependency_overrides[get_db_session] = lambda: SimpleNamespace(info={})
    app.dependency_overrides[require_current_user] = lambda: CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/customer-service/chat", json={"tenant_id": str(tenant), "session_id": "s", "message": "hello"})
    body = response.json()
    assert response.status_code == 409 and body["code"] == "BUSINESS_TEST"
    assert "private cause" not in response.text
    if not outcomes:
        assert body["data"] == data
    else:
        assert [(x["tool_name"], x["business_commit_status"]) for x in body["data"]["write_tool_outcomes"]] == outcomes
        if isinstance(data, dict):
            for key, value in data.items(): assert body["data"][key] == value
        elif data is not None: assert body["data"]["original_data"] == data


@pytest.mark.anyio
async def test_direct_service_business_error_preserves_cause_and_resets_context(monkeypatch):
    from app.agents.customer_service.write_outcomes import write_outcomes
    from app.schemas.agent import CustomerServiceChatRequest
    original = BaseAppException(code="E", message="failure", status_code=409, data={"keep": True})
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                result = ToolResult.ok("ticket")
                result.business_commit_status = "COMMITTED"
                record_outcome(result)
                raise original from ValueError("cause")
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    with pytest.raises(BaseAppException) as caught:
        await service.CustomerServiceAgentService(SimpleNamespace(info={})).chat(request=CustomerServiceChatRequest(tenant_id=uuid4(), session_id="s", message="x"))
    assert caught.value is original and isinstance(original.__cause__, ValueError)
    assert original.data["keep"] and original.data["write_tool_outcomes"][0]["business_commit_status"] == "COMMITTED"
    assert write_outcomes.get() is None


def test_concurrent_business_errors_keep_request_state_isolated(monkeypatch):
    import asyncio
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                result = ToolResult.ok("ticket")
                result.business_commit_status = "COMMITTED" if state["session_id"] == "one" else "UNKNOWN"
                record_outcome(result)
                await asyncio.sleep(0.02)
                raise BaseAppException(code="E", status_code=409)
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    tenant = uuid4()
    app = FastAPI()
    app.add_exception_handler(BaseAppException, base_app_exception_handler)
    app.include_router(router)
    app.dependency_overrides[bind_principal] = lambda: None
    app.dependency_overrides[get_db_session] = lambda: SimpleNamespace(info={})
    app.dependency_overrides[require_current_user] = lambda: CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    with TestClient(app, raise_server_exceptions=False) as client:
        def send(name): return client.post("/customer-service/chat", json={"tenant_id": str(tenant), "session_id": name, "message": "hello"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            one, two = list(pool.map(send, ["one", "two"]))
    assert one.status_code == two.status_code == 409
    assert one.json()["data"]["write_tool_outcomes"][0]["business_commit_status"] == "COMMITTED"
    assert two.json()["data"]["write_tool_outcomes"][0]["business_commit_status"] == "UNKNOWN"
