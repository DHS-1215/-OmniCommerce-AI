import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.exceptions import BaseAppException
from app.core.resource_authorization import AuthorizationContext, _CONTEXT
from app.evaluations.metric_registry import metric_manifest, metric_results
from app.evaluations.metrics import MetricCalculationError
from app.models.evaluation import EvaluationCase, EvaluationCaseExecution, EvaluationDataset, EvaluationDatasetVersion, EvaluationResult, EvaluationRun
from app.models.llm import ModelCallLog
from app.models.prompt import PromptTemplate, PromptVersion
from app.schemas.evaluation import AgentEvaluationRunRequest, EvaluationResultResponse, RagEvaluationRunRequest
from app.schemas.evaluation_run import RunCreate
from app.services.agent_log_transaction import AgentAuditError
from app.services.evaluation_run_service import EvaluationRunService
from app.services.evaluation_service import EvaluationService


@compiles(JSONB, "sqlite")
def _jsonb_as_json(element, compiler, **kwargs):
    return "JSON"


class SQLiteSession:
    def __init__(self, db):
        self.db = db
        self.info = db.info
        self.add = db.add

    @asynccontextmanager
    async def begin(self):
        with self.db.begin():
            yield

    async def scalar(self, statement):
        return self.db.scalar(statement)

    async def scalars(self, statement):
        return self.db.scalars(statement)

    async def execute(self, statement):
        return self.db.execute(statement)

    async def flush(self):
        self.db.flush()

    async def refresh(self, obj):
        self.db.refresh(obj)

    async def commit(self):
        self.db.commit()

    async def rollback(self):
        self.db.rollback()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fixture():
    engine = create_engine(f"sqlite:///file:{uuid4().hex}?mode=memory&cache=shared&uri=true", poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    keeper = engine.connect()
    EvaluationCase.metadata.create_all(keeper, tables=[
        model.__table__ for model in (EvaluationCase, EvaluationDataset, EvaluationDatasetVersion,
                                      EvaluationRun, EvaluationCaseExecution, EvaluationResult,
                                      PromptTemplate, PromptVersion, ModelCallLog)
    ])
    keeper.commit()

    @asynccontextmanager
    async def sessions():
        with Session(engine, expire_on_commit=False) as db:
            yield SQLiteSession(db)

    tenant, other = uuid4(), uuid4()
    caller = SimpleNamespace(info={_CONTEXT: AuthorizationContext(uuid4(), tenant, "admin")})
    with Session(engine, expire_on_commit=False) as db, db.begin():
        cases = [EvaluationCase(
            tenant_id=tenant, case_type="rag", case_no=f"case-{i}", name=f"Case {i}",
            input_json={"question": "original", "nested": {"long": "a" * 1000}},
            expected_output_json={"answer": "expected"}, reference_context_json=[{"doc": "A"}],
            metadata_json={"source": "synthetic"},
        ) for i in range(2)]
        foreign = EvaluationCase(tenant_id=other, case_type="rag", case_no="foreign", name="Foreign", input_json={})
        db.add_all([*cases, foreign])
        db.flush()
        ids, foreign_id = [case.id for case in cases], foreign.id
    evaluation = EvaluationService()
    service = EvaluationRunService(evaluation, session_factory=sessions)
    try:
        yield SimpleNamespace(engine=engine, caller=caller, tenant=tenant, other=other, ids=ids,
                              foreign_id=foreign_id, evaluation=evaluation, service=service)
    finally:
        keeper.close()
        engine.dispose()


async def publish(f):
    dataset = await f.service.create_dataset(f.caller, f.tenant, "Synthetic")
    version = await f.service.create_version(f.caller, f.tenant, dataset.id, f.ids)
    return dataset, version


def run_request(f, version, *, top_k=None):
    return RunCreate(tenant_id=f.tenant, dataset_version_id=version.id,
                     idempotency_key="unique-request", kind="rag", top_k=top_k)


def test_run_statistics_http_uses_only_scoped_persisted_evidence(fixture, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.v1 import evaluations
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.main import app

    f = fixture
    monkeypatch.setattr(evaluations, "_run_service", lambda: f.service)
    active_tenant = f.tenant

    async def authenticated():
        return CurrentUser(uuid4(), uuid4(), "user", "viewer", active_tenant, "viewer")

    async def caller():
        yield SimpleNamespace(info={})

    monkeypatch.setitem(app.dependency_overrides, require_current_user, authenticated)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, caller)

    async def make_run():
        _, version = await publish(f)
        request = run_request(f, version)
        run = await f.service.create_run(f.caller, request)
        other = await f.service.create_run(f.caller, request.model_copy(update={"idempotency_key": "other-run"}))
        return run, other

    with TestClient(app) as client:
        run, other_run = client.portal.call(make_run)
        url = f"/api/v1/evaluations/runs/{run.id}"
        options = {"tenant_id": str(f.tenant), "include_statistics": True}
        ordinary = client.get(url, params={"tenant_id": str(f.tenant)}).json()["data"]
        assert "statistics" not in ordinary
        initial = client.get(url, params=options).json()["data"]["statistics"]
        assert initial["missing_execution_count"] == 2
        assert initial["recorded_call_count"] == 0 and initial["trace_status"] == "UNKNOWN"
        assert "expected_call_count" not in initial
        assert initial["input_tokens"]["known_subtotal"] is None
        assert initial["avg_case_wall_latency_ms"] is None
        assert initial["case_wall_latency_reason"] == "NO_VALID_CASE_WALL_LATENCY_SAMPLES"
        assert all(case["case_execution_id"] is None for case in initial["cases"])

        start = datetime.now(UTC)
        first, second, unrelated = uuid4(), uuid4(), uuid4()
        with Session(f.engine) as db, db.begin():
            db.add_all([
                EvaluationCaseExecution(
                    id=first, tenant_id=f.tenant, run_id=run.id, snapshot_case_id=f.ids[0],
                    started_at=start, finished_at=start + timedelta(milliseconds=20), status="SUCCEEDED",
                ),
                EvaluationCaseExecution(
                    id=second, tenant_id=f.tenant, run_id=run.id, snapshot_case_id=f.ids[1],
                    started_at=start, status="RUNNING",
                ),
                EvaluationCaseExecution(
                    id=unrelated, tenant_id=f.tenant, run_id=other_run.id, snapshot_case_id=f.ids[0],
                    started_at=start, status="RUNNING",
                ),
                EvaluationResult(tenant_id=f.tenant, case_id=f.ids[0], target_type="rag",
                                 status="success", latency_ms=9999),
            ])
            db.flush()
            for execution, operation, status, latency, tokens, amount, currency in [
                (first, "chat", "success", 90, (7, 2, 11), "10", "USD"),
                (first, "embedding", "failed", 70, (3, 0, None), "20", "EUR"),
                (first, "stream_chat", "canceled", 50, (None, None, None), None, None),
                (second, "embedding", "success", None, (0, None, None), None, None),
                (unrelated, "chat", "success", 600, (9000, 9000, 18000), None, None),
            ]:
                db.add(ModelCallLog(
                    tenant_id=f.tenant, case_execution_id=execution, logical_call_id=uuid4(),
                    request_id="shared", provider="mock", model_name="mock",
                    model_type="llm", call_type=operation, status=status, latency_ms=latency,
                    input_tokens=tokens[0], output_tokens=tokens[1], total_tokens=tokens[2],
                    cost_amount=Decimal(amount) if amount else None, currency=currency,
                    input_summary="PRIVATE_PROMPT_MARKER",
                ))
            db.add(ModelCallLog(
                tenant_id=f.other, request_id="shared", provider="mock", model_name="mock",
                model_type="llm", call_type="chat", status="success", input_tokens=5000,
            ))

        reply = client.get(url, params=options)
        assert reply.status_code == 200
        assert "PRIVATE_PROMPT_MARKER" not in reply.text
        data = reply.json()["data"]
        stats = data.pop("statistics")
        assert data == ordinary
        assert stats["execution_count"] == 2 and stats["missing_execution_count"] == 0
        assert stats["running_execution_count"] == 1
        assert [stats[key] for key in ("recorded_call_count", "recorded_success_count",
                                       "recorded_failure_count", "recorded_unknown_count")] == [4, 2, 1, 1]
        for key, subtotal, known, unknown in [
            ("input_tokens", 10, 3, 1), ("output_tokens", 2, 2, 2), ("total_tokens", 11, 1, 3),
        ]:
            assert stats[key] == dict(known_subtotal=subtotal, known_call_count=known,
                                      unknown_call_count=unknown, status="PARTIAL",
                                      reason="NO_EXPECTED_CALL_REGISTRY")
        cases = {case["case_execution_id"]: case for case in stats["cases"]}
        finished, running = cases[str(first)], cases[str(second)]
        assert finished["execution_status"] == "SUCCEEDED"
        assert finished["case_wall_latency_ms"] == 20
        assert running["case_wall_latency_ms"] is None
        assert running["case_wall_latency_reason"] == "EXECUTION_RUNNING"
        assert running["input_tokens"]["known_subtotal"] == 0
        assert running["output_tokens"]["status"] == "UNKNOWN"
        assert running["total_tokens"]["known_subtotal"] is None
        latency_by_operation = {call["call_type"]: call["latency_ms"] for call in finished["recorded_calls"]}
        assert latency_by_operation == {"chat": 90, "embedding": 70, "stream_chat": 50}
        assert running["recorded_calls"][0]["latency_ms"] is None
        assert stats["case_wall_latency_sample_count"] == 1
        assert stats["avg_case_wall_latency_ms"] == 20
        for scope in (stats, finished, running):
            assert scope["trace_status"] == "UNKNOWN"
            assert scope["trace_reason"] == "NO_EXPECTED_CALL_REGISTRY"
            assert scope["cost_status"] == "UNKNOWN"
            assert scope["cost_amount"] is scope["currency"] is None

        with Session(f.engine) as db, db.begin():
            execution = db.get(EvaluationCaseExecution, second)
            execution.status = "FAILED"
            execution.finished_at = start - timedelta(milliseconds=1)
        anomaly = client.get(url, params=options).json()["data"]["statistics"]
        assert anomaly["case_wall_latency_sample_count"] == 1
        invalid_case = next(case for case in anomaly["cases"] if case["case_execution_id"] == str(second))
        assert invalid_case["case_wall_latency_ms"] is None
        assert invalid_case["case_wall_latency_reason"] == "CLOCK_ANOMALY"
        with Session(f.engine) as db, db.begin():
            db.get(EvaluationCaseExecution, second).finished_at = start + timedelta(milliseconds=60)
        completed = client.get(url, params=options).json()["data"]["statistics"]
        assert completed["case_wall_latency_sample_count"] == 2
        assert completed["avg_case_wall_latency_ms"] == 40
        assert client.get(url, params={**options, "tenant_id": str(f.other)}).status_code == 403
        active_tenant = f.other
        assert client.get(url, params={**options, "tenant_id": str(f.other)}).status_code == 404


@pytest.mark.anyio
async def test_case_model_audit_links_survive_result_failure_and_isolate_concurrent_runs(fixture, monkeypatch):
    from app.llm.gateway import ModelGateway
    from app.llm.providers.mock import MockProvider
    from app.llm.schemas import ChatRequest, EmbeddingRequest, LLMMessage
    from app.services import model_call_log_service
    from conftest import model_test_router

    f = fixture
    monkeypatch.setattr(model_call_log_service, "AuditSessionLocal", f.service.session_factory)
    audit = model_call_log_service.ModelCallLogService()
    assert audit.session_factory is f.service.session_factory
    seen_by_task = {}

    class ObservedMock(MockProvider):
        async def chat(self, request, *, target):
            seen_by_task.setdefault(asyncio.current_task(), []).append(request.evaluation_case_execution_id)
            return await super().chat(request, target=target)

        async def embeddings(self, request, *, target):
            seen_by_task.setdefault(asyncio.current_task(), []).append(request.evaluation_case_execution_id)
            return await super().embeddings(request, target=target)

    gateway = ModelGateway(model_test_router(ObservedMock(), "mock"), audit)
    dataset = await f.service.create_dataset(f.caller, f.tenant, "audit")
    version = await f.service.create_version(f.caller, f.tenant, dataset.id, f.ids[:1])
    request = run_request(f, version)
    first = await f.service.create_run(f.caller, request)
    second = await f.service.create_run(f.caller, request.model_copy(update={"idempotency_key": "second"}))
    both_entered = asyncio.Event()
    executions = []
    tenant = f.tenant
    chat = ChatRequest(tenant_id=tenant, request_id="reused", messages=[LLMMessage(role="user", content="test marker")])
    embedding = EmbeddingRequest(tenant_id=tenant, request_id="reused", texts=["test marker"])

    async def evaluate(db, **kwargs):
        # A distinct connection sees the committed execution before either model call.
        with Session(f.engine) as reader:
            rows = reader.scalars(select(EvaluationCaseExecution)).all()
            assert len(rows) == len(executions) + 1
            execution_id = next(row.id for row in rows if row.id not in executions)
            executions.append(execution_id)
        if len(executions) == 2:
            both_entered.set()
        await asyncio.wait_for(both_entered.wait(), timeout=5)
        await gateway.chat(chat)
        await gateway.embeddings(embedding)
        assert seen_by_task[asyncio.current_task()] == [execution_id, execution_id]
        return {"answer": "done"}, {}, 1, None

    f.evaluation.rag_evaluator.run_case = evaluate
    original_create = f.evaluation.repository.create_result

    async def save_result(db, **values):
        result = await original_create(db, **values)
        if values["run_id"] == second.id:
            raise RuntimeError("result write interrupted")
        return result

    monkeypatch.setattr(f.evaluation.repository, "create_result", save_result)
    first_result, second_error = await asyncio.gather(
        f.service.start_run(f.caller, tenant, first.id, "reused"),
        f.service.start_run(f.caller, tenant, second.id, "reused"), return_exceptions=True,
    )
    assert first_result.status == "COMPLETED"
    assert isinstance(second_error, RuntimeError) and str(second_error) == "result write interrupted"
    await gateway.chat(chat)
    with Session(f.engine) as reader:
        rows = {row.run_id: row for row in reader.scalars(select(EvaluationCaseExecution))}
        assert rows[first.id].status == "SUCCEEDED" and rows[first.id].finished_at is not None
        assert rows[second.id].status == "UNKNOWN"
        assert rows[second.id].finished_at is not None
        assert rows[first.id].id != rows[second.id].id
        assert rows[first.id].snapshot_case_id == rows[second.id].snapshot_case_id == f.ids[0]
        result = reader.scalars(select(EvaluationResult)).one()
        assert result.case_execution_id == rows[first.id].id
        logs = reader.scalars(select(ModelCallLog)).all()
        assert len({log.logical_call_id for log in logs}) == len(logs) == 5
        assert None not in {log.logical_call_id for log in logs}
        for execution in rows.values():
            associated = [log for log in logs if log.case_execution_id == execution.id]
            assert {log.call_type for log in associated} == {"chat", "embedding"}
            assert all(log.request_id == "reused" and log.tenant_id == tenant for log in associated)
            assert all(log.input_summary is None and log.output_summary is None for log in associated)
            for log in associated:
                operation = "chat" if log.call_type == "chat" else "embedding"
                target, _ = gateway.provider_router.resolve(operation, None, None)
                assert (log.provider, log.model_name, log.call_type) == (
                    target.provider_instance_id, target.upstream_model_id, target.operation,
                )
                assert all(log.metadata_json[key] == getattr(target, key) for key in (
                    "provider_type", "internal_model_id", "selection_source",
                    "capability_version", "parameter_policy_version",
                ))
                assert log.metadata_json.get("provider_reported_model") is None
        assert sum(log.case_execution_id is None for log in logs) == 1

    for invalid_tenant, invalid_id in ((f.other, executions[1]), (tenant, uuid4())):
        with pytest.raises(ValueError, match="No active Evaluation Case execution for tenant"):
            await audit.create_log(tenant_id=invalid_tenant, provider="mock", model_name="test",
                                   model_type="llm", call_type="chat", status="success",
                                   logical_call_id=uuid4(), case_execution_id=invalid_id)
    with pytest.raises(ValueError, match="requires a logical call ID"):
        await audit.create_log(tenant_id=tenant, provider="mock", model_name="test",
                               model_type="llm", call_type="chat", status="success",
                               case_execution_id=executions[0])
    with Session(f.engine) as reader:
        assert len(reader.scalars(select(ModelCallLog)).all()) == 5
    with Session(f.engine) as db, db.begin():
        historical = ModelCallLog(tenant_id=tenant, provider="mock", model_name="test",
                                  model_type="llm", call_type="chat", status="success")
        db.add(historical)
        db.flush()
        assert historical.case_execution_id is historical.logical_call_id is None


def test_model_call_execution_id_is_not_an_http_field():
    from app.llm.schemas import ChatRequest, EmbeddingRequest

    for model, data in ((ChatRequest, {"messages": [{"role": "user", "content": "test"}]}),
                        (EmbeddingRequest, {"texts": ["test"]})):
        request = model.model_validate({
            **data, "tenant_id": uuid4(), "evaluation_case_execution_id": uuid4(),
            "_evaluation_case_execution_id": uuid4(),
        })
        assert request.evaluation_case_execution_id is None
        assert "evaluation_case_execution_id" not in model.model_json_schema()["properties"]
        assert "evaluation_case_execution_id" not in request.model_dump()


@pytest.mark.anyio
async def test_dataset_snapshots_and_tenant_scope(fixture, monkeypatch):
    f = fixture
    dataset, first = await publish(f)
    assert (await f.service.get_dataset(f.caller, f.tenant, dataset.id)).latest_version == 1
    with Session(f.engine) as db, db.begin():
        db.get(EvaluationCase, f.ids[0]).input_json = {"question": "changed"}
    second = await f.service.create_version(f.caller, f.tenant, dataset.id, f.ids)
    unchanged = await f.service.get_version(f.caller, f.tenant, dataset.id, first.id)
    assert unchanged == first and second.number == 2 and second.content_hash != first.content_hash
    assert len(first.cases[0]["input_json"]["nested"]["long"]) == 1000
    assert first.cases[0]["expected_output_json"] == {"answer": "expected"}
    assert first.cases[0]["reference_context_json"] == [{"doc": "A"}]
    assert first.cases[0]["metadata_json"] == {"source": "synthetic"}
    with pytest.raises(BaseAppException, match="unavailable"):
        await f.service.create_version(f.caller, f.tenant, dataset.id, [f.foreign_id])
    outsider = SimpleNamespace(info={_CONTEXT: AuthorizationContext(uuid4(), f.other, "admin")})
    with pytest.raises(BaseAppException) as denied:
        await f.service.get_version(outsider, f.other, dataset.id, first.id)
    assert denied.value.status_code == 404
    with pytest.raises(BaseAppException) as denied:
        await f.service.get_dataset(f.caller, f.other, dataset.id)
    assert denied.value.status_code == 403

    # Fail after the atomic counter update and check that publication rolls it back.
    def fail_snapshot(cases):
        raise ValueError("snapshot serialization failed")

    from app.services import evaluation_run_service
    with monkeypatch.context() as patch:
        patch.setattr(evaluation_run_service, "_snapshot", fail_snapshot)
        with pytest.raises(ValueError, match="snapshot serialization failed"):
            await f.service.create_version(f.caller, f.tenant, dataset.id, f.ids)
    assert (await f.service.get_dataset(f.caller, f.tenant, dataset.id)).latest_version == 2
    assert (await f.service.create_version(f.caller, f.tenant, dataset.id, f.ids)).number == 3


@pytest.mark.anyio
async def test_run_idempotency_concurrent_start_and_partial_failure(fixture, monkeypatch):
    f = fixture
    dataset, version = await publish(f)
    request = run_request(f, version)
    pending = await f.service.create_run(f.caller, request)
    assert (pending.status, pending.dataset_id, pending.dataset_version_id) == ("PENDING", dataset.id, version.id)
    default_top_k = pending.config["rag_default_top_k"]
    monkeypatch.setattr(f.evaluation.rag_evaluator.knowledge_service, "settings",
                        SimpleNamespace(rag_top_k=default_top_k + 1))
    assert (await f.service.create_run(f.caller, request)).id == pending.id
    with pytest.raises(BaseAppException, match="different run"):
        await f.service.create_run(f.caller, run_request(f, version, top_k=2))
    ready, proceed = asyncio.Event(), asyncio.Event()
    first_id = version.cases[0]["id"]

    async def evaluate(db, *, case, **kwargs):
        assert db.info[_CONTEXT] is f.caller.info[_CONTEXT]
        assert case.input_json["question"] == "original"
        assert kwargs["top_k"] == default_top_k
        if str(case.id) == first_id:
            ready.set()
            await proceed.wait()
            return {"answer": "full response"}, {"score": 0, "metrics_json": {"score": 0}}, 3, None
        return None, {}, 2, "expected fixture failure"

    f.evaluation.rag_evaluator.run_case = evaluate
    task = asyncio.create_task(f.service.start_run(f.caller, f.tenant, pending.id))
    await asyncio.wait_for(ready.wait(), timeout=5)
    try:
        assert (await f.service.get_run(f.caller, f.tenant, pending.id)).status == "RUNNING"
        with pytest.raises(BaseAppException, match="already been started"):
            await f.service.start_run(f.caller, f.tenant, pending.id)
    finally:
        proceed.set()
        completed = await task
    assert (completed.status, completed.success_count, completed.failed_count) == ("PARTIAL_FAILED", 1, 1)
    assert completed.started_at and completed.completed_at
    assert (await f.service.start_run(f.caller, f.tenant, pending.id)) == completed
    results = await f.service.get_run_results(f.caller, f.tenant, pending.id)
    assert {result.execution_status for result in results} == {"SUCCESS", "FAILED"}
    assert all(result.run_id == pending.id and result.snapshot_case_id == result.case_id for result in results)
    with Session(f.engine) as db:
        row = db.scalar(select(EvaluationResult).where(EvaluationResult.status == "success"))
        assert row.result_payload is None
        assert row.metric_results[0]["value"] == 0


@pytest.mark.parametrize("problem,expected_metric", [(TimeoutError(), "UNKNOWN"), (MetricCalculationError(), "FAILED")])
@pytest.mark.anyio
async def test_failure_classification(fixture, problem, expected_metric):
    f = fixture
    _, version = await publish(f)
    run = await f.service.create_run(f.caller, run_request(f, version))
    f.evaluation.rag_evaluator.run_case = AsyncMock(side_effect=problem)
    completed = await f.service.start_run(f.caller, f.tenant, run.id)
    assert completed.status == expected_metric
    results = await f.service.get_run_results(f.caller, f.tenant, run.id)
    assert {item["status"] for result in results for item in result.metric_results} == {expected_metric}


@pytest.mark.anyio
async def test_previous_case_survives_result_commit_error(fixture, monkeypatch):
    f = fixture
    _, version = await publish(f)
    pending = await f.service.create_run(f.caller, run_request(f, version))
    f.evaluation.rag_evaluator.run_case = AsyncMock(return_value=({}, {}, 1, None))
    commit = SQLiteSession.commit
    calls = 0

    async def fail_second_commit(session):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("result commit failed")
        await commit(session)

    monkeypatch.setattr(SQLiteSession, "commit", fail_second_commit)
    with pytest.raises(RuntimeError, match="result commit failed"):
        await f.service.start_run(f.caller, f.tenant, pending.id)
    state = await f.service.get_run(f.caller, f.tenant, pending.id)
    results = await f.service.get_run_results(f.caller, f.tenant, pending.id)
    assert state.status == "RUNNING" and state.success_count == len(results) == 1


@pytest.mark.anyio
async def test_audit_failure_is_recorded_and_propagates(fixture):
    f = fixture
    _, version = await publish(f)
    pending = await f.service.create_run(f.caller, run_request(f, version))
    f.evaluation.rag_evaluator.run_case = AsyncMock(side_effect=AgentAuditError("audit failure"))
    with pytest.raises(AgentAuditError):
        await f.service.start_run(f.caller, f.tenant, pending.id)
    state = await f.service.get_run(f.caller, f.tenant, pending.id)
    results = await f.service.get_run_results(f.caller, f.tenant, pending.id)
    assert state.status == "UNKNOWN" and state.unknown_count == len(results) == 1
    assert f.evaluation.rag_evaluator.run_case.await_count == 1


def test_dataset_api_checks_role_and_tenant(fixture, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.v1 import evaluations
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.main import app

    f = fixture
    monkeypatch.setattr(evaluations, "_run_service", lambda: f.service)
    role = "admin"

    async def authenticated():
        return CurrentUser(uuid4(), uuid4(), "user", role, f.tenant, role)

    async def caller():
        yield SimpleNamespace(info={})

    monkeypatch.setitem(app.dependency_overrides, require_current_user, authenticated)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, caller)
    with TestClient(app) as client:
        url = "/api/v1/evaluations/datasets"
        assert client.post(url, json={"tenant_id": str(f.other), "name": "Wrong tenant"}).status_code == 403
        response = client.post(url, json={"tenant_id": str(f.tenant), "name": "API"})
        assert response.status_code == 200
        identifier = response.json()["data"]["id"]
        role = "viewer"
        assert client.get(f"{url}/{identifier}", params={"tenant_id": str(f.tenant)}).status_code == 200
        assert client.post(url, json={"tenant_id": str(f.tenant), "name": "Denied"}).status_code == 403


@pytest.mark.anyio
async def test_legacy_history_and_legacy_route_adapter(fixture):
    f = fixture
    with Session(f.engine, expire_on_commit=False) as db, db.begin():
        old = EvaluationResult(tenant_id=f.tenant, case_id=f.ids[0], target_type="rag", status="success")
        db.add(old)
        db.flush()
        view = EvaluationResultResponse.model_validate(old)
        assert view.run_id is view.snapshot_case_id is view.metric_results is None
    f.evaluation.rag_evaluator.run_case = AsyncMock(return_value=({}, {}, 1, None))
    reply = await f.service.execute_legacy(
        f.caller, RagEvaluationRunRequest(tenant_id=f.tenant, run_no="legacy-label"), None,
        kind="rag", idempotency_key="old-client-key",
    )
    assert reply.run_no == "legacy-label" and reply.success_count == 2
    assert len({result.run_id for result in reply.results}) == 1
    assert reply.results[0].run_id is not None
    replay = await f.service.execute_legacy(
        f.caller, RagEvaluationRunRequest(tenant_id=f.tenant, run_no="legacy-label"), None,
        kind="rag", idempotency_key="old-client-key",
    )
    assert {result.id for result in replay.results} == {result.id for result in reply.results}
    assert f.evaluation.rag_evaluator.run_case.await_count == 2


def test_metric_definition_statuses_and_zero():
    manifest = metric_manifest("rag")
    results = metric_results(manifest, {"score": 0}, case_status="success")
    assert results[0]["metric_id"] == "score" and results[0]["value"] == 0
    assert results[0]["definition_version"] == results[0]["calculator_version"] == "1"
    assert results[0]["status"] == "SUCCEEDED"
    assert results[1]["status"] == "NOT_EVALUATED" and results[1]["value"] is None
    assert metric_results(manifest, {}, case_status="unknown")[0]["status"] == "UNKNOWN"
    assert metric_results(manifest, {}, case_status="failed", calculation_failed=True)[0]["status"] == "FAILED"


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["rag", "agent"])
async def test_public_service_always_persists_snapshot(fixture, monkeypatch, kind):
    from app.services import evaluation_run_service

    f = fixture
    if kind == "agent":
        with Session(f.engine) as db, db.begin():
            db.get(EvaluationCase, f.ids[0]).case_type = "customer_service_agent"
    monkeypatch.setattr(evaluation_run_service, "AsyncSessionLocal", f.service.session_factory)
    evaluator = f.evaluation.rag_evaluator if kind == "rag" else f.evaluation.agent_evaluator
    evaluator.run_case = AsyncMock(return_value=({"answer": "ok"}, {}, 1, None))
    if kind == "rag":
        payload = RagEvaluationRunRequest(tenant_id=f.tenant, case_ids=[f.ids[0]])
        response = await f.evaluation.run_rag_evaluation(f.caller, payload=payload)
    else:
        payload = AgentEvaluationRunRequest(tenant_id=f.tenant, case_ids=[f.ids[0]], agent_type="customer_service")
        response = await f.evaluation.run_agent_evaluation(f.caller, payload=payload)
    result = response.results[0]
    assert result.run_id is not None and result.snapshot_case_id == f.ids[0]
    with Session(f.engine) as db:
        run = db.get(EvaluationRun, result.run_id)
        version = db.get(EvaluationDatasetVersion, run.dataset_version_id)
        assert any(case["id"] == str(result.snapshot_case_id) for case in version.cases)
        assert all(row.run_id and row.snapshot_case_id for row in db.scalars(select(EvaluationResult)))


