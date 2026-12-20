import logging
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.exceptions import ModelGatewayException
from app.llm.gateway import ModelGateway
from conftest import model_test_router
from app.llm.schemas import ChatRequest, ChatResponse, EmbeddingRequest, EmbeddingResponse, LLMMessage
from app.services.model_call_log_service import ModelCallLogService


@pytest.fixture
def anyio_backend():
    return "asyncio"


class IndependentSession:
    def __init__(self):
        self.added = []
        self.commit = AsyncMock()
        self.flush = AsyncMock()
        self.rollback = AsyncMock()
        self.refresh = AsyncMock()
        self.scalar = AsyncMock(return_value=None)
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    def add(self, obj):
        self.added.append(obj)


@pytest.mark.anyio
async def test_log_has_own_session():
    session = IndependentSession()
    service = ModelCallLogService(session_factory=lambda: session)
    result = await service.create_log(tenant_id=uuid4(), provider="mock",
                                      model_name="test", model_type="llm",
                                      call_type="chat", status="success")
    assert session.added == [result]
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()
    assert session.closed


@pytest.mark.anyio
async def test_log_failure_rolls_back_only_its_session():
    session = IndependentSession()
    session.commit.side_effect = RuntimeError("independent log failure")
    service = ModelCallLogService(session_factory=lambda: session)
    with pytest.raises(RuntimeError, match="independent log failure"):
        await service.create_log(tenant_id=uuid4(), provider="mock", model_name="test",
                                 model_type="llm", call_type="chat", status="failed")
    session.rollback.assert_awaited_once()
    assert session.closed


@pytest.mark.anyio
async def test_uncommitted_prompt_reference_rejected_before_insert():
    session = IndependentSession()
    service = ModelCallLogService(session_factory=lambda: session)
    with pytest.raises(ValueError, match="not independently visible"):
        await service.create_log(tenant_id=uuid4(), provider="mock", model_name="test",
                                 model_type="llm", call_type="chat", status="success",
                                 prompt_version_id=uuid4())
    assert not session.added
    session.commit.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["chat", "embeddings", "stream"])
async def test_model_error_survives_failed_log(kind, caplog):
    original = ModelGatewayException(code="PROVIDER_FAILED", message="WS03_SECRET_ERROR_SENTINEL")

    class Provider:
        provider_name = "fake"

        async def chat(self, request, *, target):
            raise original

        async def embeddings(self, request, *, target):
            raise original

        async def stream_chat(self, request, *, target):
            raise original
            yield "unused"

    provider = Provider()
    router = model_test_router(provider, "fake")
    log = AsyncMock()
    log.create_log.side_effect = RuntimeError("WS03_SECRET_AUDIT_SENTINEL")
    gateway = ModelGateway(provider_router=router, log_service=log)
    with caplog.at_level(logging.ERROR), pytest.raises(ModelGatewayException) as caught:
        if kind == "chat":
            await gateway.chat(ChatRequest(tenant_id=uuid4(), messages=[
                LLMMessage(role="user", content="hello")]))
        elif kind == "embeddings":
            await gateway.embeddings(EmbeddingRequest(tenant_id=uuid4(), texts=["hello"]))
        else:
            async for _ in gateway.stream_chat(ChatRequest(tenant_id=uuid4(), messages=[
                LLMMessage(role="user", content="hello")])):
                pass
    assert caught.value is original
    assert "RuntimeError" in caplog.text
    assert "MODEL_AUDIT_WRITE_FAILED" in caplog.text
    assert "WS03_SECRET_" not in caplog.text
    assert "error_message" not in log.create_log.await_args.kwargs
    assert any("RuntimeError" in note for note in original.__notes__)


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["chat", "embeddings", "stream_chat"])
@pytest.mark.parametrize("fails", [False, True])
async def test_model_audit_does_not_store_sensitive_text(operation, fails):
    input_marker = "WS03_SECRET_INPUT_SENTINEL"
    output_marker = "WS03_SECRET_OUTPUT_SENTINEL"
    failure = RuntimeError("WS03_SECRET_ERROR_SENTINEL")

    class Provider:
        async def chat(self, request, *, target):
            if fails:
                raise failure
            return ChatResponse(provider="fake", model_name="fake-chat-model",
                                content=output_marker, raw_response_id=output_marker)

        async def embeddings(self, request, *, target):
            if fails:
                raise failure
            return EmbeddingResponse(provider="fake", model_name="fake-embedding-model",
                                     embeddings=[[0.1]], raw_response_id=output_marker)

        async def stream_chat(self, request, *, target):
            yield output_marker
            if fails:
                raise failure

    session = IndependentSession()
    gateway = ModelGateway(model_test_router(Provider()), ModelCallLogService(session_factory=lambda: session))
    tenant = uuid4()
    chat = ChatRequest(tenant_id=tenant, messages=[LLMMessage(role="user", content=input_marker)])

    async def invoke():
        if operation == "embeddings":
            return await gateway.embeddings(EmbeddingRequest(tenant_id=tenant, texts=[input_marker]))
        if operation == "stream_chat":
            return [chunk async for chunk in gateway.stream_chat(chat)]
        return await gateway.chat(chat)

    if fails:
        with pytest.raises(RuntimeError if operation == "stream_chat" else ModelGatewayException) as caught:
            await invoke()
        assert (caught.value if operation == "stream_chat" else caught.value.__cause__) is failure
    else:
        await invoke()
    record, = session.added
    assert record.status == ("failed" if fails else "success")
    assert record.call_type == ("embedding" if operation == "embeddings" else operation)
    assert record.input_summary is record.output_summary is record.error_message is None
    assert "WS03_SECRET_" not in repr(record.metadata_json)
    assert record.metadata_json["selection_source"] == "default_pair"
    session.commit.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("reference", ["template", "version", "pair"])
async def test_model_log_prompt_query_checks_tenant_and_template(reference):
    session = IndependentSession()
    tenant, template, version = uuid4(), uuid4(), uuid4()
    session.scalar.return_value = template if reference == "template" else version
    await ModelCallLogService(session_factory=lambda: session).create_log(
        tenant_id=tenant, provider="mock", model_name="test", model_type="llm", call_type="chat",
        status="success", prompt_template_id=template if reference != "version" else None,
        prompt_version_id=version if reference != "template" else None,
    )
    query = session.scalar.await_args.args[0].compile()
    sql = str(query)
    assert "prompt_template.tenant_id =" in sql
    assert tenant in query.params.values()
    if reference != "template":
        assert "prompt_version.tenant_id =" in sql
        assert "prompt_template.id = prompt_version.template_id" in sql
        assert version in query.params.values()
    if reference == "pair":
        assert "prompt_version.template_id =" in sql and template in query.params.values()
    session.commit.assert_awaited_once()
