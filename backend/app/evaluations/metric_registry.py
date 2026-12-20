"""Versioned descriptions for the existing deterministic calculators.

Change definition_version when a metric definition changes, and
calculator_version when its calculation semantics change. Runs freeze the
manifest and results store the versions actually used.
"""

DEFINITIONS = {
    "score": "Mean of available component scores",
    "answer_relevance": "Lexical overlap with the reference text",
    "faithfulness": "Lexical support proxy from the reference context",
    "context_recall": "Reference coverage by citations or lexical overlap",
    "context_precision": "Citation relevance proxy",
    "tool_call_success_rate": "Successful calls among countable tool calls",
    "agent_task_success_rate": "Fraction of configured task checks met",
}


def metric_manifest(kind: str) -> list[dict]:
    return [
        {"metric_id": key, "definition_version": "1", "calculator_version": "1", "definition": definition}
        for key, definition in DEFINITIONS.items()
        if kind == "agent" or key not in {"tool_call_success_rate", "agent_task_success_rate"}
    ]


def metric_results(manifest: list[dict], values: dict, *, case_status: str,
                   calculation_failed: bool = False) -> list[dict]:
    results = []
    for item in manifest:
        value = values.get(item["metric_id"])
        if case_status == "unknown":
            status, reason = "UNKNOWN", "case_outcome_unknown"
        elif calculation_failed:
            status, reason = "FAILED", "calculator_failed"
        elif value is not None:
            status, reason = "SUCCEEDED", None
        elif case_status == "failed":
            status, reason = "NOT_EVALUATED", "case_failed_before_metric_available"
        else:
            status, reason = "NOT_EVALUATED", "no_applicable_value"
        results.append({**item, "status": status, "reason": reason,
                        "value": float(value) if status == "SUCCEEDED" else None})
    return results
