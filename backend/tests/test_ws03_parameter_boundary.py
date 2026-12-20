from dataclasses import FrozenInstanceError, replace
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.llm.router import ModelProviderRouter, ProviderRegistration, build_default_provider_router
from app.llm.schemas import ModelRegistration, ResolvedTarget

from app.core.config import Settings
from app.core.exceptions import ModelGatewayException, ModelRouteException, ValidationException
from app.llm.base import validate_extra_body
from app.llm.providers.openai_compatible import OpenAICompatibleProvider
from app.llm.gateway import ModelGateway
from app.llm.schemas import ChatRequest, EmbeddingRequest, LLMMessage


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize("field", [
    "model", "messages", "input", "stream", "temperature", "max_tokens",
    "tools", "tool_choice", "response_format", "usage", "stream_options", "unknown",
])
def test_extensions_are_rejected_even_when_value_is_empty(field):
    with pytest.raises(ValidationException):
        validate_extra_body({field: None})


@pytest.mark.parametrize("value", [None, {}])
def test_empty_extensions_are_accepted(value):
    validate_extra_body(value)


@pytest.mark.parametrize("value", [[], "invalid", 0, False])
def test_invalid_extension_types_are_rejected(value):
    with pytest.raises(ValidationException):
        validate_extra_body(value)


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["chat", "embeddings", "stream_chat"])
async def test_provider_rejects_before_http(operation, monkeypatch):
    settings = SimpleNamespace(llm_base_url="https://example.invalid", llm_api_key="",
                               llm_timeout_seconds=1, llm_max_retries=0,
                               default_llm_model="chat", default_embedding_model="embedding")
    provider = OpenAICompatibleProvider(settings=settings)
    def unexpected(*args, **kwargs):
        raise AssertionError("HTTP must not be used")
    monkeypatch.setattr("app.llm.providers.openai_compatible.httpx.AsyncClient", unexpected)
    if operation == "embeddings":
        request = EmbeddingRequest(tenant_id=uuid4(), texts=["text"], extra_body={"input": []})
    else:
        request = ChatRequest(tenant_id=uuid4(), messages=[LLMMessage(role="user", content="text")],
                              extra_body={"model": "other"})
    target = ResolvedTarget("test", "openai_compatible", "model", "model",
                            "embedding" if operation == "embeddings" else operation, "v1", "v1", "explicit_pair")
    with pytest.raises(ValidationException):
        if operation == "stream_chat":
            async for _ in provider.stream_chat(request, target=target):
                pass
        else:
            await getattr(provider, operation)(request, target=target)


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["chat", "embeddings", "stream_chat"])
async def test_gateway_rejects_before_routing_or_log(operation):
    class NeverUsed:
        def __getattr__(self, name):
            raise AssertionError(f"Unexpected access: {name}")

    gateway = ModelGateway(provider_router=NeverUsed(), log_service=NeverUsed())
    if operation == "embeddings":
        request = EmbeddingRequest(tenant_id=uuid4(), texts=["text"], extra_body={"input": []})
    else:
        request = ChatRequest(tenant_id=uuid4(), messages=[LLMMessage(role="user", content="text")],
                              extra_body={"model": "other"})
    with pytest.raises(ValidationException):
        if operation == "stream_chat":
            async for _ in gateway.stream_chat(request):
                pass
        else:
            await getattr(gateway, operation)(request)


@pytest.fixture
def aliases():
    provider = OpenAICompatibleProvider(settings=SimpleNamespace(
        llm_base_url="https://example.invalid", llm_api_key="",
        llm_timeout_seconds=1, llm_max_retries=0,
    ))
    providers = [
        ProviderRegistration("primary", "openai_compatible", "v1", provider),
        ProviderRegistration("disabled", "mock", "v1", provider, enabled=False),
    ]
    models = [
        ModelRegistration("primary", "alias", "wire-model", frozenset({"chat", "stream_chat"})),
        ModelRegistration("primary", "embed-default", "embed-wire", frozenset({"embedding"})),
        ModelRegistration("primary", "disabled", "other", frozenset({"chat"}), enabled=False),
    ]
    return providers, models, {"chat": "primary", "stream_chat": "primary", "embedding": "primary"}, {
        ("primary", "chat"): "alias", ("primary", "stream_chat"): "alias", ("primary", "embedding"): "embed-default",
    }