@pytest.mark.parametrize("kind", ["rag", "agent"])
def test_legacy_http_run_results_and_report(fixture, monkeypatch, kind):
    from fastapi.testclient import TestClient
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.main import app
    from app.services import evaluation_run_service
    from app.evaluations.agent_eval import AgentEvaluator
    from app.evaluations.rag_eval import RagEvaluator
    from app.services.evaluation_service import _truncate, EvaluationService

    f = fixture
    case_id = f.ids[0]
    if kind == "agent":
        with Session(f.engine) as db, db.begin():
            db.get(EvaluationCase, case_id).case_type = "customer_service_agent"
    with Session(f.engine) as db:
        input_json = db.get(EvaluationCase, case_id).input_json
        case_no = db.get(EvaluationCase, case_id).case_no

    async def authenticated():
        return CurrentUser(uuid4(), uuid4(), "user", "admin", f.tenant, "admin")

    async def caller():
        async with f.service.session_factory() as db:
            yield db

    response_data = {"answer": "output " + "z" * 1000}
    evaluator = RagEvaluator if kind == "rag" else AgentEvaluator
    monkeypatch.setattr(evaluator, "run_case", AsyncMock(return_value=(response_data, {"score": 0.5}, 3, None)))
    monkeypatch.setattr(evaluation_run_service, "AsyncSessionLocal", f.service.session_factory)
    monkeypatch.setattr(EvaluationService, "_run_rag_unversioned_compat", AsyncMock(side_effect=AssertionError("unversioned path")))
    monkeypatch.setattr(EvaluationService, "_run_agent_unversioned_compat", AsyncMock(side_effect=AssertionError("unversioned path")))
    monkeypatch.setitem(app.dependency_overrides, require_current_user, authenticated)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, caller)
    metadata = {"custom": "value", "case_no": "spoofed", "case_type": "spoofed", "runner": "spoofed"}
    payload = {"tenant_id": str(f.tenant), "case_ids": [str(case_id)],
               "run_no": f"compat-{kind}", "metadata_json": metadata}
    if kind == "agent":
        payload["agent_type"] = "customer_service"
    with TestClient(app) as client:
        result = client.post(f"/api/v1/evaluations/{'rag' if kind == 'rag' else 'agents'}/run", json=payload)
        assert result.status_code == 200, result.text
        item = result.json()["data"]["results"][0]
        assert item["run_id"] and item["snapshot_case_id"] == str(case_id)
        assert item["input_summary"] == _truncate(input_json)
        assert item["output_summary"] == _truncate(response_data)
        assert item["metadata_json"] == {
            "custom": "value", "case_no": case_no,
            "case_type": "rag" if kind == "rag" else "customer_service_agent",
            "runner": "RagEvaluator" if kind == "rag" else "AgentEvaluator",
            **({"agent_type": "customer_service"} if kind == "agent" else {}),
        }
        params = {"tenant_id": str(f.tenant), "run_no": payload["run_no"]}
        listed = client.get("/api/v1/evaluations/results", params=params)
        assert listed.status_code == 200, listed.text
        assert listed.json()["data"]["items"][0]["output_summary"] == item["output_summary"]
        report = client.get("/api/v1/evaluations/report", params=params)
        assert report.status_code == 200, report.text
        assert report.json()["data"]["items"][0]["metadata_json"] == item["metadata_json"]
        assert report.json()["data"]["success_count"] == 1


