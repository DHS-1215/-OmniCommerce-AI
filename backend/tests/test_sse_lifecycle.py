import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.api.v1 import llm
from app.core.auth_dependencies import CurrentUser, require_current_user
from app.core.exceptions import ModelGatewayException
from app.db.session import get_db_session
from app.llm.gateway import ModelGateway
from conftest import model_test_router
from app.llm.schemas import ChatRequest, LLMMessage
from app.llm.stream_cleanup import closing_stream
from app.llm.providers.openai_compatible import OpenAICompatibleProvider
from app.services.model_call_log_service import ModelCallLogService
from app.main import app


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Provider:
    provider_name = "fake"

    def __init__(self, *, block=False, error=None):
        self.block = block
        self.error = error
        self.started = asyncio.Event()
        self.closed = 0

    async def stream_chat(self, request, *, target):
        try:
            self.task = asyncio.current_task()
            self.started.set()
            yield "first"
            if self.block:
                await asyncio.Event().wait()
            if self.error:
                raise self.error
            yield "second"
        finally:
            self.closed += 1


def gateway(provider, log):
    return ModelGateway(
        provider_router=model_test_router(provider, "fake"),
        log_service=log,
    )


def request(tenant):
    return ChatRequest(tenant_id=tenant, provider="fake",
                       messages=[LLMMessage(role="user", content="hello")])


async def asgi_call(tenant, disconnect=False, messages=None):
    incoming = asyncio.Queue()
    await incoming.put({"type": "http.request", "body": json.dumps({
        "tenant_id": str(tenant), "provider": "fake",
        "messages": [{"role": "user", "content": "hello"}],
    }).encode(), "more_body": False})
    if messages is None:
        messages = []

    async def receive():
        return await incoming.get()

    async def send(message):
        messages.append(message)
        if disconnect and message["type"] == "http.response.body" and message.get("more_body"):
            await incoming.put({"type": "http.disconnect"})

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
             "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/api/v1/llm/chat/stream", "raw_path": b"/api/v1/llm/chat/stream",
             "query_string": b"", "headers": [(b"content-type", b"application/json")],
             "client": ("127.0.0.1", 1), "server": ("test", 80)}
    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    return messages


@pytest.mark.anyio
async def test_real_asgi_disconnect_closes_upstream(monkeypatch):
    tenant = uuid4()
    provider = Provider(block=True)
    log = SimpleNamespace(create_log=AsyncMock())
    actor = CurrentUser(uuid4(), uuid4(), "u", "u", tenant, "viewer")

    async def user():
        return actor

    async def session():
        yield SimpleNamespace(close=AsyncMock())

    app.dependency_overrides[require_current_user] = user
    app.dependency_overrides[get_db_session] = session
    monkeypatch.setattr(llm, "build_model_gateway", lambda **kwargs: gateway(provider, log))
    try:
        messages = await asgi_call(tenant, disconnect=True)
    finally:
        app.dependency_overrides.clear()
    assert provider.started.is_set() and provider.closed == 1 and provider.task.done()
    assert b"first" in b"".join(m.get("body", b"") for m in messages)
    assert b"[DONE]" not in b"".join(m.get("body", b"") for m in messages)
    log.create_log.assert_not_awaited()