@pytest.mark.parametrize("provider,model,source", [
    ("primary", "alias", "explicit_pair"), ("primary", None, "provider_default"),
    (None, "alias", "default_provider"), (None, None, "default_pair"),
])
def test_resolves_once_to_immutable_target(aliases, provider, model, source):
    target, _ = ModelProviderRouter(*aliases).resolve("chat", provider, model)
    assert target.selection_source == source
    assert (target.provider_instance_id, target.internal_model_id, target.upstream_model_id) == (
        "primary", "alias", "wire-model",
    )
    with pytest.raises(FrozenInstanceError):
        target.upstream_model_id = "other"


@pytest.mark.parametrize("operation,provider,model,code,status", [
    ("chat", "missing", "alias", "MODEL_PROVIDER_NOT_FOUND", 422),
    ("chat", "disabled", "alias", "MODEL_PROVIDER_DISABLED", 422),
    ("chat", "primary", "missing", "MODEL_NOT_REGISTERED", 422),
    ("chat", "primary", "disabled", "MODEL_DISABLED", 422),
    ("embedding", "primary", "alias", "MODEL_CAPABILITY_UNSUPPORTED", 422),
])
def test_route_rejections(aliases, operation, provider, model, code, status):
    with pytest.raises(ModelRouteException) as err:
        ModelProviderRouter(*aliases).resolve(operation, provider, model)
    assert (err.value.code, err.value.status_code) == (code, status)


@pytest.mark.parametrize("invalid", ["version", "protocol", "provider", "model", "reference", "policy", "length"])
def test_invalid_registry(aliases, invalid):
    providers, models, default_providers, defaults = aliases
    if invalid == "provider":
        providers.append(providers[0])
    if invalid == "model":
        models.append(models[0])
    if invalid == "protocol":
        providers[0] = replace(providers[0], protocol_version="v2")
    if invalid == "reference":
        models[0] = replace(models[0], provider_instance_id="typo")
    if invalid == "policy":
        models[0] = replace(models[0], parameter_policy_version="v2")
    if invalid == "length":
        models[0] = replace(models[0], upstream_model_id="x" * 129)
    with pytest.raises(ModelRouteException) as err:
        ModelProviderRouter(providers, models, default_providers, defaults,
                            version="v2" if invalid == "version" else "v1")
    assert err.value.status_code == 503


def test_configured_default_combinations_are_preserved():
    settings = Settings(_env_file=None, DEFAULT_LLM_PROVIDER="openai_compatible",
                        DEFAULT_LLM_MODEL="configured-chat", DEFAULT_EMBEDDING_PROVIDER="mock",
                        DEFAULT_EMBEDDING_MODEL="configured-vector")
    router = build_default_provider_router(settings)
    for operation, default_provider, model in (
        ("chat", "openai_compatible", "configured-chat"),
        ("stream_chat", "openai_compatible", "configured-chat"),
        ("embedding", "mock", "configured-vector"),
    ):
        target, _ = router.resolve(operation, None, None)
        assert (target.provider_instance_id, target.upstream_model_id) == (default_provider, model)
        other = "mock" if default_provider == "openai_compatible" else "openai_compatible"
        with pytest.raises(ModelRouteException):
            router.resolve(operation, other, None)
        with pytest.raises(ModelRouteException):
            router.resolve(operation, other, model)


@pytest.mark.anyio
@pytest.mark.parametrize("log_failure", [False, True])
async def test_wire_and_log_share_resolved_target(aliases, monkeypatch, log_failure):
    router = ModelProviderRouter(*aliases)
    resolve = router.resolve
    resolved = []

    def capture(*args):
        pair = resolve(*args)
        resolved.append(pair[0])
        return pair

    monkeypatch.setattr(router, "resolve", capture)
    upstream = AsyncMock(return_value=SimpleNamespace(json=lambda: {
        "id": "response", "model": "provider-revision", "choices": [{"message": {"content": "ok"}}],
    }))
    monkeypatch.setattr(aliases[0][0].adapter, "_request_with_retry", upstream)
    log = AsyncMock(side_effect=[RuntimeError("audit unavailable"), None] if log_failure else None)
    gateway = ModelGateway(router, SimpleNamespace(create_log=log))
    request = ChatRequest(tenant_id=uuid4(), model="alias", messages=[LLMMessage(role="user", content="text")])
    if log_failure:
        with pytest.raises(ModelGatewayException) as err:
            await gateway.chat(request)
        assert err.value.code == "MODEL_CALL_FAILED"
        assert log.await_count == 2
    else:
        result = await gateway.chat(request)
        assert result.model_name == "wire-model"
    assert len(resolved) == 1
    payload = upstream.await_args.kwargs["json_body"]
    record = log.await_args_list[0].kwargs
    assert payload["model"] == resolved[0].upstream_model_id == record["model_name"]
    assert record["metadata_json"]["requested_model"] == record["metadata_json"]["internal_model_id"] == "alias"
    assert record["metadata_json"]["provider_reported_model"] == "provider-revision"