@pytest.mark.anyio
async def test_metric_manifest_matches_saved_result_versions(fixture):
    f = fixture
    _, version = await publish(f)
    pending = await f.service.create_run(f.caller, run_request(f, version))
    f.evaluation.rag_evaluator.run_case = AsyncMock(return_value=({}, {"score": 0.5}, 1, None))
    await f.service.start_run(f.caller, f.tenant, pending.id)
    results = await f.service.get_run_results(f.caller, f.tenant, pending.id)
    for result in results:
        assert [(m["metric_id"], m["definition_version"], m["calculator_version"])
                for m in result.metric_results] == [
            (m["metric_id"], m["definition_version"], m["calculator_version"])
            for m in pending.metric_manifest
        ]


@pytest.mark.anyio
async def test_metric_version_change_blocks_pending_run(fixture, monkeypatch):
    from app.services import evaluation_run_service

    f = fixture
    _, version = await publish(f)
    pending = await f.service.create_run(f.caller, run_request(f, version))
    changed = [dict(metric) for metric in pending.metric_manifest]
    changed[0]["calculator_version"] = "2"
    monkeypatch.setattr(evaluation_run_service, "metric_manifest", lambda kind: changed)
    with pytest.raises(BaseAppException) as denied:
        await f.service.start_run(f.caller, f.tenant, pending.id)
    assert denied.value.code == "EVALUATION_METRIC_VERSION_UNAVAILABLE"
    assert (await f.service.get_run(f.caller, f.tenant, pending.id)).status == "PENDING"


