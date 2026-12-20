import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.core.exceptions import ModelRouteException
from scripts.controlled_llm_probe import ObservedAudit, ProbeError, load_probe_settings, run_probe


APPROVED_ENDPOINT = "https://ws-ywfba51dsg9nwh9w.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"


@pytest.fixture
def settings():
    return Settings(_env_file=None, JWT_SECRET_KEY="synthetic-signing-key", LLM_API_KEY="synthetic-secret",
                    DEFAULT_LLM_PROVIDER="openai_compatible", DEFAULT_LLM_MODEL="test-chat",
                    DEFAULT_EMBEDDING_PROVIDER="openai_compatible", DEFAULT_EMBEDDING_MODEL="test-vector")


@pytest.fixture
def ws03_settings(settings):
    return settings.model_copy(update={
        "llm_base_url": APPROVED_ENDPOINT,
        "default_llm_model": "qwen4-max",
        "default_embedding_model": "text-embedding-v3",
    })


@pytest.mark.parametrize("operations", [[], ["chat", "chat"], ["chat", "stream_chat", "embedding", "chat"]])
def test_invalid_budget_rejected(settings, operations):
    with pytest.raises(ProbeError):
        asyncio.run(run_probe(settings, "openai_compatible", "test-chat", operations))


def test_dry_run_does_not_touch_database_or_network(settings, monkeypatch):
    ready = AsyncMock(side_effect=AssertionError("database"))
    monkeypatch.setattr("httpx.AsyncClient", lambda **_: pytest.fail("network"))
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["chat"], readiness=ready))
    assert result == {"mode": "DRY_RUN", "calls": 0, "operations": ["chat"], "cost": "UNKNOWN"}
    ready.assert_not_awaited()


def test_live_requires_authorization_before_database(settings):
    ready = AsyncMock()
    with pytest.raises(ProbeError, match="LIVE_AUTHORIZATION_REQUIRED"):
        asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["chat"], live=True, readiness=ready))
    ready.assert_not_awaited()


@pytest.mark.parametrize("provider,model,operation", [
    ("mock", "test-chat", "chat"),
    ("openai_compatible", "unknown", "chat"),
    ("openai_compatible", "test-vector", "chat"),
])
def test_router_rejects_wrong_target(settings, provider, model, operation):
    with pytest.raises(ModelRouteException):
        asyncio.run(run_probe(settings, provider, model, [operation]))


def test_database_failure_precedes_model_request(settings, monkeypatch):
    ready = AsyncMock(side_effect=RuntimeError("database unavailable"))
    monkeypatch.setattr("httpx.AsyncClient", lambda **_: pytest.fail("network"))
    with pytest.raises(RuntimeError):
        asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["chat"], live=True,
                              authorized=True, tenant=uuid4(), readiness=ready))


def test_success_and_audit_failure_are_distinguished(settings, monkeypatch, caplog):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    request = AsyncMock(return_value=SimpleNamespace(json=lambda: {
        "choices": [{"message": {"content": "private output"}}], "usage": {"total_tokens": 3},
    }))
    monkeypatch.setattr(OpenAICompatibleProvider, "_request_with_retry", request)
    for failed in (False, True):
        log = SimpleNamespace(create_log=AsyncMock(side_effect=RuntimeError("secret") if failed else None))
        result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["chat"], live=True,
                                      authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                      audit_check=AsyncMock(return_value=True), audit_service=log))
        assert result["calls"] == 1
        assert result["results"][0]["status"] == ("FAILED" if failed else "SUCCESS")
        assert result["results"][0]["cost"] == "UNKNOWN"
        assert "private output" not in str(result) + caplog.text
        assert "synthetic-secret" not in str(result) + caplog.text


def test_observed_audit_marks_failure():
    audit = ObservedAudit(SimpleNamespace(create_log=AsyncMock(side_effect=RuntimeError())))
    with pytest.raises(RuntimeError):
        asyncio.run(audit.create_log(status="success", request_id="test"))
    assert audit.failed and not audit.success