@pytest.fixture
def llm_api():
    from app.api.v1 import llm
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.core.exceptions import BaseAppException, base_app_exception_handler
    from app.core.middleware import RequestContextMiddleware
    from app.db.session import get_db_session
    from fastapi import FastAPI

    actor = CurrentUser(uuid4(), uuid4(), "user", "user", uuid4(), "viewer")
    app = FastAPI(exception_handlers={BaseAppException: base_app_exception_handler})
    app.add_middleware(RequestContextMiddleware)
    app.include_router(llm.router)
    app.dependency_overrides[require_current_user] = lambda: actor
    app.dependency_overrides[get_db_session] = lambda: SimpleNamespace(close=AsyncMock())
    return llm, app, actor


@pytest.mark.anyio
@pytest.mark.parametrize("path,field,value,code", [
    pytest.param("/chat/stream", "model", "missing", "MODEL_NOT_REGISTERED", id="sse-unregistered"),
    *[
        pytest.param(path, field, value, code, id=f"{path[1:]}-{field}-{label}")
        for path in ("/chat", "/chat/stream", "/embeddings")
        for field, code in (("provider", "MODEL_PROVIDER_NOT_FOUND"), ("model", "MODEL_NOT_REGISTERED"))
        for label, value in (("empty", ""), ("blank", "  "))
    ],
])
async def test_api_route_rejected_before_upstream(aliases, llm_api, monkeypatch, caplog, path, field, value, code):
    import httpx

    llm, app, actor = llm_api
    upstream = AsyncMock(side_effect=AssertionError("unexpected upstream request"))
    adapter = aliases[0][0].adapter
    for method in ("chat", "stream_chat", "embeddings"):
        monkeypatch.setattr(adapter, method, upstream)
    log = AsyncMock()
    monkeypatch.setattr(llm, "build_model_gateway", lambda **_: ModelGateway(
        ModelProviderRouter(*aliases), SimpleNamespace(create_log=log),
    ))
    with caplog.at_level("INFO"):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            inputs = {"texts": ["text"]} if path == "/embeddings" else {
                "messages": [{"role": "user", "content": "text"}],
            }
            response = await client.post(path, headers={"X-Request-ID": "route-test"},
                                         json={"tenant_id": str(actor.tenant_id), field: value, **inputs})
    assert response.status_code == 422
    assert response.json()["code"] == code
    assert response.headers["X-Request-ID"] == response.json()["request_id"] == "route-test"
    assert "Model request rejected" in caplog.text
    upstream.assert_not_called()
    log.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("operation,path,upstream_path", [
    ("chat", "/chat", "/chat/completions"),
    ("stream_chat", "/chat/stream", "/chat/completions"),
    ("embedding", "/embeddings", "/embeddings"),
])
@pytest.mark.parametrize("has_default", [True, False], ids=["mapped", "missing-default"])
async def test_provider_only_api_uses_operation_default(operation, path, upstream_path, has_default, llm_api, monkeypatch):
    import json

    import httpx

    from app.llm.providers.mock import MockProvider

    llm, app, actor = llm_api
    operations = ("chat", "stream_chat", "embedding")
    adapter = OpenAICompatibleProvider(settings=SimpleNamespace(
        llm_base_url="https://selected.invalid", llm_api_key="synthetic-test-key",
        llm_timeout_seconds=1, llm_max_retries=0,
    ))
    providers = [
        ProviderRegistration("global", "mock", "v1", MockProvider()),
        ProviderRegistration("selected", "openai_compatible", "v1", adapter),
    ]
    models = [ModelRegistration("global", "global-model", "global-wire", frozenset(operations))]
    defaults = {("global", op): "global-model" for op in operations}
    for op in operations:
        model = f"selected-{op}"
        models.append(ModelRegistration("selected", model, f"wire-{op}", frozenset({op})))
        if has_default or op != operation:
            defaults["selected", op] = model

    router = ModelProviderRouter(providers, models, dict.fromkeys(operations, "global"), defaults)
    resolve = Mock(wraps=router.resolve)
    monkeypatch.setattr(router, "resolve", resolve)
    log = AsyncMock()
    gateway = ModelGateway(router, SimpleNamespace(create_log=log))
    monkeypatch.setattr(llm, "build_model_gateway", lambda **_: gateway)

    sent = []

    def upstream(request):
        sent.append((request.method, str(request.url), json.loads(request.content)))
        if operation == "stream_chat":
            return httpx.Response(200, text=(
                'data: {"model":"reported-revision","choices":[{"delta":{"content":"ok"}}]}\n\n'
                'data: [DONE]\n\n'
            ))
        body = {"data": [{"embedding": [0.1]}]} if operation == "embedding" else {
            "choices": [{"message": {"content": "ok"}}],
        }
        return httpx.Response(200, json={"model": "reported-revision", **body})

    http_client = httpx.AsyncClient
    async with http_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: http_client(
            transport=httpx.MockTransport(upstream), **kwargs,
        ))
        inputs = {"texts": ["text"]} if operation == "embedding" else {
            "messages": [{"role": "user", "content": "text"}],
        }
        response = await api.post(path, json={"tenant_id": str(actor.tenant_id), "provider": "selected", **inputs})

    resolve.assert_called_once_with(operation, "selected", None)
    if not has_default:
        assert response.status_code == 503
        assert response.json()["code"] == "MODEL_ROUTE_CONFIGURATION_ERROR"
        assert not sent
        log.assert_not_called()
        return

    assert response.status_code == 200
    if operation == "stream_chat":
        assert 'data: {"content": "ok"}' in response.text and "data: [DONE]" in response.text
    (method, url, payload), = sent
    assert (method, url) == ("POST", f"https://selected.invalid{upstream_path}")
    log.assert_awaited_once()
    record = log.await_args.kwargs
    assert record["provider"] == "selected"
    assert payload["model"] == record["model_name"] == f"wire-{operation}"
    assert record["metadata_json"]["internal_model_id"] == f"selected-{operation}"
    assert record["metadata_json"]["selection_source"] == "provider_default"
    assert record["metadata_json"]["requested_model"] is None
    assert record["metadata_json"]["provider_reported_model"] == "reported-revision"


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["/chat", "/chat/stream", "/embeddings"])
async def test_api_checks_prompt_reference_before_building_gateway(path, llm_api, monkeypatch):
    import httpx

    from app.db.session import get_db_session

    llm, app, actor = llm_api
    session = SimpleNamespace(scalar=AsyncMock(return_value=None))
    app.dependency_overrides[get_db_session] = lambda: session
    build = Mock(side_effect=AssertionError("Gateway must not be built"))
    monkeypatch.setattr(llm, "build_model_gateway", build)
    inputs = {"texts": ["text"]} if path == "/embeddings" else {
        "messages": [{"role": "user", "content": "text"}],
    }
    pair = {"prompt_version_id": str(uuid4()), "prompt_template_id": str(uuid4())}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        mismatch = await api.post(path, json={"tenant_id": str(uuid4()), **pair, **inputs})
        assert mismatch.status_code == 403
        session.scalar.assert_not_awaited()
        invalid = await api.post(path, json={"tenant_id": str(actor.tenant_id), **pair, **inputs})
    assert invalid.status_code == 422
    assert invalid.json()["message"] == "Invalid Prompt reference"
    session.scalar.assert_awaited_once()
    assert actor.tenant_id in session.scalar.await_args.args[0].compile().params.values()
    build.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("config,wire_model,content_error", [
    pytest.param({"model": "alternate", "extra_body": None}, "alternate-wire", None, id="model-null-extension"),
    pytest.param({"model": "alias", "extra_body": {}}, "wire-model", None, id="model-empty-extension"),
    pytest.param({"model": "alias", "extra_body": []}, None, None, id="invalid-extension-type"),
    pytest.param({"model": "alias", "extra_body": {"model": "alias"}}, None, None, id="protected-extension"),
    pytest.param({"model": "alias", "extra_body": {"unknown": True}}, None, None, id="unknown-extension"),
    pytest.param({"model_name": "alternate"}, "wire-model", None, id="model-name-only"),
    *[
        pytest.param({field: value}, "wire-model", code, id=f"{field}-{label}")
        for field, code in (("provider", "MODEL_PROVIDER_NOT_FOUND"), ("model", "MODEL_NOT_REGISTERED"))
        for label, value in (("empty", ""), ("blank", "  "))
    ],
])
async def test_prompt_callers_preserve_routing_and_extension_contract(
    aliases, monkeypatch, config, wire_model, content_error,
):
    from app.rag.answer_generator import RagAnswerGenerator
    from app.services.content_generation_service import ContentGenerationService

    prompt = AsyncMock(return_value=SimpleNamespace(
        model_config_json=config, template_id=uuid4(), version_id=uuid4(), rendered_content="prompt",
    ))
    upstream = AsyncMock(return_value=SimpleNamespace(json=lambda: {
        "choices": [{"message": {"content": "ok"}}],
    }))
    monkeypatch.setattr(aliases[0][0].adapter, "_request_with_retry", upstream)
    aliases[1].append(ModelRegistration("primary", "alternate", "alternate-wire", frozenset({"chat"})))
    log = AsyncMock()
    gateway = ModelGateway(ModelProviderRouter(*aliases), SimpleNamespace(create_log=log))
    rag = RagAnswerGenerator(prompt_service=SimpleNamespace(render_prompt=prompt), model_gateway=gateway)
    service = ContentGenerationService(model_gateway=gateway)
    tenant = uuid4()

    async def rag_call():
        return await rag.generate(None, tenant_id=tenant, question="question", context="context")

    async def content_call():
        return await service._call_model_gateway(
            None, tenant_id=tenant, rendered_prompt="prompt", model_config=config,
            prompt_template_id=None, prompt_version_id=None, request_id="prompt-test",
        )

    if wire_model is None:
        for call in (rag_call, content_call):
            with pytest.raises(ValidationException):
                await call()
        upstream.assert_not_called()
        log.assert_not_called()
        return

    assert (await rag_call()).model_name == wire_model
    if content_error:
        with pytest.raises(ModelRouteException) as error:
            await content_call()
        assert error.value.code == content_error
        expected_models = [wire_model]
    else:
        assert (await content_call()).model_name == wire_model
        expected_models = [wire_model, wire_model]
    assert [call.kwargs["json_body"]["model"] for call in upstream.await_args_list] == expected_models
    assert [call.kwargs["model_name"] for call in log.await_args_list] == expected_models
    if "model_name" in config:
        assert [call.kwargs["metadata_json"]["requested_model"] for call in log.await_args_list] == [None, None]