@pytest.mark.anyio
@pytest.mark.parametrize("agent_type,service_name", [
    ("customer_service", "CustomerServiceAgentService"),
    ("shopping_guide", "ShoppingGuideAgentService"),
    ("operation_copilot", "OperationCopilotAgentService"),
])
@pytest.mark.parametrize("terminal", ["success", "failed"])
async def test_versioned_service_preserves_agent_terminal_audit(fixture, monkeypatch, agent_type, service_name, terminal):
    from app.evaluations import agent_eval
    from app.services import evaluation_run_service

    f = fixture
    with Session(f.engine) as db, db.begin():
        case = db.get(EvaluationCase, f.ids[0])
        case.case_type = "agent"
        case.input_json = {"message": "synthetic"}

    class Agent:
        def __init__(self, db):
            pass

        async def chat(self, **kwargs):
            return {"agent_task_id": str(uuid4()), "answer": "synthetic answer", "tool_calls": []}

    monkeypatch.setattr(agent_eval, service_name, Agent)
    monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(
        get_by_id=AsyncMock(return_value=SimpleNamespace(status=terminal, error_message="execution failed"))
    ))
    monkeypatch.setattr(evaluation_run_service, "AsyncSessionLocal", f.service.session_factory)
    payload = AgentEvaluationRunRequest(tenant_id=f.tenant, case_ids=[f.ids[0]], agent_type=agent_type)
    result = (await f.evaluation.run_agent_evaluation(f.caller, payload=payload)).results[0]
    assert result.status == terminal
    assert result.run_id is not None and result.snapshot_case_id == f.ids[0]
    assert float(result.agent_task_success_rate) == (0 if terminal == "failed" else 1)


