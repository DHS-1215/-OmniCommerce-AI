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
    row = {"total": 3, "success_count": 1, "failed_count": 1, "undetermined_count": 1,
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
    rows = [SimpleNamespace(target_id="t", status="success", score=Decimal("0.8"), error_message=None),
            SimpleNamespace(target_id="t", status="failed", score=Decimal("0.2"), error_message="error"),
            SimpleNamespace(target_id="t", status="failed", score=Decimal("0"), error_message="EVALUATION_OUTCOME_UNDETERMINED: handoff"),
            SimpleNamespace(target_id="t", status="success", score=None, error_message=None)]
    svc = EvaluationService()
    svc.get_report = AsyncMock(return_value=SimpleNamespace(items=rows))
    result = await svc._compare_target_ids(None, tenant_id=uuid4(), target_type="agent", target_ids=["t"], run_no=None, metadata_json=None)
    item = result["items"][0]
    assert (item["attempted_count"], item["evaluated_count"], item["undetermined_count"]) == (4, 3, 1)
    assert (item["success_count"], item["failed_count"]) == (2, 1)
    assert item["avg_score"] == 0.5
    assert item["success_rate"] == 2 / 3 and item["failure_rate"] == 1 / 3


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
    result = await svc.run_agent_evaluation(SimpleNamespace(info={}), payload=AgentEvaluationRunRequest(tenant_id=uuid4(), agent_type="customer_service"))
    assert (result.total, result.attempted_count, result.evaluated_count, result.success_count, result.failed_count, result.undetermined_count) == (3, 3, 2, 1, 1, 1)
    assert result.results[2].score is None and result.results[2].agent_task_success_rate is None
    assert result.model_dump()["evaluated_count"] == 2
    assert result.success_rate == result.failure_rate == 0.5


@pytest.mark.anyio
async def test_report_and_empty_denominator_contract():
    svc = EvaluationService()
    summary = {"total": 1, "attempted_count": 1, "evaluated_count": 0, "undetermined_count": 1,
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
    result = await svc.run_agent_evaluation(SimpleNamespace(info={}), payload=AgentEvaluationRunRequest(tenant_id=uuid4(), agent_type="customer_service"))
    assert result.failed_count == 1 and result.success_count == 0
    assert "required_tools" in result.results[0].error_message
