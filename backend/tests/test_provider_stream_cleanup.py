import asyncio
from uuid import uuid4

import pytest

from app.llm.schemas import ResolvedTarget

from app.llm.providers.openai_compatible import OpenAICompatibleProvider
from app.llm.schemas import ChatRequest, LLMMessage
from app.llm.stream_cleanup import closing_stream


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_stream(monkeypatch, *, source_error=None, stream_error=None, client_error=None, blocked=None, gates=None):
    events = []

    async def exit_gate(name):
        if gates is not None:
            gates['_tasks'].append(asyncio.current_task())
        if gates is not None and name in gates:
            gate = gates[name]
            gate['task'] = asyncio.current_task()
            gate['entered'].set()
            await gate['release'].wait()
            gate['finished'] = True

    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, kind, value, traceback):
            events.append(("stream", value))
            await exit_gate('stream')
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
            await exit_gate('client')
            if client_error:
                raise client_error

        def stream(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr("app.llm.providers.openai_compatible.httpx.AsyncClient", Client)
    provider = OpenAICompatibleProvider()
    provider._headers = lambda: {}
    request = ChatRequest(tenant_id=uuid4(), messages=[LLMMessage(role="user", content="test")])
    target = ResolvedTarget("test", "openai_compatible", "chat", "chat", "stream_chat", "v1", "v1", "explicit_pair")
    return provider.stream_chat(request, target=target), events


@pytest.mark.anyio
@pytest.mark.parametrize("resource,model_error,cancels,failures", [
    ("stream", False, 1, ()),
    ("client", False, 1, ()),
    ("stream", True, 1, ()),
    ("client", True, 1, ()),
    ("stream", False, 2, ()),
    ("stream", False, 1, ("stream",)),
    ("client", False, 1, ("client",)),
    ("stream", True, 1, ("stream",)),
    ("client", True, 1, ("client",)),
    ("stream", True, 1, ("stream", "client")),
])
async def test_cancel_during_context_exit_waits_for_all_cleanup(
        monkeypatch, caplog, resource, model_error, cancels, failures):
    original = ValueError("original model error") if model_error else None
    gate = {"entered": asyncio.Event(), "release": asyncio.Event(), "finished": False}
    gates = {resource: gate, '_tasks': []}
    stream, events = make_stream(
        monkeypatch, source_error=original, gates=gates,
        stream_error=RuntimeError("stream cleanup") if "stream" in failures else None,
        client_error=RuntimeError("client cleanup") if "client" in failures else None,
    )

    async def consume():
        return [item async for item in stream]

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(gate["entered"].wait(), 5)
        for _ in range(cancels):
            task.cancel()
            await asyncio.sleep(0)
        assert not task.done() and not gate["task"].done()
        gate["release"].set()
        with pytest.raises(asyncio.CancelledError) as caught:
            await asyncio.wait_for(task, 5)
        assert gate["finished"] and gate["task"].done()
        assert [name for name, _ in events] == ["stream", "client"]
        assert len(gates['_tasks']) == 2 and all(t.done() for t in gates['_tasks'])
        await asyncio.gather(*gates['_tasks'], return_exceptions=True)
        if original:
            cause = caught.value
            seen = set()
            while cause is not None and id(cause) not in seen and cause is not original:
                seen.add(id(cause))
                cause = cause.__cause__ or cause.__context__
            assert cause is original
        for failure in failures:
            assert f"Failed to close model HTTP {failure}" in caplog.text
    finally:
        gate["release"].set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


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


@pytest.mark.anyio
async def test_outer_generator_close_waits_after_repeated_cancel():
    entered, release = asyncio.Event(), asyncio.Event()
    original = ValueError("original")
    close_task = None

    class Stream:
        async def aclose(self):
            nonlocal close_task
            close_task = asyncio.current_task()
            entered.set()
            await release.wait()

    async def consume():
        async with closing_stream(Stream()):
            raise original

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(entered.wait(), 5)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
        assert not task.done() and not close_task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError) as caught:
            await asyncio.wait_for(task, 5)
        assert caught.value.__cause__ is original
        assert close_task.done()
        await close_task
    finally:
        release.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
