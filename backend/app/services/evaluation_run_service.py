"""Persisted runs over the existing EvaluationService evaluators."""

import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import AgentExecutionException, BaseAppException, ExternalServiceException, ModelGatewayException, RagException
from app.core.resource_authorization import principal_for
from app.db.session import AsyncSessionLocal
from app.evaluations.metric_registry import metric_manifest, metric_results
from app.evaluations.metrics import MetricCalculationError
from app.llm.evaluation_context import bind_evaluation_case
from app.models.evaluation import EvaluationCaseExecution, EvaluationDataset, EvaluationDatasetVersion, EvaluationRun
from app.repositories.evaluation_run_repository import EvaluationRunRepository
from app.schemas.evaluation import EvaluationCaseResponse, EvaluationResultResponse, EvaluationRunResponse
from app.schemas.evaluation_run import DatasetVersionView, DatasetView, RunView, RunWithStatisticsView
from app.services.agent_log_transaction import AgentAuditError
from app.services.evaluation_statistics_service import build_run_statistics

logger = logging.getLogger(__name__)


def _error(code, message, status_code=409):
    return BaseAppException(code=code, message=message, status_code=status_code)


def _now():
    return datetime.now(UTC)


def _snapshot(cases):
    return [EvaluationCaseResponse.model_validate(case).model_dump(mode="json")
            for case in sorted(cases, key=lambda item: (item.created_at, str(item.id)))]


def _execution_uncertain(exc: BaseAppException) -> bool:
    if isinstance(exc, ModelGatewayException):
        if exc.code == "MODEL_PROVIDER_AUTH_MISSING":
            return False
        details = exc.data or {}
        return not (exc.code == "MODEL_PROVIDER_HTTP_ERROR"
                    and details.get("status_code") in {400, 401, 403}
                    and not details.get("retry_count"))
    return isinstance(exc, (AgentExecutionException, ExternalServiceException, RagException))


def _request_config(run):
    return {key: value for key, value in run.config.items() if key != "rag_default_top_k"}


# Evaluators can include user/provider text in their returned message. Only
# known, fixed messages and codes are suitable for persisted API diagnostics.
_SAFE_EVALUATOR_ERRORS = {
    "RAG 评测用例缺少 question/query/message": "RAG 评测用例缺少 question/query/message",
    "Agent 评测用例缺少 message/question/query": "Agent 评测用例缺少 message/question/query",
    "EVALUATION_TOOL_FORBIDDEN": "EVALUATION_TOOL_FORBIDDEN: Evaluation tool is not permitted",
    "EVALUATION_EXPECTATION_MISMATCH": "EVALUATION_EXPECTATION_MISMATCH: Agent output did not meet case expectations",
    "EVALUATION_OUTCOME_UNDETERMINED": "EVALUATION_OUTCOME_UNDETERMINED: Evaluation outcome could not be determined",
    "AGENT_EXECUTION_FAILED": "AGENT_EXECUTION_FAILED: Agent execution failed",
}


def _safe_evaluator_error(message):
    if message in _SAFE_EVALUATOR_ERRORS:
        return _SAFE_EVALUATOR_ERRORS[message]
    for code in ("EVALUATION_TOOL_FORBIDDEN", "EVALUATION_EXPECTATION_MISMATCH",
                 "EVALUATION_OUTCOME_UNDETERMINED", "AGENT_EXECUTION_FAILED"):
        if message.startswith(code + ":"):
            return _SAFE_EVALUATOR_ERRORS[code]
    return "EVALUATION_CASE_FAILED: Evaluator reported a failure"


def _safe_result_payload(response):
    """Persist only enumerated, non-sensitive status fields."""
    if not isinstance(response, dict):
        return None
    payload = {}
    status = response.get("agent_execution_status")
    if status in ("success", "failed", "handoff"):
        payload["agent_execution_status"] = status
    code = response.get("error_code")
    if code in ("EVALUATION_TOOL_FORBIDDEN", "EVALUATION_EXPECTATION_MISMATCH",
                "EVALUATION_OUTCOME_UNDETERMINED", "AGENT_EXECUTION_FAILED"):
        payload["error_code"] = code
    return payload or None