@pytest.mark.parametrize("kind,failure,expected,status", [
    ("rag", "missing", "RAG 评测用例缺少 question/query/message", "FAILED"),
    ("agent", "forbidden", "EVALUATION_TOOL_FORBIDDEN: Evaluation tool is not permitted", "FAILED"),
    ("agent", "mismatch", "EVALUATION_EXPECTATION_MISMATCH: Agent output did not meet case expectations", "FAILED"),
    ("rag", "ordinary", "EVALUATION_CASE_FAILED: Evaluator reported a failure", "FAILED"),
    ("rag", "exception", "EVALUATION_OUTCOME_UNDETERMINED: case_execution_unknown", "UNKNOWN"),
])
def test_http_safe_failure_messages(fixture, monkeypatch, kind, failure, expected, status):
    from fastapi.testclient import TestClient
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.main import app
    from app.evaluations.agent_eval import AgentEvaluator
    from app.evaluations.rag_eval import RagEvaluator
    from app.services import evaluation_run_service

    f = fixture
    marker = "SYNTHETIC_SECRET_DO_NOT_PERSIST"
    with Session(f.engine) as db, db.begin():
        case = db.get(EvaluationCase, f.ids[0])
        if kind == "agent":
            case.case_type = "customer_service_agent"
            case.input_json = {"message": "synthetic request"}
            if failure == "mismatch":
                case.expected_output_json = {"intent": "refund"}
        if failure == "missing":
            case.input_json = {}

    async def authenticated():
        return CurrentUser(uuid4(), uuid4(), "user", "admin", f.tenant, "admin")

    async def caller():
        async with f.service.session_factory() as db:
            yield db

    if kind == "agent":
        from app.evaluations import agent_eval

        class Agent:
            def __init__(self, db):
                pass

            async def chat(self, **kwargs):
                return {
                    "agent_task_id": str(uuid4()), "answer": "synthetic answer", "intent": "other",
                    "tool_calls": ([{"error_code": "EVALUATION_TOOL_FORBIDDEN",
                                     "error_message": "Authorization: " + marker}] if failure == "forbidden" else []),
                }

        monkeypatch.setattr(agent_eval, "CustomerServiceAgentService", Agent)
        monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(
            get_by_id=AsyncMock(return_value=SimpleNamespace(status="success"))
        ))
    elif failure != "missing":
        messages = {
            "forbidden": "EVALUATION_TOOL_FORBIDDEN: Authorization " + marker,
            "mismatch": "EVALUATION_EXPECTATION_MISMATCH: " + marker,
            "ordinary": "Provider echoed API key " + marker,
        }
        evaluator = RagEvaluator if kind == "rag" else AgentEvaluator
        if failure == "exception":
            mock = AsyncMock(side_effect=RuntimeError("Authorization: " + marker))
        else:
            unsafe_response = {"error_message": messages[failure], "Authorization": marker,
                               "tool_calls": [{"arguments": marker, "result": marker}]}
            mock = AsyncMock(return_value=(unsafe_response, {}, 1, messages[failure]))
        monkeypatch.setattr(evaluator, "run_case", mock)
    monkeypatch.setattr(evaluation_run_service, "AsyncSessionLocal", f.service.session_factory)
    monkeypatch.setitem(app.dependency_overrides, require_current_user, authenticated)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, caller)
    payload = {"tenant_id": str(f.tenant), "case_ids": [str(f.ids[0])], "run_no": "failure-" + failure}
    if kind == "agent":
        payload["agent_type"] = "customer_service"
    with TestClient(app) as client:
        response = client.post(f"/api/v1/evaluations/{'rag' if kind == 'rag' else 'agents'}/run", json=payload)
        assert response.status_code == 200, response.text
        item = response.json()["data"]["results"][0]
        assert item["error_message"] == expected and item["execution_status"] == status
        assert marker not in response.text
        params = {"tenant_id": str(f.tenant), "run_no": payload["run_no"]}
        for endpoint in ("results", "report"):
            query = client.get("/api/v1/evaluations/" + endpoint, params=params)
            assert query.status_code == 200, query.text
            assert query.json()["data"]["items"][0]["error_message"] == expected
            assert marker not in query.text
    with Session(f.engine) as db:
        stored = db.scalar(select(EvaluationResult).where(EvaluationResult.run_no == payload["run_no"]))
        assert marker not in str(stored.error_message)
        assert marker not in str(stored.output_summary)
        assert marker not in str(stored.result_payload)