@pytest.mark.anyio
async def test_embedding_wire_target_matches_audit(aliases, monkeypatch):
    providers, models, defaults, model_defaults = aliases
    models.append(ModelRegistration("primary", "vector", "wire-vector", frozenset({"embedding"})))
    upstream = AsyncMock(return_value=SimpleNamespace(json=lambda: {
        "model": "provider-vector-revision", "data": [{"embedding": [0.1]}],
    }))
    monkeypatch.setattr(providers[0].adapter, "_request_with_retry", upstream)
    log = AsyncMock()
    gateway = ModelGateway(ModelProviderRouter(providers, models, defaults, model_defaults),
                           SimpleNamespace(create_log=log))
    await gateway.embeddings(EmbeddingRequest(tenant_id=uuid4(), provider="primary", model="vector", texts=["text"]))
    assert upstream.await_args.kwargs["json_body"]["model"] == log.await_args.kwargs["model_name"] == "wire-vector"
    assert log.await_args.kwargs["metadata_json"]["provider_reported_model"] == "provider-vector-revision"


@pytest.mark.anyio
async def test_stream_wire_target_matches_audit(aliases, monkeypatch):
    from contextlib import asynccontextmanager

    sent = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        async def aiter_lines(self):
            yield 'data: {"model":"provider-revision","choices":[{"delta":{"content":"ok"}}]}'
            yield 'data: [DONE]'

    @asynccontextmanager
    async def stream(method, url, *, headers, json):
        sent.append(json)
        yield Response()

    @asynccontextmanager
    async def client(**kwargs):
        yield SimpleNamespace(stream=stream)

    monkeypatch.setattr("app.llm.providers.openai_compatible.httpx.AsyncClient", client)
    monkeypatch.setattr(aliases[0][0].adapter, "_headers", lambda: {})
    log = AsyncMock()
    gateway = ModelGateway(ModelProviderRouter(*aliases), SimpleNamespace(create_log=log))
    request = ChatRequest(tenant_id=uuid4(), messages=[LLMMessage(role="user", content="text")])
    assert [chunk async for chunk in gateway.stream_chat(request)] == ["ok"]
    assert sent[0]["model"] == log.await_args.kwargs["model_name"] == "wire-model"
    assert "stream_options" not in sent[0]
    assert log.await_args.kwargs["metadata_json"]["provider_reported_model"] == "provider-revision"



