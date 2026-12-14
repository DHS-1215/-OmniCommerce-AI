"""Connection-pool event tests with a fake DBAPI connection, no database."""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import QueuePool

from app.agents import prompt_read
from app.api.v1.resource_context import bind_principal
from app.core import auth_dependencies as auth
from app.core.resource_authorization import _CONTEXT
from app.models.user import UserProfile


class FakeConnection:
    def rollback(self):
        pass

    def close(self):
        pass


class ReadSession:
    def __init__(self, pool):
        self.pool = pool
        self.info = {}
        self.connection = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        if self.connection is not None:
            self.connection.close()

    def read(self):
        self.connection = self.pool.connect()


@pytest.fixture
def pool():
    value = QueuePool(FakeConnection, pool_size=2, max_overflow=0)
    counts = {"checkout": 0, "checkin": 0}
    for name in counts:
        def count(*args, name=name):
            counts[name] += 1
        event.listen(value, name, count)
    yield value, counts
    value.dispose()


def test_auth_returns_connection_before_business_and_binds_principal(pool, monkeypatch):
    p, counts = pool
    business = AsyncSession()
    user = auth.CurrentUser(uuid4(), uuid4(), "U", "name", uuid4(), "operator")
    monkeypatch.setattr(auth, "AsyncSessionLocal", lambda: ReadSession(p))

    async def load(**kwargs):
        assert kwargs["session"] is not business
        kwargs["session"].read()
        assert p.checkedout() == 1
        return user

    monkeypatch.setattr(auth, "_load_user_from_credentials", load)

    async def run():
        async with business.begin():
            result = await auth.require_current_user(SimpleNamespace(), object())
            assert result == user and p.checkedout() == 0
            assert business.in_transaction()
            binding = bind_principal(user, business)
            await anext(binding)
            assert business.info[_CONTEXT].tenant_id == user.tenant_id
            await binding.aclose()
            assert _CONTEXT not in business.info
            assert business.in_transaction()
        await business.close()

    asyncio.run(run())
    assert counts == {"checkout": 1, "checkin": 1}


def test_short_prompt_read_returns_connection_before_external_wait(pool, monkeypatch):
    p, counts = pool
    business = AsyncSession()
    business.info["principal"] = "verified"
    monkeypatch.setattr(prompt_read, "AsyncSessionLocal", lambda: ReadSession(p))

    class Service:
        async def render_prompt(self, session, *, payload):
            assert session is not business and session.info == business.info
            session.read()
            assert p.checkedout() == 1
            return "materialized"

    async def run():
        assert await prompt_read.render_agent_prompt(Service(), business, payload=None) == "materialized"
        assert p.checkedout() == 0  # before the model/network wait
        await asyncio.sleep(0)
        await business.close()

    asyncio.run(run())
    assert counts == {"checkout": 1, "checkin": 1}


def test_customer_agent_releases_prompt_connection_before_model_call(pool, monkeypatch):
    from app.agents.customer_service.nodes import identify_intent_node

    p, counts = pool
    business = AsyncSession()
    monkeypatch.setattr(prompt_read, "AsyncSessionLocal", lambda: ReadSession(p))
    calls = []

    class Prompts:
        async def render_prompt(self, session, *, payload):
            session.read()
            return SimpleNamespace(model_config_json={}, template_id=uuid4(),
                                   version_id=uuid4(), rendered_content="prompt")

    class Model:
        async def chat(self, request):
            calls.append(p.checkedout())
            return SimpleNamespace(content='{"intent":"unknown","confidence":0}')

    async def run():
        state = {"tenant_id": uuid4(), "message": "hello", "metadata": {}}
        await identify_intent_node(state, db=business, prompt_service=Prompts(), model_gateway=Model())
        assert calls == [0]
        await business.close()

    asyncio.run(run())
    assert counts == {"checkout": 1, "checkin": 1}


def test_active_business_transaction_is_never_replaced_or_ended(monkeypatch):
    business = AsyncSession()
    monkeypatch.setattr(prompt_read, "AsyncSessionLocal", lambda: pytest.fail("independent read"))

    class Service:
        async def render_prompt(self, session, *, payload):
            assert session is business and session.in_transaction()
            return "same snapshot"

    async def run():
        async with business.begin():
            assert await prompt_read.render_agent_prompt(Service(), business, payload=None) == "same snapshot"
            assert business.in_transaction()
        await business.close()

    asyncio.run(run())


def test_pending_business_write_is_preserved(monkeypatch):
    business = AsyncSession()
    pending = UserProfile(tenant_id=uuid4(), user_no="pending")
    business.add(pending)
    monkeypatch.setattr(prompt_read, "AsyncSessionLocal", lambda: pytest.fail("independent read"))

    class Service:
        async def render_prompt(self, session, *, payload):
            assert session is business and pending in session.new
            return "existing transaction"

    async def run():
        assert await prompt_read.render_agent_prompt(Service(), business, payload=None) == "existing transaction"
        assert pending in business.new and business.in_transaction()
        await business.close()

    asyncio.run(run())


@pytest.mark.parametrize("failure", [ValueError, asyncio.CancelledError])
def test_auth_failure_and_cancellation_return_connection(pool, monkeypatch, failure):
    p, counts = pool
    monkeypatch.setattr(auth, "AsyncSessionLocal", lambda: ReadSession(p))

    async def load(**kwargs):
        kwargs["session"].read()
        raise failure()

    monkeypatch.setattr(auth, "_load_user_from_credentials", load)
    with pytest.raises(failure):
        asyncio.run(auth.require_current_user(SimpleNamespace(), object()))
    assert p.checkedout() == 0
    assert counts == {"checkout": 1, "checkin": 1}


@pytest.mark.parametrize("failure", [ValueError, asyncio.CancelledError])
def test_prompt_read_failure_and_cancellation_return_connection(pool, monkeypatch, failure):
    p, counts = pool
    business = AsyncSession()
    monkeypatch.setattr(prompt_read, "AsyncSessionLocal", lambda: ReadSession(p))

    class Service:
        async def render_prompt(self, session, *, payload):
            session.read()
            raise failure()

    async def run():
        with pytest.raises(failure):
            await prompt_read.render_agent_prompt(Service(), business, payload=None)
        assert p.checkedout() == 0
        assert not business.in_transaction()
        await business.close()

    asyncio.run(run())
    assert counts == {"checkout": 1, "checkin": 1}