@pytest.mark.parametrize("status", [401, 429, 503])
def test_http_errors_are_safe_and_not_retried(settings, monkeypatch, caplog, status):
    import httpx

    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(status, json={"error": {"message": "secret-response"}})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    log = SimpleNamespace(create_log=AsyncMock())
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_check=AsyncMock(return_value=True), audit_service=log))
    assert len(seen) == 1 and result["calls"] == 1
    assert result["results"][0]["status"] == "FAILED"
    assert "secret-response" not in str(result) + caplog.text
    assert "synthetic-secret" not in str(result) + caplog.text
    assert result["results"][0]["usage_source"] == "UNKNOWN"


def test_timeout_is_not_retried(settings, monkeypatch):
    import httpx

    seen = []
    def handler(request):
        seen.append(request)
        raise httpx.ReadTimeout("sensitive timeout", request=request)

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_service=SimpleNamespace(create_log=AsyncMock())))
    assert len(seen) == 1
    assert result["results"][0]["error"] == "MODEL_PROVIDER_TIMEOUT"


def test_stream_failure_is_not_replayed_and_audit_failure_is_visible(settings, monkeypatch):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    count = []
    async def stream(self, request, *, target):
        count.append(target)
        yield "private output"
    monkeypatch.setattr(OpenAICompatibleProvider, "stream_chat", stream)
    log = SimpleNamespace(create_log=AsyncMock(side_effect=RuntimeError("sensitive")))
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["stream_chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_check=AsyncMock(return_value=True), audit_service=log))
    assert len(count) == 1
    assert result["results"][0]["status"] == "AUDIT_FAILED"
    assert result["results"][0]["usage_source"] == "UNKNOWN"
    assert "private output" not in str(result)


def test_embedding_uses_existing_contract(settings, monkeypatch):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    request = AsyncMock(return_value=SimpleNamespace(json=lambda: {"data": [{"index": 0, "embedding": [0.1]}]}))
    monkeypatch.setattr(OpenAICompatibleProvider, "_request_with_retry", request)
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-vector", ["embedding"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_check=AsyncMock(return_value=True),
                                   audit_service=SimpleNamespace(create_log=AsyncMock())))
    assert result["results"][0]["status"] == "SUCCESS"
    assert result["results"][0]["usage_source"] == "UNKNOWN"


def test_stream_disconnect_does_not_replay(settings, monkeypatch):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    calls = []
    async def broken(self, request, *, target):
        calls.append(target)
        yield "partial"
        raise RuntimeError("disconnect secret")
    monkeypatch.setattr(OpenAICompatibleProvider, "stream_chat", broken)
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["stream_chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_service=SimpleNamespace(create_log=AsyncMock())))
    assert len(calls) == 1 and result["results"][0]["status"] == "FAILED"
    assert "partial" not in str(result) and "disconnect secret" not in str(result)


def test_cli_dry_run_is_isolated_process():
    import os
    import subprocess
    import sys

    keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATHEXT"}
    env = {key: value for key, value in os.environ.items() if key.upper() in keep}
    env.update(APP_ENV="test", JWT_SECRET_KEY="synthetic-signing-key",
               DEFAULT_LLM_PROVIDER="openai_compatible", DEFAULT_LLM_MODEL="test-chat",
               LLM_API_KEY="synthetic-secret")
    process = subprocess.run([sys.executable, "-B", "scripts/controlled_llm_probe.py",
                              "--provider", "openai_compatible", "--model", "test-chat",
                              "--operation", "chat"], env=env, capture_output=True, text=True, timeout=15)
    assert process.returncode == 0
    assert '"mode": "DRY_RUN"' in process.stdout
    assert "synthetic-secret" not in process.stdout + process.stderr


@pytest.mark.parametrize("data,dimension", [
    ([{"index": 1, "embedding": [0.1]}], None),
    ([], None),
    ([{"index": 0, "embedding": []}], None),
    ([{"index": 0, "embedding": [float("nan")]}], None),
    ([{"index": 0, "embedding": [0.1]}], 3),
])
def test_embedding_invalid_wire_data_is_rejected(settings, monkeypatch, data, dimension):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    request = AsyncMock(return_value=SimpleNamespace(json=lambda: {"data": data}))
    monkeypatch.setattr(OpenAICompatibleProvider, "_request_with_retry", request)
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-vector", ["embedding"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_service=SimpleNamespace(create_log=AsyncMock()),
                                   embedding_dimension=dimension))
    assert request.await_count == 1
    assert result["results"][0]["status"] == "FAILED"


