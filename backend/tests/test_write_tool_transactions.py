"""Exercise both real Tool and Service paths with transactional repository substitutes."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.resource_authorization import AuthorizationContext, _CONTEXT
from app.core.auth_dependencies import CurrentUser
from app.core.idempotency_runtime import _ROOT_KEY
from app.services import idempotent_customer_creation
from test_idempotency_transaction_service import Session as IdempotencySession, Store
from app.schemas.aftersale import AfterSaleCreateRequest
from app.schemas.ticket import CustomerServiceTicketCreateRequest
from app.services.aftersale_service import AfterSaleService
from app.services.ticket_service import CustomerServiceTicketService
from app.tools import aftersale_tools, ticket_tools


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("success_kind", ["ticket", "aftersale"])
async def test_one_tool_commits_later_tool_rolls_back_without_touching_business(monkeypatch, success_kind):
    tenant, user, order = uuid4(), uuid4(), uuid4()
    principal = AuthorizationContext(user, tenant, "operator")
    committed, sessions, store = [], [], Store()
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))

    class Session(IdempotencySession):
        def __init__(self):
            super().__init__(store)
            self.info, self.business_pending, self.closed = {}, [], False
            sessions.append(self)

        async def __aenter__(self): return self
        async def __aexit__(self, *args): self.closed = True

        @asynccontextmanager
        async def begin(self):
            try:
                async with super().begin():
                    yield
            except BaseException:
                self.business_pending.clear()
                raise
            else:
                committed.extend(self.business_pending)
                self.business_pending.clear()

    async def repository_create(session, *, ticket):
        assert session.info[_CONTEXT] is principal
        ticket.id = uuid4()
        ticket.created_at = ticket.updated_at = datetime.now(timezone.utc)
        session.business_pending.append(ticket)
        kind = "aftersale" if hasattr(ticket, "after_sale_type") else "ticket"
        if kind != success_kind:
            raise ValueError("failure after staged insert")
        return ticket

    monkeypatch.setattr(ticket_tools, "AsyncSessionLocal", Session)
    monkeypatch.setattr(aftersale_tools, "AsyncSessionLocal", Session)
    ticket_service = CustomerServiceTicketService()
    ticket_service.ticket_repository.create = AsyncMock(side_effect=repository_create)
    aftersale_service = AfterSaleService()
    aftersale_service.aftersale_repository.create = AsyncMock(side_effect=repository_create)
    aftersale_service.user_repository.get_by_user_no = AsyncMock(return_value=SimpleNamespace(id=user))
    aftersale_service.order_repository.get_by_order_no = AsyncMock(return_value=SimpleNamespace(id=order, user_id=user))
    business = SimpleNamespace(info={_CONTEXT: principal, _ROOT_KEY: "stable-test-key"}, commit=AsyncMock(), rollback=AsyncMock())
    ticket = ticket_tools.TicketTools(business, ticket_service)
    aftersale = aftersale_tools.AftersaleTools(business, aftersale_service)
    ticket_request = CustomerServiceTicketCreateRequest(tenant_id=tenant, category="other", title="test")
    aftersale_request = AfterSaleCreateRequest(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="test")

    async def create(kind):
        if kind == "ticket": return await ticket.create_customer_service_ticket(payload=ticket_request)
        return await aftersale.create_aftersale_ticket(payload=aftersale_request)

    first = await create(success_kind)
    second = await create("aftersale" if success_kind == "ticket" else "ticket")
    assert first.success and not second.success
    assert first.business_commit_status == "COMMITTED"
    assert second.business_commit_status == "NOT_COMMITTED"
    assert len(committed) == 1 and committed[0].tenant_id == tenant
    assert first.data["ticket_no"] == committed[0].ticket_no
    assert len(sessions) == 2 and all(s.closed and not s.business_pending for s in sessions)
    assert [s.commits for s in sessions] == [1, 0] and [s.rollbacks for s in sessions] == [0, 1]
    business.commit.assert_not_awaited()
    business.rollback.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
async def test_direct_service_does_not_own_callers_transaction(kind):
    tenant, user, order = uuid4(), uuid4(), uuid4()
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock(), close=AsyncMock())

    async def create(session, *, ticket):
        assert session is db
        ticket.id = uuid4()
        ticket.created_at = ticket.updated_at = datetime.now(timezone.utc)
        return ticket

    if kind == "ticket":
        service = CustomerServiceTicketService()
        service.ticket_repository.create = AsyncMock(side_effect=create)
        await service.create_ticket(db, request=CustomerServiceTicketCreateRequest(tenant_id=tenant, category="other", title="test"))
    else:
        service = AfterSaleService()
        service.user_repository.get_by_user_no = AsyncMock(return_value=SimpleNamespace(id=user))
        service.order_repository.get_by_order_no = AsyncMock(return_value=SimpleNamespace(id=order, user_id=user))
        service.aftersale_repository.create = AsyncMock(side_effect=create)
        await service.create_after_sale_ticket(db, request=AfterSaleCreateRequest(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="test"))
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()
    db.close.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["ticket", "aftersale"])
@pytest.mark.parametrize("fail", [False, True])
async def test_api_owns_creation_transaction(monkeypatch, kind, fail):
    from app.api.v1 import tickets, aftersales

    tenant = uuid4()
    actor = CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    monkeypatch.setattr(idempotent_customer_creation, "fingerprint_keys", lambda: ("v1", {"v1": b"test"}))
    session = IdempotencySession(Store())
    request = SimpleNamespace(headers={"Idempotency-Key": "stable-test-key"}, state=SimpleNamespace(request_id="test"))
    if kind == "ticket":
        payload = CustomerServiceTicketCreateRequest(tenant_id=tenant, category="other", title="test")
        service, endpoint, method = tickets.ticket_service, tickets.create_customer_service_ticket, "create_ticket"
    else:
        payload = AfterSaleCreateRequest(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="test")
        service, endpoint, method = aftersales.aftersale_service, aftersales.create_after_sale_ticket, "create_after_sale_ticket"
    resource = SimpleNamespace(id=uuid4(), model_dump=lambda **kwargs: {"ticket_no": "T"})
    operation = AsyncMock(side_effect=ValueError("write failed") if fail else None, return_value=resource)
    monkeypatch.setattr(service, method, operation)
    if fail:
        with pytest.raises(ValueError, match="write failed"):
            await endpoint(request=request, payload=payload, db=session, current_user=actor)
    else:
        await endpoint(request=request, payload=payload, db=session, current_user=actor)
    assert session.commits == int(not fail) and session.rollbacks == int(fail)
    assert not session.in_transaction()
    assert operation.await_args.args[0] is session
