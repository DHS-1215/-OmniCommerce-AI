import logging
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.exceptions import ModelGatewayException
from app.llm.gateway import ModelGateway
from app.llm.router import ModelProviderRouter
from app.llm.schemas import ChatRequest, EmbeddingRequest, LLMMessage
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
    original = ModelGatewayException(code="PROVIDER_FAILED", message="original model failure")

    class Provider:
        provider_name = "fake"

        async def chat(self, request):
            raise original

        async def embeddings(self, request):
            raise original

        async def stream_chat(self, request):
            raise original
            yield "unused"

    provider = Provider()
    router = ModelProviderRouter(providers={"fake": provider},
                                 default_llm_provider_name="fake",
                                 default_embedding_provider_name="fake")
    log = AsyncMock()
    log.create_log.side_effect = RuntimeError("independent log failure")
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
    assert any("RuntimeError" in note for note in original.__notes__)