def test_mock_default_is_not_an_implicit_remote_registration():
    settings = Settings(_env_file=None, DEFAULT_LLM_PROVIDER="mock", DEFAULT_LLM_MODEL="mock-chat-model")
    router = build_default_provider_router(settings)
    with pytest.raises(ModelRouteException) as err:
        router.resolve("chat", "openai_compatible", None)
    assert err.value.code == "MODEL_ROUTE_CONFIGURATION_ERROR"
    assert router.resolve("chat", None, None)[0].upstream_model_id == "mock-chat-model"
    explicit_settings = settings.model_copy(update={"llm_additional_models": [
        ModelRegistration("openai_compatible", "mock-chat-model", "mock-chat-model", frozenset({"chat"})),
    ], "llm_provider_default_models": {"openai_compatible": {"chat": "mock-chat-model"}}})
    target, _ = build_default_provider_router(explicit_settings).resolve("chat", "openai_compatible", None)
    assert target.upstream_model_id == "mock-chat-model"


def test_explicit_cross_provider_mapping_and_provider_specific_default():
    settings = Settings(_env_file=None, DEFAULT_LLM_PROVIDER="mock", DEFAULT_LLM_MODEL="mock-chat-model",
                        LLM_ADDITIONAL_MODELS=[ModelRegistration("openai_compatible", "alternate", "wire-alt", frozenset({"chat"}))],
                        LLM_PROVIDER_DEFAULT_MODELS={"openai_compatible": {"chat": "alternate"}})
    router = build_default_provider_router(settings)
    assert router.resolve("chat", "openai_compatible", None)[0].upstream_model_id == "wire-alt"
    assert router.resolve("chat", "openai_compatible", "alternate")[0].upstream_model_id == "wire-alt"
    with pytest.raises(ModelRouteException):
        router.resolve("chat", None, "alternate")
    assert router.resolve("chat", None, None)[0].provider_instance_id == "mock"


