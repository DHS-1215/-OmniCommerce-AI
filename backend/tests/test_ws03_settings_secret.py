import asyncio
import json
from uuid import UUID

from fastapi.encoders import jsonable_encoder

from app.core.config import Settings
from app.llm.providers.mock import MockProvider
from app.llm.providers.openai_compatible import OpenAICompatibleProvider
from app.llm.schemas import ChatRequest, LLMMessage, ResolvedTarget


SECRET = "WS03_TEST_SECRET_SENTINEL"


def test_llm_api_key_is_excluded_from_settings_serialization(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    settings = Settings(_env_file=None, JWT_SECRET_KEY="ws03-unit-test-signing-key")

    assert SECRET not in repr(settings)
    assert SECRET not in str(settings)
    for by_alias in (False, True):
        payloads = (
            settings.model_dump(by_alias=by_alias),
            settings.model_dump(mode="json", by_alias=by_alias),
            json.loads(settings.model_dump_json(by_alias=by_alias)),
            jsonable_encoder(settings, by_alias=by_alias),
        )
        for payload in payloads:
            assert "llm_api_key" not in payload
            assert "LLM_API_KEY" not in payload
            assert SECRET not in json.dumps(payload, default=str)
            assert payload["APP_NAME" if by_alias else "app_name"] == settings.app_name
    assert settings.model_dump(include={"llm_api_key"}) == {}
    assert json.loads(settings.model_dump_json(include={"llm_api_key"})) == {}


def test_openai_compatible_provider_still_reads_raw_environment_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    settings = Settings(_env_file=None, JWT_SECRET_KEY="ws03-unit-test-signing-key")
    provider = OpenAICompatibleProvider(settings)

    assert settings.llm_api_key == SECRET
    assert provider.api_key == SECRET
    assert provider._headers()["Authorization"] == f"Bearer {SECRET}"


def test_mock_chat_still_works_without_api_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "")
    settings = Settings(_env_file=None, JWT_SECRET_KEY="ws03-unit-test-signing-key")
    request = ChatRequest(
        tenant_id=UUID(int=1), messages=[LLMMessage(role="user", content="hello")],
    )
    target = ResolvedTarget("mock", "mock", "mock-chat-model", "mock-chat-model",
                            "chat", "v1", "v1", "explicit_pair")

    assert settings.llm_api_key == ""
    response = asyncio.run(MockProvider().chat(request, target=target))
    assert response.provider == "mock"
    assert response.content == "[mock] hello"
