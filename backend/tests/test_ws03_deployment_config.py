import asyncio
import json
from pathlib import Path
import re
from uuid import UUID

import pytest

from app.core.config import Settings
from app.core.exceptions import ModelRouteException
from app.llm.providers.mock import MockProvider
from app.llm.providers.openai_compatible import OpenAICompatibleProvider
from app.llm.router import build_default_provider_router
from app.llm.schemas import ChatRequest, EmbeddingRequest, LLMMessage


COMPOSE_DEFAULTS = {
    "DEFAULT_LLM_PROVIDER": "mock",
    "DEFAULT_LLM_MODEL": "mock-chat-model",
    "DEFAULT_EMBEDDING_PROVIDER": "mock",
    "DEFAULT_EMBEDDING_MODEL": "mock-embedding-model",
    "LLM_ADDITIONAL_MODELS": "[]",
    "LLM_PROVIDER_DEFAULT_MODELS": "null",
    "LLM_DISABLED_OPERATIONS": "[]",
}
TENANT = UUID(int=1)


@pytest.fixture
def load_settings(monkeypatch):
    defaults = COMPOSE_DEFAULTS | {
        "APP_ENV": "test",
        "AUTH_ENABLED": "true",
        "JWT_SECRET_KEY": "ws03-deploy-unit-signing-key",
        "LLM_API_KEY": "",
        "LLM_REGISTRY_VERSION": "v1",
        "LLM_DISABLED_PROVIDERS": "[]",
        "LLM_DISABLED_MODELS": "{}",
    }

    def load(**overrides):
        for key, value in (defaults | overrides).items():
            monkeypatch.setenv(key, value)
        return Settings(_env_file=None)

    return load


def test_compose_backend_declares_environment_and_mock_defaults(load_settings):
    compose = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    backend_environment = compose.read_text(encoding="utf-8").split("\n    environment:\n", 1)[1]
    backend_environment = re.split(r"\n {2,4}\S", backend_environment, maxsplit=1)[0]
    for key, default in COMPOSE_DEFAULTS.items():
        declaration = '      ' + key + ': "${' + key + ':-' + default + '}"'
        assert declaration in backend_environment.splitlines()
    assert '      LLM_API_KEY: "${LLM_API_KEY:-}"' in backend_environment.splitlines()
    assert ('      LLM_BASE_URL: "${LLM_BASE_URL:-https://dashscope.aliyuncs.com/compatible-mode/v1}"'
            in backend_environment.splitlines())

    settings = load_settings()
    assert settings.llm_additional_models == []
    assert settings.llm_provider_default_models == {}
    assert settings.llm_disabled_operations == []
    router = build_default_provider_router(settings)
    for operation, model in (
        ("chat", "mock-chat-model"), ("stream_chat", "mock-chat-model"),
        ("embedding", "mock-embedding-model"),
    ):
        target, adapter = router.resolve(operation, None, None)
        assert isinstance(adapter, MockProvider)
        assert (target.provider_instance_id, target.upstream_model_id) == ("mock", model)