@pytest.mark.anyio
async def test_cancel_asgi_request_closes_upstream_and_propagates(monkeypatch):
    tenant = uuid4()
    actor = CurrentUser(uuid4(), uuid4(), "u", "u", tenant, "viewer")
    provider = Provider(block=True)
    log = SimpleNamespace(create_log=AsyncMock())
    messages = []

    async def user():
        return actor

    async def session():
        yield SimpleNamespace(close=AsyncMock())

    app.dependency_overrides[require_current_user] = user
    app.dependency_overrides[get_db_session] = session
    monkeypatch.setattr(llm, "build_model_gateway", lambda **kwargs: gateway(provider, log))
    try:
        task = asyncio.create_task(asgi_call(tenant, messages=messages))
        await asyncio.wait_for(provider.started.wait(), 5)
        async def wait_first():
            while not any(b"first" in m.get("body", b"") for m in messages):
                await asyncio.sleep(0)
        await asyncio.wait_for(wait_first(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        app.dependency_overrides.clear()
    assert provider.closed == 1 and provider.task.done()
    assert b"[DONE]" not in b"".join(m.get("body", b"") for m in messages)
    log.create_log.assert_not_awaited()


@pytest.mark.anyio
async def test_normal_sse_and_success_log_failure(monkeypatch, caplog):
    tenant = uuid4()
    actor = CurrentUser(uuid4(), uuid4(), "u", "u", tenant, "viewer")
    provider = Provider()
    log = SimpleNamespace(create_log=AsyncMock(side_effect=RuntimeError("WS03_SECRET_ERROR_SENTINEL")))

    async def user():
        return actor

    async def session():
        yield SimpleNamespace(close=AsyncMock())

    app.dependency_overrides[require_current_user] = user
    app.dependency_overrides[get_db_session] = session
    monkeypatch.setattr(llm, "build_model_gateway", lambda **kwargs: gateway(provider, log))
    try:
        messages = await asgi_call(tenant)
    finally:
        app.dependency_overrides.clear()
    body = b"".join(m.get("body", b"") for m in messages)
    assert b"first" in body and b"second" in body and b"[DONE]" in body
    assert provider.closed == 1
    assert "Unable to persist successful stream model-call log" in caplog.text
    assert "WS03_SECRET_ERROR_SENTINEL" not in caplog.text
    log.create_log.assert_awaited_once()


@pytest.mark.anyio
async def test_asgi_stream_failure_aborts_with_safe_error(monkeypatch):
    import traceback

    tenant = uuid4()
    actor = CurrentUser(uuid4(), uuid4(), "u", "u", tenant, "viewer")
    provider = Provider(error=RuntimeError("WS03_SECRET_ERROR_SENTINEL"))
    log = SimpleNamespace(create_log=AsyncMock())
    monkeypatch.setitem(app.dependency_overrides, require_current_user, lambda: actor)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, lambda: SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(llm, "build_model_gateway", lambda **kwargs: gateway(provider, log))
    messages = []
    with pytest.raises(RuntimeError, match="MODEL_STREAM_FAILED") as caught:
        await asgi_call(tenant, messages=messages)
    assert "WS03_SECRET_ERROR_SENTINEL" not in "".join(traceback.format_exception(caught.value))
    body = b"".join(message.get("body", b"") for message in messages)
    assert b"first" in body and b"[DONE]" not in body
    assert provider.closed == 1
    assert log.create_log.await_args.kwargs["error_code"] == "MODEL_STREAM_FAILED"


@pytest.mark.anyio
@pytest.mark.parametrize("fails", [False, True])
async def test_provider_exception_remains_original_and_closes(fails):
    original = ModelGatewayException(code="UPSTREAM", message="failed")
    provider = Provider(error=original)
    log = SimpleNamespace(create_log=AsyncMock(side_effect=RuntimeError("log") if fails else None))
    received = []
    with pytest.raises(ModelGatewayException) as caught:
        async for chunk in gateway(provider, log).stream_chat(request(uuid4())):
            received.append(chunk)
    assert caught.value is original and received == ["first"] and provider.closed == 1
    assert log.create_log.await_args.kwargs["status"] == "failed"


@pytest.mark.anyio
async def test_cancel_propagates_and_close_is_idempotent():
    provider = Provider(block=True)
    log = SimpleNamespace(create_log=AsyncMock())
    stream = gateway(provider, log).stream_chat(request(uuid4()))

    async def consume():
        async for _ in stream:
            pass

    task = asyncio.create_task(consume())
    await provider.started.wait()
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await stream.aclose()
    await stream.aclose()
    assert provider.closed == 1
    log.create_log.assert_not_awaited()


@pytest.mark.anyio
async def test_generator_exit_closes_provider_without_success_log():
    provider = Provider(block=True)
    log = SimpleNamespace(create_log=AsyncMock())
    stream = gateway(provider, log).stream_chat(request(uuid4()))
    assert await anext(stream) == "first"
    await stream.aclose()
    await stream.aclose()
    assert provider.closed == 1
    log.create_log.assert_not_awaited()


@pytest.mark.anyio
async def test_unexpected_provider_exception_preserved_when_log_fails():
    original = RuntimeError("provider failed")
    provider = Provider(error=original)
    log = SimpleNamespace(create_log=AsyncMock(side_effect=RuntimeError("log failed")))
    with pytest.raises(RuntimeError) as caught:
        async for _ in gateway(provider, log).stream_chat(request(uuid4())):
            pass
    assert caught.value is original and provider.closed == 1
    assert log.create_log.await_args.kwargs["error_code"] == "MODEL_STREAM_FAILED"


@pytest.mark.anyio
async def test_cleanup_error_does_not_replace_cancel(caplog):
    class Broken:
        async def aclose(self):
            raise RuntimeError("WS03_SECRET_ERROR_SENTINEL")
    with pytest.raises(asyncio.CancelledError):
        async with closing_stream(Broken()):
            raise asyncio.CancelledError()
    assert "Failed to close a stream" in caplog.text
    assert "WS03_SECRET_ERROR_SENTINEL" not in caplog.text


@pytest.mark.anyio
async def test_concurrent_streams_close_independently():
    providers = [Provider(), Provider(block=True)]
    logs = [SimpleNamespace(create_log=AsyncMock()), SimpleNamespace(create_log=AsyncMock())]
    async def consume(i):
        return [x async for x in gateway(providers[i], logs[i]).stream_chat(request(uuid4()))]
    a, b = [asyncio.create_task(consume(i)) for i in range(2)]
    await providers[1].started.wait()
    assert await a == ["first", "second"]
    b.cancel()
    with pytest.raises(asyncio.CancelledError):
        await b
    assert [p.closed for p in providers] == [1, 1]
    logs[0].create_log.assert_awaited_once()
    logs[1].create_log.assert_not_awaited()


@pytest.mark.anyio
async def test_concurrent_asgi_requests_use_distinct_sessions_and_close(monkeypatch):
    tenant = uuid4()
    actor = CurrentUser(uuid4(), uuid4(), "u", "u", tenant, "viewer")
    sessions, providers, logs = [], [], []

    async def user():
        return actor

    async def session():
        value = SimpleNamespace(close=AsyncMock())
        sessions.append(value)
        yield value

    def build(**kwargs):
        provider = Provider(block=not providers)
        log = SimpleNamespace(create_log=AsyncMock())
        providers.append(provider)
        logs.append(log)
        return gateway(provider, log)

    app.dependency_overrides[require_current_user] = user
    app.dependency_overrides[get_db_session] = session
    monkeypatch.setattr(llm, "build_model_gateway", build)
    try:
        first = asyncio.create_task(asgi_call(tenant, disconnect=True))
        while not providers:
            await asyncio.sleep(0)
        second = asyncio.create_task(asgi_call(tenant))
        first_messages, second_messages = await asyncio.gather(first, second)
    finally:
        app.dependency_overrides.clear()
    assert len(sessions) == 2 and sessions[0] is not sessions[1]
    for session in sessions:
        session.close.assert_awaited_once()
    assert len(providers) == 2 and [p.closed for p in providers] == [1, 1]
    assert b"[DONE]" not in b"".join(m.get("body", b"") for m in first_messages)
    assert b"[DONE]" in b"".join(m.get("body", b"") for m in second_messages)
    logs[0].create_log.assert_not_awaited()
    logs[1].create_log.assert_awaited_once()


@pytest.mark.anyio
async def test_provider_http_stream_and_client_close_on_disconnect(monkeypatch):
    tenant = uuid4()
    actor = CurrentUser(uuid4(), uuid4(), "u", "u", tenant, "viewer")
    closed = []
    class Response:
        status_code = 200
        def raise_for_status(self):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            closed.append("response")
        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"first"}}]}'
            await asyncio.Event().wait()
    class Client:
        def __init__(self, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            closed.append("client")
        def stream(self, *args, **kwargs):
            return Response()
    monkeypatch.setattr("app.llm.providers.openai_compatible.httpx.AsyncClient", Client)
    provider = OpenAICompatibleProvider()
    provider._headers = lambda: {}
    log = SimpleNamespace(create_log=AsyncMock())
    router = model_test_router(provider, "fake")
    async def user():
        return actor
    async def session():
        yield SimpleNamespace(close=AsyncMock())
    app.dependency_overrides[require_current_user] = user
    app.dependency_overrides[get_db_session] = session
    monkeypatch.setattr(llm, "build_model_gateway",
                        lambda **kwargs: ModelGateway(provider_router=router, log_service=log))
    try:
        messages = await asgi_call(tenant, disconnect=True)
    finally:
        app.dependency_overrides.clear()
    assert closed == ["response", "client"]
    assert b"[DONE]" not in b"".join(m.get("body", b"") for m in messages)
    log.create_log.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["create", "commit"])
async def test_log_session_failure_does_not_break_completed_stream(failure, caplog):
    class Session:
        def __init__(self):
            self.flush = AsyncMock()
            self.refresh = AsyncMock()
            self.commit = AsyncMock(side_effect=RuntimeError("commit failed"))
            self.rollback = AsyncMock()
            self.closed = False
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            self.closed = True
        def add(self, value):
            pass
    session = Session()
    def factory():
        if failure == "create":
            raise RuntimeError("session creation failed")
        return session
    provider = Provider()
    service = ModelCallLogService(session_factory=factory)
    result = [chunk async for chunk in gateway(provider, service).stream_chat(request(uuid4()))]
    assert result == ["first", "second"] and provider.closed == 1
    assert "Unable to persist successful stream model-call log" in caplog.text
    if failure == "commit":
        session.rollback.assert_awaited_once()
        assert session.closed
