import asyncio
from uuid import uuid4

import pytest

from app.llm.providers.openai_compatible import OpenAICompatibleProvider
from app.llm.schemas import ChatRequest, LLMMessage


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_stream(monkeypatch, *, source_error=None, stream_error=None, client_error=None, blocked=None):
    events = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, kind, value, traceback):
            events.append(("stream", value))
            if stream_error:
                raise stream_error

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"first"}}]}'
            if blocked is not None:
                blocked.set()
                await asyncio.Event().wait()
            if source_error:
                raise source_error
            yield 'data: [DONE]'

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, kind, value, traceback):
            events.append(("client", value))
            if client_error:
                raise client_error

        def stream(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr("app.llm.providers.openai_compatible.httpx.AsyncClient", Client)
    provider = OpenAICompatibleProvider()
    provider._headers = lambda: {}
    request = ChatRequest(tenant_id=uuid4(), messages=[LLMMessage(role="user", content="test")])
    return provider.stream_chat(request), events


@pytest.mark.anyio
@pytest.mark.parametrize("signal", ["model", "cancel", "exit"])
@pytest.mark.parametrize("both", [False, True])
async def test_original_error_survives_context_exit_failures(monkeypatch, caplog, signal, both):
    original = {"model": RuntimeError("model failure"),
                "cancel": asyncio.CancelledError(), "exit": GeneratorExit()}[signal]
    stream, events = make_stream(monkeypatch, source_error=original if signal == "model" else None,
                                 stream_error=RuntimeError("stream cleanup"),
                                 client_error=RuntimeError("client cleanup") if both else None)
    assert await anext(stream) == "first"
    with pytest.raises(type(original)) as caught:
        if signal == "model":
            await anext(stream)
        else:
            await stream.athrow(original)
    assert caught.value is original
    assert events == [("stream", original), ("client", original)]
    assert "Failed to close model HTTP stream" in caplog.text
    assert ("Failed to close model HTTP client" in caplog.text) == both


@pytest.mark.anyio
async def test_task_cancellation_survives_both_context_exit_failures(monkeypatch, caplog):
    blocked = asyncio.Event()
    stream, events = make_stream(monkeypatch, blocked=blocked,
                                 stream_error=RuntimeError("stream cleanup"),
                                 client_error=RuntimeError("client cleanup"))

    async def consume():
        return [item async for item in stream]

    task = asyncio.create_task(consume())
    await asyncio.wait_for(blocked.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError) as caught:
        await task
    assert task.done()
    assert events == [("stream", caught.value), ("client", caught.value)]
    assert "Failed to close model HTTP stream" in caplog.text
    assert "Failed to close model HTTP client" in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize("which", ["stream", "client", "both"])
async def test_normal_completion_exposes_cleanup_failure(monkeypatch, caplog, which):
    stream_error = RuntimeError("stream cleanup") if which in ("stream", "both") else None
    client_error = RuntimeError("client cleanup") if which in ("client", "both") else None
    stream, events = make_stream(monkeypatch, stream_error=stream_error, client_error=client_error)
    with pytest.raises(RuntimeError) as caught:
        _ = [item async for item in stream]
    assert caught.value is (stream_error or client_error)
    assert [name for name, _ in events] == ["stream", "client"]
    if which == "both":
        assert "Failed to close model HTTP client" in caplog.text


@pytest.mark.anyio
async def test_normal_and_repeated_close(monkeypatch):
    stream, events = make_stream(monkeypatch)
    assert [item async for item in stream] == ["first"]
    await stream.aclose()
    await stream.aclose()
    assert events == [("stream", None), ("client", None)]
