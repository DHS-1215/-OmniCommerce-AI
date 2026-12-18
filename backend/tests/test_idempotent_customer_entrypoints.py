"""No-DB entrypoint integration; transaction and storage are substitutes."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import Response
from sqlalchemy.sql.selectable import Select

from app.core.auth_dependencies import CurrentUser
from app.core.idempotency_runtime import _ROOT_KEY
from app.core.resource_authorization import AuthorizationContext, _CONTEXT
from app.models.idempotency import IdempotencyRecord
from app.schemas.ticket import CustomerServiceTicketCreateRequest
from app.schemas.aftersale import AfterSaleCreateRequest
from app.services import idempotent_customer_creation
from test_idempotency_transaction_service import Result, Session, Store


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
@pytest.mark.parametrize("first_entry", ["http", "agent"])
async def test_http_and_agent_replay_shared_operation(monkeypatch, kind, first_entry):
    from app.api.v1 import tickets, aftersales
    from app.tools import ticket_tools, aftersale_tools

    tenant, user = uuid4(), uuid4()
    principal = AuthorizationContext(user, tenant, "operator")
    actor = CurrentUser(uuid4(), user, "user", "name", tenant, "operator")
    store = Store(); calls = []
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))

    class Resource:
        def __init__(self): self.id = uuid4()
        def model_dump(self, **kwargs): return {"id": str(self.id)}

    class Db(Session):
        def __init__(self): super().__init__(store); self.info = {}
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def execute(self, stmt, params=None):
            if isinstance(stmt, Select) and stmt.column_descriptions[0].get("entity") is not IdempotencyRecord:
                return Result(next(iter(store.resources.values()), None))
            return await super().execute(stmt, params)

    async def create(db, *, request):
        calls.append(kind); db.pending_resource = Resource(); return db.pending_resource

    if kind == "ticket":
        api, tool_module = tickets, ticket_tools
        service, method = tickets.ticket_service, "create_ticket"
        payload = CustomerServiceTicketCreateRequest(tenant_id=tenant, title="x", category="other")
        endpoint, tool_cls, tool_method = tickets.create_customer_service_ticket, ticket_tools.TicketTools, "create_customer_service_ticket"
    else:
        api, tool_module = aftersales, aftersale_tools
        service, method = aftersales.aftersale_service, "create_after_sale_ticket"
        payload = AfterSaleCreateRequest(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="r")
        endpoint, tool_cls, tool_method = aftersales.create_after_sale_ticket, aftersale_tools.AftersaleTools, "create_aftersale_ticket"
    monkeypatch.setattr(service, method, create)
    monkeypatch.setattr(tool_module, "AsyncSessionLocal", Db)
    request = SimpleNamespace(headers={"Idempotency-Key": "same"}, state=SimpleNamespace(request_id="test"))
    caller = SimpleNamespace(info={_CONTEXT: principal, _ROOT_KEY: "same"})
    tool = getattr(tool_cls(caller, service), tool_method)
    response = Response()
    if first_entry == "http":
        first = await endpoint(request=request, payload=payload, db=Db(), current_user=actor, response=response)
        replay = await tool(payload=payload)
        assert replay.success and replay.business_commit_status == "COMMITTED"
        assert replay.data == first.data and response.status_code == 200
    else:
        first = await tool(payload=payload)
        replay = await endpoint(request=request, payload=payload, db=Db(), current_user=actor, response=response)
        assert first.success and first.business_commit_status == "COMMITTED"
        assert replay.data == first.data and response.status_code == 200
        assert response.headers["Idempotency-Replayed"] == "true"
    assert calls == [kind]
    changed = payload.model_copy(update={"title": "different"} if kind == "ticket" else {"reason": "different"})
    with pytest.raises(Exception) as conflict:
        await endpoint(request=request, payload=changed, db=Db(), current_user=actor, response=Response())
    assert getattr(conflict.value, "code", None) == "IDEMPOTENCY_KEY_CONFLICT"
    assert calls == [kind]
    request.headers["Idempotency-Key"] = "independent-intent"
    second = await endpoint(request=request, payload=payload, db=Db(), current_user=actor, response=Response())
    assert second.data != first.data and calls == [kind, kind]


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
async def test_http_missing_key_rejected_before_database(kind):
    from app.api.v1 import tickets, aftersales
    from app.core.exceptions import BaseAppException
    tenant = uuid4(); actor = CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    request = SimpleNamespace(headers={}, state=SimpleNamespace(request_id="test"))
    payload = (CustomerServiceTicketCreateRequest(tenant_id=tenant, title="x", category="other") if kind == "ticket" else
               AfterSaleCreateRequest(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="r"))
    endpoint = tickets.create_customer_service_ticket if kind == "ticket" else aftersales.create_after_sale_ticket
    with pytest.raises(BaseAppException) as caught:
        await endpoint(request=request, payload=payload, db=SimpleNamespace(), current_user=actor, response=Response())
    assert caught.value.code == "IDEMPOTENCY_KEY_REQUIRED" and caught.value.status_code == 400


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
async def test_authentication_session_does_not_start_business_session(monkeypatch, kind):
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.core import auth_dependencies
    from app.api.v1 import tickets, aftersales
    tenant, user = uuid4(), uuid4()
    actor = CurrentUser(uuid4(), user, "u", "name", tenant, "operator")
    business = AsyncSession()
    auth_session = SimpleNamespace()
    class AuthSession:
        async def __aenter__(self): return auth_session
        async def __aexit__(self, *args): pass
    async def load(**kwargs):
        assert kwargs["session"] is auth_session and not business.in_transaction()
        return actor
    async def create(db, **kwargs):
        assert db is business and not db.in_transaction()
        return SimpleNamespace(resource={"id": "resource"}, replayed=False, business_commit_status="COMMITTED")
    monkeypatch.setattr(auth_dependencies, "AsyncSessionLocal", AuthSession)
    monkeypatch.setattr(auth_dependencies, "_load_user_from_credentials", load)
    module = tickets if kind == "ticket" else aftersales
    monkeypatch.setattr(module, "create_idempotently", create)
    request = SimpleNamespace(headers={"Idempotency-Key": "key"}, state=SimpleNamespace(request_id="test"))
    current = await auth_dependencies.require_current_user(request, credentials=object())
    payload = (CustomerServiceTicketCreateRequest(tenant_id=tenant, title="x", category="other") if kind == "ticket" else
               AfterSaleCreateRequest(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="r"))
    endpoint = tickets.create_customer_service_ticket if kind == "ticket" else aftersales.create_after_sale_ticket
    try:
        await endpoint(request=request, payload=payload, db=business, current_user=current, response=Response())
        assert not business.in_transaction()
    finally:
        await business.close()


@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
@pytest.mark.parametrize("outcome", ["NOT_COMMITTED", "UNKNOWN", "COMMITTED"])
def test_http_exception_preserves_commit_state(monkeypatch, kind, outcome):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.v1 import tickets, aftersales
    from app.core.auth_dependencies import require_current_user
    from app.core.exceptions import unhandled_exception_handler
    from app.db.session import get_db_session
    tenant = uuid4(); actor = CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    module = tickets if kind == "ticket" else aftersales
    async def fail(*args, **kwargs):
        exc = RuntimeError("internal detail")
        exc.business_commit_status = outcome
        raise exc
    monkeypatch.setattr(module, "create_idempotently", fail)
    app = FastAPI(); app.include_router(module.router, prefix="/resource")
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.dependency_overrides[require_current_user] = lambda: actor
    app.dependency_overrides[get_db_session] = lambda: object()
    payload = ({"tenant_id": str(tenant), "title": "x", "category": "other"} if kind == "ticket" else
               {"tenant_id": str(tenant), "user_no": "u", "order_no": "o", "after_sale_type": "refund", "reason": "r"})
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/resource", json=payload, headers={"Idempotency-Key": "key"})
    assert response.status_code == 500
    assert response.json()["data"]["write_tool_outcomes"] == [{"tool_name": f"{kind}.create", "business_commit_status": outcome}]
    assert "internal detail" not in response.text


@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
def test_http_render_failure_after_committed_result(monkeypatch, kind):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import fastapi.routing
    from app.api.v1 import tickets, aftersales
    from app.core.auth_dependencies import require_current_user
    from app.core.exceptions import unhandled_exception_handler
    from app.db.session import get_db_session
    tenant = uuid4(); actor = CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    module = tickets if kind == "ticket" else aftersales
    create = AsyncMock(return_value=SimpleNamespace(resource={"id": "x"}, replayed=False, business_commit_status="COMMITTED"))
    monkeypatch.setattr(module, "create_idempotently", create)
    async def fail_serialization(*args, **kwargs):
        raise ValueError("private render failure")
    monkeypatch.setattr(fastapi.routing, "serialize_response", fail_serialization)
    app = FastAPI(); app.include_router(module.router, prefix="/resource")
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.dependency_overrides[require_current_user] = lambda: actor
    app.dependency_overrides[get_db_session] = lambda: object()
    payload = ({"tenant_id": str(tenant), "title": "x", "category": "other"} if kind == "ticket" else
               {"tenant_id": str(tenant), "user_no": "u", "order_no": "o", "after_sale_type": "refund", "reason": "r"})
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/resource", json=payload, headers={"Idempotency-Key": "key"})
    assert response.status_code == 500
    assert response.json()["data"]["write_tool_outcomes"] == [{"tool_name": f"{kind}.create", "business_commit_status": "COMMITTED"}]
    assert "private render failure" not in response.text
    create.assert_awaited_once()