@pytest.mark.parametrize("fault", ["provider", "model", "capability", "disabled_provider", "disabled_model", "version"])
def test_invalid_default_route_rejected_during_initialization(aliases, fault):
    providers, models, default_providers, defaults = aliases
    if fault == "provider":
        default_providers["chat"] = "missing"
    elif fault == "model":
        defaults["primary", "chat"] = "missing"
    elif fault == "capability":
        defaults["primary", "chat"] = "embed-default"
    elif fault == "disabled_provider":
        providers[0] = replace(providers[0], enabled=False)
    elif fault == "disabled_model":
        defaults["primary", "chat"] = "disabled"
    with pytest.raises(ModelRouteException) as err:
        ModelProviderRouter(providers, models, default_providers, defaults,
                            version="v2" if fault == "version" else "v1")
    assert err.value.status_code == 503


def test_explicitly_disabled_operation_can_start_but_rejects_calls(aliases):
    providers, models, default_providers, defaults = aliases
    del defaults["primary", "embedding"]
    router = ModelProviderRouter(providers, models, default_providers, defaults, disabled_operations=["embedding"])
    with pytest.raises(ModelRouteException) as err:
        router.resolve("embedding", "primary", "embed-default")
    assert err.value.code == "MODEL_OPERATION_DISABLED"


def test_provider_error_does_not_echo_upstream_secrets():
    response = SimpleNamespace(status_code=401, json=lambda: {"error": {"message": "test-secret"}})
    error = OpenAICompatibleProvider._build_http_exception(response)
    assert "test-secret" not in str(error)
    assert error.data == {"status_code": 401}