@pytest.mark.parametrize("kind", ["rag", "agent"])
def test_http_result_data_minimization(fixture, monkeypatch, kind):
    from fastapi.testclient import TestClient
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.main import app
    from app.evaluations.agent_eval import AgentEvaluator
    from app.evaluations.rag_eval import RagEvaluator
    from app.services import evaluation_run_service
    from app.services.evaluation_service import _truncate

    f = fixture
    marker = "SYNTHETIC_TOOL_SECRET"
    answer = "synthetic-answer-" + "x" * 1500 + " finalreference"
    response_data = {"answer": answer, "tool_calls": [{"arguments": marker, "result": marker}]}
    if kind == "agent":
        response_data["agent_execution_status"] = "success"
        with Session(f.engine) as db, db.begin():
            db.get(EvaluationCase, f.ids[0]).case_type = "customer_service_agent"

    async def evaluator(self, db, **kwargs):
        from app.evaluations.metrics import overlap_ratio

        # The reference is beyond the persisted summary's truncation boundary.
        assert response_data["answer"] == answer and response_data["tool_calls"][0]["arguments"] == marker
        score = overlap_ratio(expected="finalreference", actual=response_data["answer"])
        return response_data, {"score": score}, 1, None

    async def authenticated():
        return CurrentUser(uuid4(), uuid4(), "user", "admin", f.tenant, "admin")

    async def caller():
        async with f.service.session_factory() as db:
            yield db

    evaluator_class = RagEvaluator if kind == "rag" else AgentEvaluator
    monkeypatch.setattr(evaluator_class, "run_case", evaluator)
    monkeypatch.setattr(evaluation_run_service, "AsyncSessionLocal", f.service.session_factory)
    monkeypatch.setitem(app.dependency_overrides, require_current_user, authenticated)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, caller)
    payload = {"tenant_id": str(f.tenant), "case_ids": [str(f.ids[0])], "run_no": "safe-" + kind}
    if kind == "agent":
        payload["agent_type"] = "customer_service"
    with TestClient(app) as client:
        response = client.post(f"/api/v1/evaluations/{'rag' if kind == 'rag' else 'agents'}/run", json=payload)
        assert response.status_code == 200, response.text
        item = response.json()["data"]["results"][0]
        safe_response = {**response_data, "tool_calls": "[omitted]"}
        assert item["output_summary"] == _truncate(safe_response)
        assert len(item["output_summary"]) <= 800 + len("...[truncated]")
        assert float(item["score"]) == 1
        for endpoint in ("results", "report"):
            query = client.get("/api/v1/evaluations/" + endpoint,
                               params={"tenant_id": str(f.tenant), "run_no": payload["run_no"]})
            assert query.status_code == 200
            assert marker not in query.text and answer not in query.text
    with Session(f.engine) as db:
        stored = db.scalar(select(EvaluationResult).where(EvaluationResult.run_no == payload["run_no"]))
        assert stored.result_payload == ({"agent_execution_status": "success"} if kind == "agent" else None)
        assert marker not in str(stored.result_payload) and answer not in str(stored.result_payload)


