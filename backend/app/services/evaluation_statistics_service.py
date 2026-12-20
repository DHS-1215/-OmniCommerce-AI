"""Summarize persisted Evaluation model logs without inferring unrecorded calls."""

from datetime import timedelta
from uuid import UUID

from app.schemas.evaluation_run import CaseStatistics, RecordedModelCall, RunStatistics, UsageSubtotal

MILLISECOND = timedelta(milliseconds=1)


def _usage_subtotal(calls, token_field):
    values = [getattr(call, token_field) for call in calls]
    known = [value for value in values if value is not None and value >= 0]
    return UsageSubtotal(
        known_subtotal=sum(known) if known else None,
        known_call_count=len(known),
        unknown_call_count=len(values) - len(known),
        status="PARTIAL" if known else "UNKNOWN",
        reason="NO_EXPECTED_CALL_REGISTRY" if known else "NO_KNOWN_RECORDED_USAGE",
    )


def _call_statistics(calls):
    successful = sum(call.status == "success" for call in calls)
    failed = sum(call.status in {"failed", "timeout"} for call in calls)
    return {
        "input_tokens": _usage_subtotal(calls, "input_tokens"),
        "output_tokens": _usage_subtotal(calls, "output_tokens"),
        "total_tokens": _usage_subtotal(calls, "total_tokens"),
        "recorded_call_count": len(calls),
        "recorded_success_count": successful,
        "recorded_failure_count": failed,
        "recorded_unknown_count": len(calls) - successful - failed,
    }


def _case_wall_latency(execution):
    if execution.status == "RUNNING":
        return None, "EXECUTION_RUNNING"
    if execution.finished_at is None:
        return None, "MISSING_FINISH_TIME"
    elapsed = execution.finished_at - execution.started_at
    if elapsed.days < 0:
        return None, "CLOCK_ANOMALY"
    return elapsed // MILLISECOND, None


def build_run_statistics(rows, snapshot_cases):
    executions = {}
    for row in rows:
        execution = row[0]
        _, calls = executions.setdefault(execution.id, (execution, []))
        if row.model_call_log_id is not None:
            calls.append(row)

    cases, all_calls, observed_cases = [], [], set()
    for execution, calls in executions.values():
        observed_cases.add(execution.snapshot_case_id)
        all_calls.extend(calls)
        wall_latency, latency_reason = _case_wall_latency(execution)
        cases.append(CaseStatistics(
            snapshot_case_id=execution.snapshot_case_id, case_execution_id=execution.id,
            execution_status=execution.status, case_wall_latency_ms=wall_latency,
            case_wall_latency_reason=latency_reason,
            recorded_calls=[RecordedModelCall.model_validate(call._mapping) for call in calls],
            **_call_statistics(calls),
        ))

    snapshot_ids = [UUID(item["id"]) for item in snapshot_cases]
    missing = [case_id for case_id in snapshot_ids if case_id not in observed_cases]
    cases.extend(CaseStatistics(
        snapshot_case_id=case_id, case_execution_id=None, execution_status=None,
        case_wall_latency_ms=None, case_wall_latency_reason="NO_EXECUTION",
        recorded_calls=[], **_call_statistics([]),
    ) for case_id in missing)
    latency_samples = [case.case_wall_latency_ms for case in cases if case.case_wall_latency_ms is not None]
    return RunStatistics(
        **_call_statistics(all_calls), cases=cases, execution_count=len(executions),
        missing_execution_count=len(missing),
        running_execution_count=sum(case.execution_status == "RUNNING" for case in cases),
        case_wall_latency_sample_count=len(latency_samples),
        avg_case_wall_latency_ms=sum(latency_samples) / len(latency_samples) if latency_samples else None,
        case_wall_latency_reason=None if latency_samples else "NO_VALID_CASE_WALL_LATENCY_SAMPLES",
    )