@pytest.mark.parametrize("outcome", [False, RuntimeError("sensitive")])
def test_missing_or_failed_audit_confirmation_is_not_success(settings, monkeypatch, outcome):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    monkeypatch.setattr(OpenAICompatibleProvider, "_request_with_retry", AsyncMock(return_value=SimpleNamespace(
        json=lambda: {"choices": [{"message": {"content": "sensitive-output"}}]},
    )))
    check = AsyncMock(side_effect=outcome if isinstance(outcome, Exception) else None,
                      return_value=False)
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_check=check, audit_service=SimpleNamespace(create_log=AsyncMock())))
    assert result["results"][0]["status"] == "AUDIT_FAILED"
    assert "sensitive" not in str(result)


def test_authentication_tenant_mismatch_precedes_audit_and_upstream(monkeypatch):
    from scripts.controlled_llm_probe import verify_database
    import app.db.session as db
    import app.core.auth_dependencies as auth

    tenant = uuid4()
    class Session:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_):
            pass
    audit = AsyncMock()
    monkeypatch.setattr(db, "case_identity", object())
    monkeypatch.setattr(db, "AsyncSessionLocal", Session)
    monkeypatch.setattr(db, "AuditSessionLocal", audit)
    monkeypatch.setenv("WS03_PROBE_ACCESS_TOKEN", "synthetic-token")
    monkeypatch.setattr(auth, "_load_user_from_credentials", AsyncMock(return_value=SimpleNamespace(tenant_id=uuid4())))
    with pytest.raises(ProbeError, match="TENANT_MISMATCH"):
        asyncio.run(verify_database(tenant))
    audit.assert_not_called()


def test_three_operations_complete_once_each(settings, monkeypatch):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    settings = settings.model_copy(update={"default_llm_model": "common", "default_embedding_model": "common"})
    sent = []
    async def send(self, *, method, url, json_body):
        sent.append((url, self.max_retries, self.timeout_seconds))
        if url.endswith("/embeddings"):
            body = {"data": [{"index": 0, "embedding": [0.25]}]}
        else:
            body = {"choices": [{"message": {"content": "sensitive-output"}}]}
        return SimpleNamespace(json=lambda: body)
    async def stream(self, request, *, target):
        sent.append(("stream", self.max_retries, self.timeout_seconds))
        yield "sensitive-output"
    monkeypatch.setattr(OpenAICompatibleProvider, "_request_with_retry", send)
    monkeypatch.setattr(OpenAICompatibleProvider, "stream_chat", stream)
    log = SimpleNamespace(create_log=AsyncMock())
    result = asyncio.run(run_probe(settings, "openai_compatible", "common",
                                   ["chat", "stream_chat", "embedding"], live=True, authorized=True,
                                   tenant=uuid4(), readiness=AsyncMock(), audit_check=AsyncMock(return_value=True),
                                   audit_service=log, embedding_dimension=1))
    assert result["calls"] == 3 and all(item["status"] == "SUCCESS" for item in result["results"])
    assert len(sent) == 3 and all(retries == 0 and timeout == 30 for _, retries, timeout in sent)
    assert len({item["request_id"] for item in result["results"]}) == 3
    assert "sensitive-output" not in str(result)