@pytest.mark.parametrize("agent_type", ["shopping_guide", "operation_copilot"])
def test_http_filters_nested_agent_exception_details(fixture, monkeypatch, agent_type):
    from fastapi.testclient import TestClient
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.evaluations.agent_eval import AgentEvaluator
    from app.main import app
    from app.services import evaluation_run_service

    f = fixture
    markers = [
        "SECRET_LLM_POLISH_EXCEPTION_123", "SECRET_OPERATION_REPORT_EXCEPTION_456",
        "SYNTHETIC_TOP_ERROR", "SYNTHETIC_DEEP_EXCEPTION", "SYNTHETIC_STACK_TRACE",
        "SYNTHETIC_ARRAY_ERROR", "SYNTHETIC_NESTED_VALUE", "SYNTHETIC_ERROR_PREFIX",
    ]
    response_data = {
        "error": markers[2],
        "answer": "ordinary answer",
        "agent_execution_status": "success",
        "metadata": {
            "business_note": "ordinary metadata",
            "llm_polish_error": markers[0],
            "operation_report_generation_error": markers[1],
            "ERROR_Details": markers[7],
            "deep": {"Other-Exception": {"details": markers[3]},
                     "STACK-TRACE": [markers[4]],
                     "items": [{"Error_Detail": markers[5]}, {"EXCEPTION": [markers[6]]}]},
            "exceptional_value": "normal exceptionless field",
            "terror_score": "ordinary score",
        },
    }

    async def evaluator(self, db, **kwargs):
        assert response_data["metadata"]["llm_polish_error"] == markers[0]
        assert response_data["metadata"]["deep"]["Other-Exception"]["details"] == markers[3]
        return response_data, {"score": 0.75}, 1, None

    async def authenticated():
        return CurrentUser(uuid4(), uuid4(), "user", "admin", f.tenant, "admin")

    async def caller():
        async with f.service.session_factory() as db:
            yield db

    with Session(f.engine) as db, db.begin():
        db.get(EvaluationCase, f.ids[0]).case_type = agent_type + "_agent"
    monkeypatch.setattr(AgentEvaluator, "run_case", evaluator)
    monkeypatch.setattr(evaluation_run_service, "AsyncSessionLocal", f.service.session_factory)
    monkeypatch.setitem(app.dependency_overrides, require_current_user, authenticated)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, caller)
    run_no = "filtered-" + agent_type
    payload = {"tenant_id": str(f.tenant), "case_ids": [str(f.ids[0])],
               "agent_type": agent_type, "run_no": run_no}
    with TestClient(app) as client:
        executed = client.post("/api/v1/evaluations/agents/run", json=payload)
        assert executed.status_code == 200, executed.text
        item = executed.json()["data"]["results"][0]
        assert item["run_id"] and item["snapshot_case_id"] == str(f.ids[0])
        assert item["status"] == "success" and float(item["score"]) == 0.75
        summary = item["output_summary"]
        assert "ordinary answer" in summary and "ordinary metadata" in summary
        assert "normal exceptionless field" in summary and "ordinary score" in summary
        assert "agent_execution_status\nsuccess" in summary
        assert len(summary) <= 800 + len("...[truncated]")
        assert all(marker not in executed.text for marker in markers)
        for endpoint in ("results", "report"):
            result = client.get("/api/v1/evaluations/" + endpoint,
                                params={"tenant_id": str(f.tenant), "run_no": run_no})
            assert result.status_code == 200
            assert all(marker not in result.text for marker in markers)
            assert result.json()["data"]["items"][0]["output_summary"] == summary
    with Session(f.engine) as db:
        stored = db.scalar(select(EvaluationResult).where(EvaluationResult.run_no == run_no))
        assert all(marker not in stored.output_summary for marker in markers)
        assert stored.run_id and stored.snapshot_case_id == f.ids[0]