def test_provider_endpoint_environment_overrides_dotenv_and_legacy_default(monkeypatch, tmp_path):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    options = {"JWT_SECRET_KEY": "ws03-deploy-unit-signing-key"}
    assert Settings(_env_file=None, **options).llm_base_url == (
        "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    env_file = tmp_path / "workspace.env"
    env_file.write_text("LLM_BASE_URL=https://file.example/compatible-mode/v1\n", encoding="utf-8")
    assert Settings(_env_file=env_file, **options).llm_base_url == "https://file.example/compatible-mode/v1"

    endpoint = "https://ws-ywfba51dsg9nwh9w.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    monkeypatch.setenv("LLM_BASE_URL", endpoint)
    settings = Settings(_env_file=env_file, **options)
    assert OpenAICompatibleProvider(settings).base_url == endpoint


def test_compatible_defaults_and_explicit_mock_models_can_coexist(load_settings):
    registrations = [
        {"provider_instance_id": "mock", "internal_model_id": model,
         "upstream_model_id": model, "supported_operations": operations}
        for model, operations in (
            ("mock-chat-model", ["chat", "stream_chat"]),
            ("mock-embedding-model", ["embedding"]),
        )
    ]
    settings = load_settings(
        DEFAULT_LLM_PROVIDER="openai_compatible", DEFAULT_LLM_MODEL="approved-chat",
        DEFAULT_EMBEDDING_PROVIDER="openai_compatible", DEFAULT_EMBEDDING_MODEL="approved-vector",
        LLM_ADDITIONAL_MODELS=json.dumps(registrations),
        LLM_PROVIDER_DEFAULT_MODELS=json.dumps(
            {"mock": {"chat": "mock-chat-model", "embedding": "mock-embedding-model"}},
        ),
    )
    router = build_default_provider_router(settings)
    chat_target, adapter = router.resolve("chat", None, None)
    assert isinstance(adapter, OpenAICompatibleProvider)
    assert (chat_target.provider_instance_id, chat_target.upstream_model_id) == (
        "openai_compatible", "approved-chat",
    )
    assert router.resolve("embedding", None, None)[0].upstream_model_id == "approved-vector"

    mock_chat_target, mock = router.resolve("chat", "mock", "mock-chat-model")
    assert router.resolve("chat", "mock", None)[0].upstream_model_id == mock_chat_target.upstream_model_id
    response = asyncio.run(mock.chat(
        ChatRequest(tenant_id=TENANT, messages=[LLMMessage(role="user", content="hello")]),
        target=mock_chat_target,
    ))
    assert (response.provider, response.model_name, response.content) == ("mock", "mock-chat-model", "[mock] hello")

    mock_embed_target, mock = router.resolve("embedding", "mock", None)
    assert mock_embed_target.selection_source == "provider_default"
    embedding = asyncio.run(mock.embeddings(
        EmbeddingRequest(tenant_id=TENANT, texts=["hello"]), target=mock_embed_target,
    ))
    assert (embedding.provider, embedding.model_name) == ("mock", "mock-embedding-model")
    assert len(embedding.embeddings[0]) == 3

    for provider, model in (("mock", "approved-chat"), (None, "mock-chat-model")):
        with pytest.raises(ModelRouteException) as error:
            router.resolve("chat", provider, model)
        assert error.value.code == "MODEL_NOT_REGISTERED"


def test_disabled_operation_rejects_even_an_explicit_registered_model(load_settings):
    router = build_default_provider_router(load_settings(LLM_DISABLED_OPERATIONS='["stream_chat"]'))
    assert router.resolve("chat", None, None)[0].upstream_model_id == "mock-chat-model"
    with pytest.raises(ModelRouteException) as error:
        router.resolve("stream_chat", "mock", "mock-chat-model")
    assert error.value.code == "MODEL_OPERATION_DISABLED"


@pytest.mark.parametrize("overrides", [
    {"DEFAULT_LLM_PROVIDER": "missing"},
    {"LLM_PROVIDER_DEFAULT_MODELS": '{"openai_compatible":{"chat":"missing"}}'},
    {"LLM_PROVIDER_DEFAULT_MODELS": '{"mock":{"chat":"mock-embedding-model"}}'},
    {
        "LLM_ADDITIONAL_MODELS": '[{"provider_instance_id":"openai_compatible","internal_model_id":"vector-only",'
                                 '"upstream_model_id":"vector-only","supported_operations":["embedding"]}]',
        "LLM_PROVIDER_DEFAULT_MODELS": '{"openai_compatible":{"chat":"vector-only"}}',
    },
    {"LLM_ADDITIONAL_MODELS": '[{"provider_instance_id":"mock","internal_model_id":"mock-chat-model",'
                              '"upstream_model_id":"mock-chat-model","supported_operations":["chat"]}]'},
])
def test_invalid_deployment_defaults_fail_registry_initialization(load_settings, overrides):
    with pytest.raises(ModelRouteException) as error:
        build_default_provider_router(load_settings(**overrides))
    assert error.value.code == "MODEL_ROUTE_CONFIGURATION_ERROR"