@pytest.mark.parametrize("usage,expected", [
    ({"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}, (7, 2, 9)),
    (None, (None, None, None)),
    ({"prompt_tokens": "7", "total_tokens": 9}, (None, None, None)),
    ({"prompt_tokens": True}, (None, None, None)),
    ({}, (None, None, None)),
    ({"prompt_tokens": 0}, (0, None, None)),
])
def test_stream_usage_only_chunk_reaches_audit_and_probe(settings, monkeypatch, usage, expected):
    import httpx
    import json

    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        chunks = ['data: {"choices":[{"delta":{"content":"private"}}]}\n\n']
        if usage is not None:
            chunks.append('data: ' + json.dumps({"choices": [], "usage": usage}) + '\n\n')
        chunks.append('data: [DONE]\n\n')
        return httpx.Response(200, text=''.join(chunks))

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    stored = {}
    async def write(**values):
        stored.update(values)
    async def check(*_):
        return {key: stored.get(key) for key in ("input_tokens", "output_tokens", "total_tokens")}
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["stream_chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_check=check, audit_service=SimpleNamespace(create_log=write)))
    assert len(requests) == 1 and requests[0]["stream_options"] == {"include_usage": True}
    assert tuple(stored.get(key) for key in ("input_tokens", "output_tokens", "total_tokens")) == expected
    report = result["results"][0]
    assert report["status"] == "SUCCESS"
    assert report["stream_nonempty_chunks"] == 1
    assert report["usage_source"] == ("PROVIDER_REPORTED" if any(v is not None for v in expected) else "UNKNOWN")
    assert "private" not in str(result)


@pytest.mark.parametrize("payload,expected", [
    ('data: [DONE]\n\n', 'EMPTY_STREAM'),
    ('data: {"choices":[{"delta":{"content":"sensitive-marker"}}]}\n\n', 'FAILED'),
])
def test_stream_requires_nonempty_content_and_done(settings, monkeypatch, payload, expected):
    import httpx

    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, text=payload)
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    log = AsyncMock()
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["stream_chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_check=AsyncMock(return_value=True),
                                   audit_service=SimpleNamespace(create_log=log)))
    assert len(calls) == 1
    assert result["results"][0]["status"] == expected
    assert "sensitive-marker" not in str(result)
    if expected == 'FAILED':
        assert result["results"][0]["error"] == 'MODEL_PROVIDER_STREAM_INCOMPLETE'
        assert log.await_args.kwargs['status'] == 'failed'


def test_stream_disconnect_after_usage_does_not_record_usage(settings, monkeypatch):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider
    from app.llm.schemas import StreamUsageReport

    async def broken(self, request, *, target):
        yield StreamUsageReport(7, 2, 9)
        yield "partial"
        raise RuntimeError("disconnect")
    monkeypatch.setattr(OpenAICompatibleProvider, "stream_chat", broken)
    log = AsyncMock()
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["stream_chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_service=SimpleNamespace(create_log=log)))
    assert result["results"][0]["status"] == "FAILED"
    assert all(log.await_args.kwargs.get(key) is None for key in ("input_tokens", "output_tokens", "total_tokens"))


def test_stream_usage_is_written_to_model_call_log(settings, monkeypatch):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider
    from app.llm.schemas import StreamUsageReport
    from app.services.model_call_log_service import ModelCallLogService
    from test_model_transaction_unit import IndependentSession

    async def stream(self, request, *, target):
        yield "text"
        yield StreamUsageReport(4, 1, 5)
    monkeypatch.setattr(OpenAICompatibleProvider, "stream_chat", stream)
    session = IndependentSession()
    async def check(*_):
        row, = session.added
        return dict(input_tokens=row.input_tokens, output_tokens=row.output_tokens, total_tokens=row.total_tokens)
    result = asyncio.run(run_probe(settings, "openai_compatible", "test-chat", ["stream_chat"],
                                   live=True, authorized=True, tenant=uuid4(), readiness=AsyncMock(),
                                   audit_check=check, audit_service=ModelCallLogService(session_factory=lambda: session)))
    row, = session.added
    assert (row.input_tokens, row.output_tokens, row.total_tokens) == (4, 1, 5)
    session.commit.assert_awaited_once()
    assert result["results"][0]["usage_source"] == "PROVIDER_REPORTED"
    assert result["results"][0]["usage"]["total_tokens"] == 5


@pytest.mark.parametrize("audit_fault,expected", [
    (None, ["SUCCESS", "SUCCESS", "SUCCESS"]),
    ("usage_mismatch", ["AUDIT_USAGE_MISMATCH"]),
    ("no_usage", ["PROVIDER_USAGE_INVALID"]),
    ("provider_error", ["FAILED"]),
    ("empty_chat", ["EMPTY_CHAT"]),
])
def test_ws03_fixed_profile(monkeypatch, caplog, audit_fault, expected):
    import json

    import httpx

    seen = []
    stored = {}
    usage = {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
    for name, value in {
        "LLM_BASE_URL": APPROVED_ENDPOINT,
        "DASHSCOPE_API_KEY": "synthetic-secret",
        "DEFAULT_LLM_PROVIDER": "openai_compatible",
        "DEFAULT_LLM_MODEL": "qwen4-max",
        "DEFAULT_EMBEDDING_PROVIDER": "openai_compatible",
        "DEFAULT_EMBEDDING_MODEL": "text-embedding-v3",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    def handler(request):
        payload = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer synthetic-secret"
        assert request.url.host == "ws-ywfba51dsg9nwh9w.cn-beijing.maas.aliyuncs.com"
        seen.append((request.url.path, payload))
        if audit_fault == "provider_error":
            return httpx.Response(429, json={"error": {"message": "private-response synthetic-secret"}})
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={
                "data": [{"index": 0, "embedding": [0.25] * 1024}],
                "usage": {"prompt_tokens": 5, "total_tokens": 5},
            })
        if payload.get("stream"):
            return httpx.Response(200, text=(
                'data: {"choices":[{"delta":{"content":"private-response"}}]}\n\n'
                f'data: {json.dumps({"choices": [], "usage": usage})}\n\n'
                'data: [DONE]\n\n'
            ))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": " " if audit_fault == "empty_chat" else "private-response"}}],
            "usage": {} if audit_fault == "no_usage" else usage,
        })

    async def write(**values):
        stored[values["request_id"]] = {key: values.get(key) for key in (
            "input_tokens", "output_tokens", "total_tokens",
        )}

    async def read(request_id, *_, expected_status="success"):
        assert expected_status == ("failed" if audit_fault == "provider_error" else "success")
        row = dict(stored[request_id])
        if audit_fault == "usage_mismatch":
            row["total_tokens"] = 8
        return row

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    tenant = uuid4()
    readiness = AsyncMock()
    result = asyncio.run(run_probe(
        load_probe_settings(ws03_live=True), None, None, None,
        live=True, authorized=True, tenant=tenant, readiness=readiness, audit_check=read,
        audit_service=SimpleNamespace(create_log=write), ws03_real_01=True,
    ))
    readiness.assert_awaited_once_with(tenant)
    assert result["calls"] == len(seen) == len(expected)
    assert [row["status"] for row in result["results"]] == expected
    assert seen[0][1]["model"] == "qwen4-max"
    if audit_fault == "provider_error":
        assert result["results"][0]["error"] == "MODEL_PROVIDER_HTTP_ERROR"
        assert result["results"][0]["failure_audit_verified"] is True
    if audit_fault is None:
        assert result["results"][0]["chat_nonempty"] is True
        assert [row["usage"]["total_tokens"] for row in result["results"]] == [7, 7, 5]
        assert result["results"][1]["stream_nonempty_chunks"] == 1
        assert result["results"][2]["returned_dimension"] == 1024
        assert seen[1][1]["model"] == "qwen4-max"
        assert seen[1][1]["stream_options"] == {"include_usage": True}
        assert seen[2] == ("/compatible-mode/v1/embeddings", {
            "model": "text-embedding-v3", "input": ["synthetic probe"], "dimensions": 1024,
        })
    assert "private-response" not in str(result) + caplog.text
    assert "synthetic-secret" not in str(result) + caplog.text


def test_ws03_fixed_profile_missing_key_refuses_before_database(ws03_settings):
    ready = AsyncMock()
    with pytest.raises(ProbeError, match="LLM_API_KEY_REQUIRED"):
        asyncio.run(run_probe(ws03_settings.model_copy(update={"llm_api_key": ""}), None, None, None,
                              live=True, authorized=True, tenant=uuid4(), readiness=ready,
                              ws03_real_01=True))
    ready.assert_not_awaited()


@pytest.mark.parametrize("ws03_live,canonical,expected", [
    (True, None, "synthetic-dashscope"),
    (True, "synthetic-canonical", "synthetic-canonical"),
    (True, "", ""),
    (False, None, ""),
])
def test_dashscope_mapping_is_scoped_and_preserves_canonical_key(monkeypatch, ws03_live, canonical, expected):
    from app.llm.providers.openai_compatible import OpenAICompatibleProvider

    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic-dashscope")
    if canonical is None:
        monkeypatch.delenv("LLM_API_KEY", raising=False)
    else:
        monkeypatch.setenv("LLM_API_KEY", canonical)
    settings = load_probe_settings(ws03_live=ws03_live)
    assert OpenAICompatibleProvider(settings).api_key == expected
    assert "LLM_API_KEY" not in settings.model_dump(by_alias=True)
    assert "synthetic-dashscope" not in settings.model_dump_json()


@pytest.mark.parametrize("override,error", [
    ({"llm_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"}, "WS03_ENDPOINT_MISMATCH"),
    ({"llm_base_url": APPROVED_ENDPOINT + "/unapproved"}, "WS03_ENDPOINT_MISMATCH"),
    ({"default_llm_model": "qwen-turbo"}, "WS03_UPSTREAM_MODEL_MISMATCH"),
    ({"default_embedding_model": "other-embedding"}, "WS03_UPSTREAM_MODEL_MISMATCH"),
])
def test_ws03_rejects_runtime_configuration_drift(ws03_settings, override, error):
    ready = AsyncMock()
    with pytest.raises(ProbeError, match=error):
        asyncio.run(run_probe(ws03_settings.model_copy(update=override), None, None, None,
                              live=True, authorized=True, tenant=uuid4(), readiness=ready,
                              ws03_real_01=True))
    ready.assert_not_awaited()


@pytest.mark.parametrize("found", [None, uuid4()])
def test_ws03_audit_readiness_reads_back_after_rollback(monkeypatch, found):
    from app.core import auth_dependencies
    from app.db import session as db
    from scripts.controlled_llm_probe import verify_database

    tenant = uuid4()
    writes, reads = AsyncMock(), AsyncMock()
    writes.__aenter__.return_value = writes
    writes.add = lambda row: assert_readiness_row(row, tenant)
    reads.__aenter__.return_value = reads
    reads.scalar.return_value = found
    monkeypatch.setattr(db, "case_identity", object())
    monkeypatch.setattr(db, "AsyncSessionLocal", lambda: AsyncMock())
    monkeypatch.setattr(db, "AuditSessionLocal", lambda: next(sessions))
    monkeypatch.setattr(auth_dependencies, "_load_user_from_credentials",
                        AsyncMock(return_value=SimpleNamespace(tenant_id=tenant)))
    monkeypatch.setenv("WS03_PROBE_ACCESS_TOKEN", "synthetic-token")
    sessions = iter((writes, reads))
    if found is None:
        asyncio.run(verify_database(tenant))
    else:
        with pytest.raises(ProbeError, match="AUDIT_READINESS_ROLLBACK_FAILED"):
            asyncio.run(verify_database(tenant))
    writes.flush.assert_awaited_once()
    writes.rollback.assert_awaited_once()
    reads.scalar.assert_awaited_once()


def assert_readiness_row(row, tenant):
    assert row.tenant_id == tenant
    assert row.request_id.startswith("ws03-readiness-")


def test_ws03_case_readiness_cli_has_no_provider_dependency(monkeypatch, capsys):
    import sys

    from scripts import controlled_llm_probe

    tenant = uuid4()
    monkeypatch.setattr(sys, "argv", ["controlled_llm_probe.py", "--ws03-real-01", "--case-readiness",
                                     "--tenant-id", str(tenant)])
    monkeypatch.setenv("WS03_PROBE_ACCESS_TOKEN", "synthetic-token")
    monkeypatch.setenv("LLM_API_KEY", "")
    ready = AsyncMock()
    monkeypatch.setattr(controlled_llm_probe, "verify_database", ready)
    monkeypatch.setattr(controlled_llm_probe, "build_default_provider_router",
                        lambda *_: pytest.fail("Provider routing must not run"))
    prior = controlled_llm_probe.logging.root.manager.disable
    try:
        assert controlled_llm_probe.main() == 0
    finally:
        controlled_llm_probe.logging.disable(prior)
    ready.assert_awaited_once_with(tenant)
    assert '"calls": 0' in capsys.readouterr().out


@pytest.mark.parametrize("status,expected", [
    ("success", {"input_tokens": 4, "output_tokens": 1, "total_tokens": 5}),
    ("failed", None),
])
def test_ws03_audit_receipt_checks_persisted_identity(monkeypatch, status, expected):
    from app.db import session as db
    from scripts.controlled_llm_probe import verify_audit

    db_session = AsyncMock()
    db_session.__aenter__.return_value = db_session
    row = SimpleNamespace(provider="openai_compatible", model_name="qwen-turbo", call_type="chat",
                          status=status, input_tokens=4, output_tokens=1, total_tokens=5)
    db_session.execute.return_value.one_or_none = lambda: row
    monkeypatch.setattr(db, "AuditSessionLocal", lambda: db_session)
    target = SimpleNamespace(provider_instance_id="openai_compatible", upstream_model_id="qwen-turbo")
    assert asyncio.run(verify_audit("test-request", uuid4(), target, "chat")) == expected

@pytest.mark.parametrize("source", ["LLM_API_KEY", "DASHSCOPE_API_KEY", None])
def test_runtime_check_is_offline_and_redacted(monkeypatch, capsys, source):
    import json
    import sys
    from scripts import controlled_llm_probe as probe

    monkeypatch.setattr(sys, "argv", ["probe", "--ws03-real-01", "--runtime-check"])
    monkeypatch.setattr(probe, "verify_database", lambda *_: pytest.fail("database"))
    monkeypatch.setattr("httpx.AsyncClient", lambda **_: pytest.fail("network"))
    for key in ("LLM_API_KEY", "DASHSCOPE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    if source:
        monkeypatch.setenv(source, "private-synthetic")
    monkeypatch.setenv("DEFAULT_LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("DEFAULT_EMBEDDING_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_BASE_URL", APPROVED_ENDPOINT)
    monkeypatch.setenv("DEFAULT_LLM_MODEL", "qwen4-max")
    monkeypatch.setenv("DEFAULT_EMBEDDING_MODEL", "text-embedding-v3")
    prior = probe.logging.root.manager.disable
    try:
        assert probe.main() == (0 if source else 1)
    finally:
        probe.logging.disable(prior)
    out = capsys.readouterr().out
    assert "private-synthetic" not in out
    result = json.loads(out)
    if source:
        assert result["key_source"] == source
        assert result["adapter_match"] and result["calls"] == 0
    else:
        assert result["error"] == "LLM_API_KEY_REQUIRED"


@pytest.mark.parametrize("field", ["api_key", "base_url"])
def test_runtime_check_rejects_adapter_drift(monkeypatch, ws03_settings, field):
    from scripts import controlled_llm_probe as probe

    router = probe.build_default_provider_router(ws03_settings.model_copy(
        update={"llm_max_retries": 0, "llm_timeout_seconds": 30}))
    _, adapter = router.resolve("chat", None, None)
    monkeypatch.setattr(adapter, field, "synthetic-drift")
    monkeypatch.setattr(probe, "build_default_provider_router", lambda _: router)
    with pytest.raises(ProbeError, match="^WS03_ADAPTER_MISMATCH$"):
        asyncio.run(run_probe(ws03_settings, None, None, None, ws03_real_01=True))