@pytest.mark.parametrize("field", [
    "error", "error_info", "backend_error", "exception", "exception_detail",
    "provider_exception", "traceback", "stack_trace", "stacktrace",
    "Error-Details", "OtherException", "STACK TRACE",
])
def test_exception_field_values_are_omitted_recursively(field):
    from app.services.evaluation_run_service import _summary_response

    for value in ("sensitive marker", {"detail": "sensitive marker"}, ["sensitive marker"]):
        response = {"data": [{field: value, "normal": "preserved"}]}
        assert _summary_response(response) == {"data": [{field: "[omitted]", "normal": "preserved"}]}


def test_safe_error_code_and_unrelated_words_are_preserved():
    from app.services.evaluation_run_service import _summary_response

    response = {"error_code": "EVALUATION_TOOL_FORBIDDEN", "terror": "allowed",
                "errorless": "allowed", "exceptional": "allowed"}
    assert _summary_response(response) == response


@pytest.mark.parametrize("field", [
    "aftersale_error_message", "aftersaleErrorMessage", "AftersaleErrorMessage",
    "aftersale-error-message", "AFTERSALE_ERROR_MESSAGE", "ERRORDetails",
    "HTTPErrorMessage", "exceptionInfo", "ExceptionInfo", "exception-info",
    "STACK_TRACE", "StackTrace", "stackTraceDetails", "traceback_details",
    "operation_report_generation_error",
])
def test_diagnostic_tokens_filter_complete_values_recursively(field):
    from app.services.evaluation_run_service import _summary_response

    for value in ("synthetic failure", {"nested": "synthetic failure"}, ["synthetic failure"]):
        response = {"metadata": {"level": [{"inner": {field: value, "order_id": "safe"}}]}}
        assert _summary_response(response) == {
            "metadata": {"level": [{"inner": {field: "[omitted]", "order_id": "safe"}}]}
        }


def test_diagnostic_tokens_do_not_filter_similar_business_words():
    from app.services.evaluation_run_service import _summary_response

    safe = {"answer": "kept", "agent_execution_status": "success",
            "metadata": {"terror": "kept", "errorless": "kept", "exceptional": "kept",
                         "stackable": "kept", "traceability": "kept", "customer_status": "kept"},
            "error_code": "EVALUATION_TOOL_FORBIDDEN"}
    assert _summary_response(safe) == safe


def test_customer_aftersale_error_filtered_from_public_api_and_database(fixture, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.auth_dependencies import CurrentUser, require_current_user
    from app.db.session import get_db_session
    from app.evaluations.agent_eval import AgentEvaluator
    from app.main import app
    from app.services import evaluation_run_service

    f = fixture
    marker = "SECRET_AFTERSALE_EXCEPTION_789"
    response_data = {
        "agent_execution_status": "failed",
        "answer": "safe answer",
        "metadata": {"aftersale_error_message": marker, "order_status": "open"},
    }

    async def evaluator(self, db, **kwargs):
        assert response_data["metadata"]["aftersale_error_message"] == marker
        return response_data, {"score": 0.25}, 1, "EVALUATION_TOOL_FORBIDDEN: " + marker

    async def authenticated():
        return CurrentUser(uuid4(), uuid4(), "user", "admin", f.tenant, "admin")

    async def caller():
        async with f.service.session_factory() as db:
            yield db

    with Session(f.engine) as db, db.begin():
        db.get(EvaluationCase, f.ids[0]).case_type = "customer_service_agent"
    monkeypatch.setattr(AgentEvaluator, "run_case", evaluator)
    monkeypatch.setattr(evaluation_run_service, "AsyncSessionLocal", f.service.session_factory)
    monkeypatch.setitem(app.dependency_overrides, require_current_user, authenticated)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, caller)
    run_no = "aftersale-filter"
    payload = {"tenant_id": str(f.tenant), "case_ids": [str(f.ids[0])],
               "agent_type": "customer_service", "run_no": run_no}
    with TestClient(app) as client:
        response = client.post("/api/v1/evaluations/agents/run", json=payload)
        assert response.status_code == 200, response.text
        item = response.json()["data"]["results"][0]
        assert marker not in response.text
        assert item["execution_status"] == "FAILED"
        assert item["error_message"] == "EVALUATION_TOOL_FORBIDDEN: Evaluation tool is not permitted"
        assert "safe answer" in item["output_summary"] and "open" in item["output_summary"]
        assert "agent_execution_status\nfailed" in item["output_summary"]
        assert item["run_id"] and item["snapshot_case_id"] == str(f.ids[0])
        assert float(item["score"]) == 0.25
        for endpoint in ("results", "report"):
            result = client.get("/api/v1/evaluations/" + endpoint,
                                params={"tenant_id": str(f.tenant), "run_no": run_no})
            assert result.status_code == 200
            assert marker not in result.text
            assert result.json()["data"]["items"][0]["error_message"] == item["error_message"]
    with Session(f.engine) as db:
        stored = db.scalar(select(EvaluationResult).where(EvaluationResult.run_no == run_no))
        assert marker not in stored.output_summary
        assert stored.run_id and stored.snapshot_case_id == f.ids[0]
        assert stored.result_payload == {"agent_execution_status": "failed"}