@pytest.mark.anyio
@pytest.mark.parametrize("entry", ["gateway", "http"])
async def test_provider_http_failure_keeps_sensitive_body_out_of_response_and_audit(
    aliases, llm_api, monkeypatch, caplog, entry,
):
    from contextlib import asynccontextmanager

    import httpx

    from app.services.model_call_log_service import ModelCallLogService

    marker = f"WS03_SECRET_ERROR_SENTINEL_{uuid4().hex}"
    llm, app, actor = llm_api
    adapter = aliases[0][0].adapter
    adapter.api_key = "synthetic-key"
    client = httpx.AsyncClient
    upstream = Mock(return_value=httpx.Response(401, json={"error": {"message": marker}}))
    transport = httpx.MockTransport(upstream)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(transport=transport, **kwargs))
    audit_session = SimpleNamespace(add=Mock(), flush=AsyncMock(), refresh=AsyncMock(),
                                    commit=AsyncMock(), rollback=AsyncMock())

    @asynccontextmanager
    async def audit_session_factory():
        yield audit_session

    gateway = ModelGateway(ModelProviderRouter(*aliases), ModelCallLogService(session_factory=audit_session_factory))
    with caplog.at_level("INFO"):
        if entry == "gateway":
            with pytest.raises(ModelGatewayException) as error:
                await gateway.chat(ChatRequest(tenant_id=actor.tenant_id, messages=[
                    LLMMessage(role="user", content="text"),
                ]))
            assert error.value.code == "MODEL_PROVIDER_HTTP_ERROR"
            assert error.value.data == {"status_code": 401}
            assert marker not in str(error.value)
        else:
            monkeypatch.setattr(llm, "build_model_gateway", lambda **_: gateway)
            async with client(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                response = await api.post("/chat", headers={"X-Request-ID": "provider-401-test"}, json={
                    "tenant_id": str(actor.tenant_id),
                    "messages": [{"role": "user", "content": "text"}],
                })
            assert response.status_code == 502
            assert response.json() == {
                "success": False, "code": "MODEL_PROVIDER_HTTP_ERROR",
                "message": "Model provider HTTP error: 401",
                "data": {"status_code": 401}, "request_id": "provider-401-test",
            }
            assert marker not in response.text

    upstream.assert_called_once()
    assert upstream.call_args.args[0].url.path == "/chat/completions"
    assert "401 Unauthorized" in caplog.text
    assert marker not in caplog.text
    audit_session.add.assert_called_once()
    audit_session.commit.assert_awaited_once()
    audit_session.rollback.assert_not_awaited()
    record = audit_session.add.call_args.args[0]
    assert (record.status, record.error_code) == ("failed", "MODEL_PROVIDER_HTTP_ERROR")
    assert record.error_message is record.input_summary is record.output_summary is None
    assert all(marker not in str(getattr(record, column.key)) for column in record.__table__.columns)


def test_secret_not_in_settings_or_provider_registration_repr():
    settings = Settings(_env_file=None, LLM_API_KEY="dummy-test-secret")
    router = build_default_provider_router(settings)
    assert "dummy-test-secret" not in repr(settings)
    assert "dummy-test-secret" not in repr(router.providers["openai_compatible"])


@pytest.mark.anyio
async def test_invalid_defaults_reject_application_lifespan(monkeypatch):
    from app import main

    invalid = Settings(_env_file=None, DEFAULT_LLM_PROVIDER="missing")
    monkeypatch.setattr(main, "settings", invalid)
    with pytest.raises(ModelRouteException) as err:
        async with main.lifespan(main.app):
            pytest.fail("invalid default must prevent startup")
    assert err.value.status_code == 503


@pytest.mark.anyio
async def test_invalid_registry_configuration_is_a_request_rejection(monkeypatch, caplog):
    from app.llm.gateway import build_model_gateway

    settings = Settings(_env_file=None, LLM_REGISTRY_VERSION="unknown")
    monkeypatch.setattr("app.llm.router.get_settings", lambda: settings)
    log = AsyncMock()
    gateway = build_model_gateway(SimpleNamespace(create_log=log))
    request = EmbeddingRequest(tenant_id=uuid4(), request_id="bad-registry", texts=["text"])
    with caplog.at_level("INFO"), pytest.raises(ModelRouteException) as err:
        await gateway.embeddings(request)
    assert (err.value.status_code, err.value.code) == (503, "MODEL_ROUTE_CONFIGURATION_ERROR")
    assert "bad-registry" in caplog.text
    log.assert_not_called()
