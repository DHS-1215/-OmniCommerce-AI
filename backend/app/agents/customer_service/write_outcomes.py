"""Per-request write outcomes, shared with workflow child tasks."""
from contextvars import ContextVar

write_outcomes = ContextVar("customer_service_write_outcomes", default=None)


def record_outcome(result):
    outcomes = write_outcomes.get()
    if outcomes is not None and result.business_commit_status is not None:
        outcomes.append({"tool_name": result.tool_name,
                         "business_commit_status": result.business_commit_status,
                         "success": result.success, "error_code": result.error_code,
                         "error_message": result.error_message})
