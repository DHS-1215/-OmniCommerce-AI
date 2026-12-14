"""Start each Agent step before its node performs work."""
from functools import wraps

from app.services.agent_log_transaction import AgentAuditError


def audit_node(node, name, order):
    @wraps(node)
    async def wrapped(state):
        service = state["runtime"]["step_log_service"]
        step = await service.create_step(
            tenant_id=state["tenant_id"], agent_task_id=state["agent_task_id"],
            step_name=name, step_order=order, input_summary=(state.get("message") or "")[:500],
            request_id=state.get("request_id"), status="running",
        )
        state["runtime"]["_active_audit_step"] = step
        try:
            return await node(state)
        except AgentAuditError:
            raise
        except Exception as exc:
            await service.mark_failed(step=step, error_message=type(exc).__name__)
            raise
        finally:
            state["runtime"].pop("_active_audit_step", None)
    return wrapped