def _summary_response(value):
    """Exclude tool payloads and untrusted diagnostic/credential fields."""
    if isinstance(value, list):
        return [_summary_response(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        normalized = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", str(key))
        normalized = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", normalized)
        normalized = re.sub(r"[^a-zA-Z0-9]+", "_", normalized).strip("_").lower()
        compact = normalized.replace("_", "")
        tokens = normalized.split("_")
        if (normalized.startswith("tool_") or normalized == "arguments"
                or any(term in compact for term in ("authorization", "apikey", "token", "password", "secret"))):
            result[key] = "[omitted]"
        elif normalized == "error_code":
            allowed = _safe_result_payload({"error_code": item})
            result[key] = allowed["error_code"] if allowed else "[omitted]"
        elif (any(token in {"error", "exception", "traceback", "stacktrace"} for token in tokens)
              or any(left == "stack" and right == "trace" for left, right in zip(tokens, tokens[1:]))):
            result[key] = "[omitted]"
        else:
            result[key] = _summary_response(item)
    return result


class EvaluationRunService:
    def __init__(self, evaluation, *, session_factory=None):
        self.evaluation = evaluation
        self.repo = EvaluationRunRepository()
        self.session_factory = session_factory or AsyncSessionLocal

    async def _get(self, db, model, tenant, identifier):
        row = await self.repo.get(db, model, tenant, identifier)
        if row is None:
            raise _error("EVALUATION_RESOURCE_NOT_FOUND", "Evaluation resource not found", 404)
        return row

    async def create_dataset(self, caller, tenant, name):
        principal_for(caller, tenant, write=True)
        async with self.session_factory() as db, db.begin():
            dataset = EvaluationDataset(tenant_id=tenant, name=name)
            db.add(dataset)
            await db.flush()
            return DatasetView.model_validate(dataset)

    async def get_dataset(self, caller, tenant, dataset_id):
        principal_for(caller, tenant)
        async with self.session_factory() as db:
            return DatasetView.model_validate(await self._get(db, EvaluationDataset, tenant, dataset_id))

    async def create_version(self, caller, tenant, dataset_id, case_ids):
        principal_for(caller, tenant, write=True)
        if len(set(case_ids)) != len(case_ids):
            raise _error("EVALUATION_DUPLICATE_CASE", "Case IDs must be unique", 422)
        async with self.session_factory() as db, db.begin():
            cases = await self.evaluation.repository.list_cases_by_ids(db, tenant_id=tenant, case_ids=case_ids)
            if len(cases) != len(case_ids):
                raise _error("EVALUATION_CASE_NOT_FOUND", "One or more cases are unavailable", 404)
            return DatasetVersionView.model_validate(await self._publish(db, tenant, dataset_id, cases))

    async def _publish(self, db, tenant, dataset_id, cases):
        number = await self.repo.next_version(db, tenant, dataset_id)
        if number is None:
            raise _error("EVALUATION_RESOURCE_NOT_FOUND", "Evaluation dataset not found", 404)
        snapshot = _snapshot(cases)
        content = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        version = EvaluationDatasetVersion(
            tenant_id=tenant, dataset_id=dataset_id, number=number, cases=snapshot,
            content_hash=hashlib.sha256(content).hexdigest(),
        )
        db.add(version)
        await db.flush()
        return version

    async def get_version(self, caller, tenant, dataset_id, version_id):
        principal_for(caller, tenant)
        async with self.session_factory() as db:
            version = await self._get(db, EvaluationDatasetVersion, tenant, version_id)
            if version.dataset_id != dataset_id:
                raise _error("EVALUATION_RESOURCE_NOT_FOUND", "Evaluation version not found", 404)
            return DatasetVersionView.model_validate(version)

    def _new_run(self, version, owner, config, *, key=None, run_no=None):
        identifier = uuid4()
        if config["kind"] == "rag":
            config = {**config, "rag_default_top_k": self.evaluation.rag_evaluator.knowledge_service.settings.rag_top_k}
        return EvaluationRun(
            id=identifier, tenant_id=version.tenant_id, dataset_id=version.dataset_id,
            dataset_version_id=version.id, created_by=owner, idempotency_key=key,
            run_no=run_no or str(identifier), status="PENDING", total=len(version.cases),
            config=config, metric_manifest=metric_manifest(config["kind"]),
        )

    def _validate_cases(self, version, config):
        allowed = {"rag"} if config["kind"] == "rag" else {
            "agent", self.evaluation._agent_case_type(config["agent_type"]),
        }
        if not version.cases or any(case["case_type"] not in allowed for case in version.cases):
            raise _error("EVALUATION_CASE_TYPE_MISMATCH", "Dataset version does not match the evaluator", 422)

    async def create_run(self, caller, payload):
        tenant = payload.tenant_id
        actor = principal_for(caller, tenant, write=True)
        config = payload.model_dump(mode="json", include={"kind", "agent_type", "top_k", "target_id"})
        async with self.session_factory() as db:
            try:
                async with db.begin():
                    version = await self._get(db, EvaluationDatasetVersion, tenant, payload.dataset_version_id)
                    self._validate_cases(version, config)
                    run = self._new_run(version, actor.user_id, config, key=payload.idempotency_key)
                    db.add(run)
                    await db.flush()
                    return RunView.model_validate(run)
            except IntegrityError:
                prior = await self.repo.by_key(db, tenant, actor.user_id, payload.idempotency_key)
                if prior is None:
                    raise
                if prior.dataset_version_id != payload.dataset_version_id or _request_config(prior) != config:
                    raise _error("EVALUATION_IDEMPOTENCY_CONFLICT", "Key already used for a different run")
                return RunView.model_validate(prior)

    async def get_run(self, caller, tenant, run_id, *, include_statistics=False):
        principal_for(caller, tenant)
        async with self.session_factory() as db:
            run = await self._get(db, EvaluationRun, tenant, run_id)
            view = RunView.model_validate(run)
            if not include_statistics:
                return view
            version = await self._get(db, EvaluationDatasetVersion, tenant, run.dataset_version_id)
            rows = await self.repo.statistics_rows(db, tenant, run_id)
            return RunWithStatisticsView(
                **view.model_dump(), statistics=build_run_statistics(rows, version.cases),
            )

    async def get_run_results(self, caller, tenant, run_id):
        principal_for(caller, tenant)
        async with self.session_factory() as db:
            await self._get(db, EvaluationRun, tenant, run_id)
            return [EvaluationResultResponse.model_validate(row) for row in await self.repo.results(db, tenant, run_id)]

    async def start_run(self, caller, tenant, run_id, request_id=None):
        actor = principal_for(caller, tenant, write=True)
        async with self.session_factory() as db, db.begin():
            run = await self._get(db, EvaluationRun, tenant, run_id)
            if run.created_by != actor.user_id:
                raise _error("EVALUATION_START_FORBIDDEN", "Only the run owner may start it", 403)
            if run.status == "RUNNING":
                raise _error("EVALUATION_RUN_ALREADY_RUNNING", "Run has already been started")
            if run.status != "PENDING":
                return RunView.model_validate(run)
            if run.metric_manifest != metric_manifest(run.config["kind"]):
                raise _error("EVALUATION_METRIC_VERSION_UNAVAILABLE", "Create a run with the current metric definitions")
            version = await self._get(db, EvaluationDatasetVersion, tenant, run.dataset_version_id)
            cases, config, manifest, run_no = version.cases, run.config, run.metric_manifest, run.run_no
            claimed = await self.repo.transition(db, tenant, run_id, "PENDING", status="RUNNING", started_at=_now())
            if not claimed:
                raise _error("EVALUATION_RUN_ALREADY_STARTED", "Run has already been started")

        for snapshot in cases:
            await self._execute_case(caller, tenant, run_id, run_no, snapshot, config, manifest, request_id)

        async with self.session_factory() as db, db.begin():
            run = await self._get(db, EvaluationRun, tenant, run_id)
            if run.unknown_count:
                status, reason = "UNKNOWN", "case_outcome_unknown"
            elif not run.failed_count:
                status, reason = "COMPLETED", None
            elif run.success_count:
                status, reason = "PARTIAL_FAILED", "one_or_more_cases_failed"
            else:
                status, reason = "FAILED", "all_cases_failed"
            await self.repo.transition(db, tenant, run_id, "RUNNING", status=status,
                                       completed_at=_now(), error_summary=reason)
            await db.refresh(run)
            return RunView.model_validate(run)

    async def _execute_case(self, caller, tenant, run_id, run_no, snapshot, config, manifest, request_id):
        kind, agent_type = config["kind"], config.get("agent_type")
        evaluator = self.evaluation.rag_evaluator if kind == "rag" else self.evaluation.agent_evaluator
        if kind == "rag":
            options = {"top_k": config.get("top_k") or snapshot["input_json"].get("top_k") or config["rag_default_top_k"]}
        else:
            options = {"agent_type": agent_type}
        case_id = UUID(snapshot["id"])
        case = SimpleNamespace(**{**snapshot, "id": case_id, "tenant_id": tenant})
        execution_id = uuid4()
        async with self.session_factory() as db, db.begin():
            db.add(EvaluationCaseExecution(
                id=execution_id, tenant_id=tenant, run_id=run_id, snapshot_case_id=case_id,
                status="RUNNING", started_at=_now(),
            ))
        async with self.session_factory() as db:
            db.info.update(caller.info)
            response, values, latency = None, {}, None
            outcome, reason, audit_error, metric_failed = "success", None, None, False
            try:
                with bind_evaluation_case(tenant, execution_id):
                    response, values, latency, message = await evaluator.run_case(
                        db, case=case, tenant_id=tenant, request_id=request_id, **options,
                    )
                if message:
                    if message.startswith("EVALUATION_OUTCOME_UNDETERMINED:"):
                        outcome, reason = "unknown", _safe_evaluator_error(message)
                    else:
                        outcome, reason = "failed", _safe_evaluator_error(message)
            except AgentAuditError as exc:
                await db.rollback()
                outcome, reason, audit_error = "unknown", "agent_audit_failed", exc
            except MetricCalculationError:
                await db.rollback()
                outcome, reason, metric_failed = "failed", "metric_calculation_failed", True
            except BaseAppException as exc:
                await db.rollback()
                outcome = "unknown" if _execution_uncertain(exc) else "failed"
                reason = "case_execution_unknown" if outcome == "unknown" else "case_execution_failed"
            except Exception:
                await db.rollback()
                outcome, reason = "unknown", "case_execution_unknown"

            if outcome == "unknown":
                reason = "EVALUATION_OUTCOME_UNDETERMINED: " + reason.removeprefix("EVALUATION_OUTCOME_UNDETERMINED: ")
            metric_fields = {item["metric_id"]: values.get(item["metric_id"]) for item in manifest}
            try:
                from app.services.evaluation_service import _truncate
                metadata = {
                    **(config.get("metadata_json") or {}),
                    "case_no": case.case_no,
                    "case_type": case.case_type,
                    "runner": "RagEvaluator" if kind == "rag" else "AgentEvaluator",
                }
                if kind == "agent":
                    metadata["agent_type"] = agent_type
                execution = await self._get(db, EvaluationCaseExecution, tenant, execution_id)
                execution.status = "SUCCEEDED" if outcome == "success" else outcome.upper()
                execution.finished_at = _now()
                await self.evaluation.repository.create_result(
                    db, tenant_id=tenant, case_id=case_id, run_id=run_id, snapshot_case_id=case_id,
                    case_execution_id=execution_id,
                    run_no=run_no, request_id=request_id, execution_status=outcome.upper(),
                    target_type="rag" if kind == "rag" else self.evaluation._agent_case_type(agent_type),
                    target_id=config.get("target_id") or agent_type or "knowledge_ask",
                    status="failed" if outcome == "unknown" else outcome, error_message=reason,
                    latency_ms=latency, result_payload=_safe_result_payload(response),
                    input_summary=_truncate(case.input_json),
                    output_summary=_truncate(_summary_response(response)),
                    metrics_json=values.get("metrics_json"), **metric_fields,
                    metric_results=metric_results(manifest, values, case_status=outcome, calculation_failed=metric_failed),
                    metadata_json=metadata,
                )
                counters = {"success": EvaluationRun.success_count, "failed": EvaluationRun.failed_count,
                            "unknown": EvaluationRun.unknown_count}
                if not await self.repo.increment(db, tenant, run_id, counters[outcome]):
                    raise _error("EVALUATION_RUN_STATE_CONFLICT", "Run is no longer executing")
                if audit_error is not None:
                    await self.repo.transition(db, tenant, run_id, "RUNNING", status="UNKNOWN",
                                               completed_at=_now(), error_summary="agent_audit_failed")
                await db.commit()
            except Exception:
                await db.rollback()
                # An uncertain commit may already have finalized the execution.
                # Preserve any terminal state and propagate the original error.
                try:
                    async with self.session_factory() as recovery, recovery.begin():
                        await recovery.execute(
                            update(EvaluationCaseExecution)
                            .where(EvaluationCaseExecution.id == execution_id,
                                   EvaluationCaseExecution.tenant_id == tenant,
                                   EvaluationCaseExecution.status == "RUNNING")
                            .values(status="UNKNOWN", finished_at=_now())
                        )
                except Exception:
                    logger.warning("Unable to finalize evaluation execution %s", execution_id)
                raise
            if audit_error is not None:
                raise audit_error

    async def execute_legacy(self, caller, payload, request_id, *, kind, idempotency_key=None):
        """Keep the existing synchronous routes and response while freezing their inputs."""
        tenant = payload.tenant_id
        actor = principal_for(caller, tenant, write=True)
        config = payload.model_dump(mode="json", include={"agent_type", "top_k", "target_id", "metadata_json"})
        config["kind"] = kind
        target_type = "rag" if kind == "rag" else self.evaluation._agent_case_type(config["agent_type"])
        if idempotency_key is not None:
            if not re.fullmatch(r"[!-~]{1,128}", idempotency_key):
                raise _error("EVALUATION_INVALID_IDEMPOTENCY_KEY", "Invalid Idempotency-Key", 422)
            config["legacy_selection"] = payload.model_dump(mode="json", include={"case_ids", "run_no"})
        try:
            run_id = await self._create_legacy_run(payload, actor.user_id, config, target_type, idempotency_key)
        except IntegrityError:
            if idempotency_key is None:
                raise
            async with self.session_factory() as db:
                prior = await self.repo.by_key(db, tenant, actor.user_id, idempotency_key)
                if prior is None:
                    raise
                if _request_config(prior) != config:
                    raise _error("EVALUATION_IDEMPOTENCY_CONFLICT", "Key already used for a different run")
                run_id = prior.id

        view = await self.start_run(caller, tenant, run_id, request_id)
        async with self.session_factory() as db:
            rows = await self.repo.results(db, tenant, run_id)
            results = [EvaluationResultResponse.model_validate(row) for row in rows]
        evaluated = view.success_count + view.failed_count
        return EvaluationRunResponse(
            run_no=view.run_no, target_type=target_type, total=view.total,
            success_count=view.success_count, failed_count=view.failed_count,
            attempted_count=len(results), evaluated_count=evaluated, undetermined_count=view.unknown_count,
            success_rate=view.success_count / evaluated if evaluated else None,
            failure_rate=view.failed_count / evaluated if evaluated else None, results=results,
        )

    async def _create_legacy_run(self, payload, owner, config, target_type, key):
        tenant = payload.tenant_id
        async with self.session_factory() as db, db.begin():
            if key is not None:
                prior = await self.repo.by_key(db, tenant, owner, key)
                if prior is not None:
                    if _request_config(prior) != config:
                        raise _error("EVALUATION_IDEMPOTENCY_CONFLICT", "Key already used for a different run")
                    return prior.id
            cases = await self.evaluation._load_cases(
                db, tenant_id=tenant, case_ids=payload.case_ids, case_type=target_type,
            )
            if not cases and config["kind"] == "agent" and payload.case_ids is None:
                cases = await self.evaluation.repository.list_active_cases_by_type(db, tenant_id=tenant, case_type="agent")
            if not cases:
                raise _error("EVALUATION_CASE_EMPTY", "No evaluation cases available", 404)
            dataset = EvaluationDataset(tenant_id=tenant, name="Legacy API run inputs")
            db.add(dataset)
            await db.flush()
            version = await self._publish(db, tenant, dataset.id, cases)
            self._validate_cases(version, config)
            run = self._new_run(version, owner, config, key=key, run_no=payload.run_no)
            db.add(run)
            await db.flush()
            return run.id
