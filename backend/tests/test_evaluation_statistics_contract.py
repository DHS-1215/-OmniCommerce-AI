"""No database: expectation contract and statistical SQL construction."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
from datetime import datetime, timezone

import pytest
from sqlalchemy.dialects import postgresql

from app.evaluations.metrics import agent_expectation_tools, EvaluationMetricCalculator
from app.repositories.evaluation_repository import EvaluationRepository
from app.services.evaluation_service import EvaluationService
from app.services import evaluation_service
from app.schemas.evaluation import AgentEvaluationRunRequest
from app.evaluations import agent_eval
from app.schemas.evaluation import EvaluationCaseCreate, EvaluationCaseUpdate
from pydantic import ValidationError


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.parametrize("value", [[], ["one"], ["one", "two"], "invalid", None])
def test_unsupported_required_tools_never_silently_passes(value):
    with pytest.raises(ValueError, match="required_tools"):
        agent_expectation_tools({"required_tools": value})


def test_supported_tool_fields_and_conflicts():
    assert agent_expectation_tools({}) == []
    assert agent_expectation_tools({"expected_tools": []}) == []
    assert agent_expectation_tools({"tool_names": ["a"]}) == ["a"]
    assert agent_expectation_tools({"expected_tools": ["a"], "tool_names": ["a"]}) == ["a"]
    with pytest.raises(ValueError, match="Conflicting"):
        agent_expectation_tools({"expected_tools": ["a"], "tool_names": ["b"]})
    with pytest.raises(ValueError, match="Invalid"):
        agent_expectation_tools({"expected_tools": "a"})
    with pytest.raises(ValueError, match="Unsupported"):
        agent_expectation_tools({"unknown_condition": True})
    score = EvaluationMetricCalculator().evaluate_agent(response_data={"answer": "x", "tool_calls": []}, expected_output={"expected_tools": ["a"]})
    assert score.agent_task_success_rate == 0


@pytest.mark.anyio
async def test_repository_generates_filtered_aggregates_without_database():
    captured = []
    row = {"total": 3, "success_count": 1, "failed_count": 1, "undetermined_count": 1, "skipped_count": 0, "unknown_count": 0,
           "avg_score": Decimal("0.5"), "avg_answer_relevance": None, "avg_faithfulness": None,
           "avg_context_recall": None, "avg_context_precision": None, "avg_tool_call_success_rate": None,
           "avg_agent_task_success_rate": Decimal("0.5")}
    class Result:
        def mappings(self): return self
        def one(self): return row
    async def execute(stmt):
        captured.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
        return Result()
    summary = await EvaluationRepository().get_report_summary(SimpleNamespace(execute=execute), tenant_id=uuid4())
    assert (summary["attempted_count"], summary["evaluated_count"], summary["undetermined_count"]) == (3, 2, 1)
    assert "EVALUATION/_OUTCOME/_UNDETERMINED" in captured[0]
    assert "CASE WHEN" in captured[0] and "avg(CASE WHEN" in captured[0]


@pytest.mark.anyio
async def test_comparison_excludes_undetermined_historical_score():
    svc = EvaluationService()
    summary = {"total": 4, "attempted_count": 4, "evaluated_count": 3, "undetermined_count": 1,
               "skipped_count": 0, "success_count": 2, "failed_count": 1, "avg_score": Decimal("0.5")}
    svc.repository.get_report_summary = AsyncMock(return_value=summary)
    result = await svc._compare_target_ids(None, tenant_id=uuid4(), target_type="agent", target_ids=["t"], run_no=None, metadata_json=None)
    item = result["items"][0]
    assert (item["attempted_count"], item["evaluated_count"], item["undetermined_count"]) == (4, 3, 1)
    assert (item["success_count"], item["failed_count"]) == (2, 1)
    assert item["avg_score"] == 0.5
    assert item["success_rate"] == 2 / 3 and item["failure_rate"] == 1 / 3
    svc.repository.get_report_summary.assert_awaited_once()
    assert svc.repository.get_report_summary.await_args.kwargs["target_id"] == "t"


@pytest.mark.anyio
async def test_mixed_run_reports_attempted_evaluated_and_null_scores(monkeypatch):
    class CaseSession:
        def __init__(self): self.info = {}
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def commit(self): pass
        async def refresh(self, item): pass
        async def rollback(self): pass
    async def create(db, **fields):
        return SimpleNamespace(id=uuid4(), created_at=datetime.now(timezone.utc), **fields)
    cases = [SimpleNamespace(id=uuid4(), case_no=str(i), case_type="agent", input_json={}) for i in range(3)]
    svc = EvaluationService()
    svc._load_cases = AsyncMock(return_value=cases)
    svc.repository.create_result = AsyncMock(side_effect=create)
    svc.agent_evaluator.run_case = AsyncMock(side_effect=[
        ({}, {"score": Decimal("0.8"), "agent_task_success_rate": Decimal("1")}, 1, None),
        ({}, {"score": Decimal("0.2"), "agent_task_success_rate": Decimal("0")}, 1, "failed"),
        ({}, {"score": None, "agent_task_success_rate": None}, 1, "EVALUATION_OUTCOME_UNDETERMINED: handoff"),
    ])
    monkeypatch.setattr(evaluation_service, "AsyncSessionLocal", CaseSession)
    result = await svc._run_agent_unversioned_compat(SimpleNamespace(info={}), payload=AgentEvaluationRunRequest(tenant_id=uuid4(), agent_type="customer_service"))
    assert (result.total, result.attempted_count, result.evaluated_count, result.success_count, result.failed_count, result.undetermined_count) == (3, 3, 2, 1, 1, 1)
    assert result.results[2].score is None and result.results[2].agent_task_success_rate is None
    assert result.model_dump()["evaluated_count"] == 2
    assert result.success_rate == result.failure_rate == 0.5


@pytest.mark.anyio
async def test_report_and_empty_denominator_contract():
    svc = EvaluationService()
    summary = {"total": 1, "attempted_count": 1, "evaluated_count": 0, "undetermined_count": 1, "skipped_count": 0,
               "success_count": 0, "failed_count": 0, "avg_score": None, "avg_answer_relevance": None,
               "avg_faithfulness": None, "avg_context_recall": None, "avg_context_precision": None,
               "avg_tool_call_success_rate": None, "avg_agent_task_success_rate": None}
    svc.repository.get_report_summary = AsyncMock(return_value=summary)
    svc.repository.list_results_for_report = AsyncMock(return_value=[])
    result = await svc.get_report(object(), tenant_id=uuid4())
    assert result.total == result.attempted_count == result.undetermined_count == 1
    assert result.evaluated_count == 0
    assert result.success_rate is None and result.failure_rate is None
    assert result.avg_score is None and result.avg_agent_task_success_rate is None


@pytest.mark.anyio
async def test_unsupported_required_tools_cannot_turn_task_success_into_case_success(monkeypatch):
    class Agent:
        def __init__(self, db): pass
        async def chat(self, **kwargs):
            return {"agent_task_id": str(uuid4()), "answer": "done", "tool_calls": []}
    class CaseSession:
        def __init__(self): self.info = {}
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def commit(self): pass
        async def refresh(self, item): pass
        async def rollback(self): pass
    async def create(db, **fields): return SimpleNamespace(id=uuid4(), created_at=datetime.now(timezone.utc), **fields)
    monkeypatch.setattr(agent_eval, "CustomerServiceAgentService", Agent)
    monkeypatch.setattr(agent_eval, "AgentTaskService", lambda: SimpleNamespace(get_by_id=AsyncMock(return_value=SimpleNamespace(status="success"))))
    monkeypatch.setattr(evaluation_service, "AsyncSessionLocal", CaseSession)
    case = SimpleNamespace(id=uuid4(), case_no="c", case_type="agent", input_json={"message": "hello"}, metadata_json={}, expected_output_json={"required_tools": ["missing"]}, reference_context_json={})
    svc = EvaluationService()
    svc._load_cases = AsyncMock(return_value=[case])
    svc.repository.create_result = AsyncMock(side_effect=create)
    result = await svc._run_agent_unversioned_compat(SimpleNamespace(info={}), payload=AgentEvaluationRunRequest(tenant_id=uuid4(), agent_type="customer_service"))
    assert result.failed_count == 1 and result.success_count == 0
    assert "required_tools" in result.results[0].error_message


@pytest.mark.parametrize("schema", [EvaluationCaseCreate, EvaluationCaseUpdate])
@pytest.mark.parametrize("field", ["required_tools", "expected_tools", "tool_names", "forbidden_tools"])
def test_case_create_and_update_reject_misplaced_expectations(schema, field):
    values = {"tenant_id": uuid4(), "case_no": "test", "name": "test", "case_type": "agent", field: ["tool"]}
    with pytest.raises(ValidationError, match="expected_output_json"):
        schema.model_validate(values)


@pytest.mark.parametrize("schema", [EvaluationCaseCreate, EvaluationCaseUpdate])
def test_nested_expectations_and_business_extensions(schema):
    values = {"tenant_id": uuid4(), "case_no": "test", "name": "test", "case_type": "agent"}
    for expected in ({"required_tools": ["a"]}, {"expected_tools": ["a"], "tool_names": ["b"]}):
        with pytest.raises(ValidationError):
            schema.model_validate({**values, "expected_output_json": expected})
    parsed = schema.model_validate({**values, "other_legacy_root": "preserved compatibility", "expected_output_json": {"expected_tools": ["a"], "metadata": {"campaign": "x"}, "x_custom": "y"}})
    assert agent_expectation_tools(parsed.expected_output_json) == ["a"]


@pytest.mark.parametrize("method", ["post", "patch"])
@pytest.mark.parametrize("extra", [{"required_tools": ["a"]}, {"expected_tools": ["a"]}, {"tool_names": ["a"]}, {"expected_output_json": {"required_tools": ["a"]}}, {"expected_output_json": {"expected_tools": ["a"], "tool_names": ["b"]}}])
def test_case_http_endpoints_reject_misplaced_or_conflicting_expectations(monkeypatch, method, extra):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db.session import get_db_session
    from app.core.auth_dependencies import CurrentUser, require_current_user
    tenant = uuid4()
    async def user(): return CurrentUser(uuid4(), uuid4(), "u", "admin", tenant, "admin")
    async def session(): yield SimpleNamespace(info={})
    app.dependency_overrides[require_current_user] = user
    app.dependency_overrides[get_db_session] = session
    try:
        with TestClient(app) as client:
            path = "/api/v1/evaluations/cases" + ("/" + str(uuid4()) if method == "patch" else "")
            payload = {"tenant_id": str(tenant), "case_no": "xx", "case_type": "agent", "name": "xx", **extra}
            response = getattr(client, method)(path, json=payload)
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()


@pytest.mark.anyio
async def test_comparison_queries_full_target_aggregates_without_detail_limit():
    # Fake DB supplies precomputed mixed datasets; SQL is compiled, not executed.
    targets = {"A": {"total": 120, "success_count": 58, "failed_count": 30, "undetermined_count": 12, "skipped_count": 20, "unknown_count": 0, "avg_score": Decimal("0.6")},
               "B": {"total": 130, "success_count": 80, "failed_count": 20, "undetermined_count": 10, "skipped_count": 20, "unknown_count": 0, "avg_score": Decimal("0.8")}}
    statements = []
    class Result:
        def __init__(self, row): self.row = row
        def mappings(self): return self
        def one(self): return self.row
    async def execute(stmt):
        sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        statements.append(sql)
        assert " LIMIT " not in sql.upper()
        target = next(key for key in targets if f"= '{key}'" in sql)
        row = dict(targets[target])
        for name in ("avg_answer_relevance", "avg_faithfulness", "avg_context_recall", "avg_context_precision", "avg_tool_call_success_rate", "avg_agent_task_success_rate"):
            row[name] = None
        return Result(row)
    db = SimpleNamespace(execute=execute)
    svc = EvaluationService()
    result = await svc._compare_target_ids(db, tenant_id=uuid4(), target_type="agent", target_ids=["A", "B"], run_no=None, metadata_json=None)
    by_id = {item["target_id"]: item for item in result["items"]}
    for key, raw in targets.items():
        item = by_id[key]
        assert item["total"] == item["attempted_count"] + item["skipped_count"]
        assert item["attempted_count"] == item["evaluated_count"] + item["undetermined_count"]
        assert item["evaluated_count"] == item["success_count"] + item["failed_count"]
        assert item["total"] == raw["total"] and item["avg_score"] == float(raw["avg_score"])
        assert item["success_rate"] == raw["success_count"] / item["evaluated_count"]
    assert len(statements) == 2
    assert all("EVALUATION/_OUTCOME/_UNDETERMINED" in sql and "skipped" in sql for sql in statements)


@pytest.mark.anyio
@pytest.mark.parametrize("summaries,expected", [
    ([], None),
    ([("skipped", None, 0, 0, 0, 3)], None),
    ([("undetermined", None, 0, 0, 2, 0)], None),
    ([("null_score", None, 1, 1, 0, 0)], None),
    ([("none_a", None, 0, 0, 2, 0), ("valid", Decimal("0.4"), 1, 0, 0, 0), ("none_b", None, 0, 0, 0, 1)], "valid"),
    ([("low", Decimal("0.2"), 1, 0, 0, 0), ("high", Decimal("0.9"), 1, 0, 0, 0)], "high"),
    ([("first", Decimal("0.5"), 1, 0, 0, 0), ("second", Decimal("0.5"), 1, 0, 0, 0)], "first"),
    ([("none", None, 0, 0, 0, 1), ("negative", Decimal("-2"), 1, 0, 0, 0)], "negative"),
])
async def test_best_target_requires_score_and_preserves_order(summaries, expected):
    service = EvaluationService()
    by_id = {}
    for target, score, success, failed, undetermined, skipped in summaries:
        evaluated = success + failed
        by_id[target] = {"total": evaluated + undetermined + skipped, "attempted_count": evaluated + undetermined,
                         "evaluated_count": evaluated, "success_count": success, "failed_count": failed,
                         "undetermined_count": undetermined, "skipped_count": skipped, "avg_score": score}
    async def summary(db, **kwargs): return by_id[kwargs["target_id"]]
    service.repository.get_report_summary = AsyncMock(side_effect=summary)
    result = await service._compare_target_ids(None, tenant_id=uuid4(), target_type="agent",
        target_ids=[item[0] for item in summaries], run_no=None, metadata_json=None)
    assert result["best_target_id"] == expected
    assert len(result["items"]) == len(summaries)
