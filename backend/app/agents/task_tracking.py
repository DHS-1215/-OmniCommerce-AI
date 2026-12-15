"""Per-invocation Task tracking for workflow exceptions."""
from app.services.agent_log_transaction import AgentAuditError


class TrackedTaskService:
    def __init__(self, service):
        self.service = service
        self.task = None

    async def create_task(self, **kwargs):
        self.task = await self.service.create_task(**kwargs)
        return self.task

    def __getattr__(self, name):
        return getattr(self.service, name)


async def invoke_workflow(workflow, state, tracker):
    try:
        return await workflow.ainvoke(state)
    except Exception as original:
        if tracker.task is not None:
            try:
                task = await tracker.service.get_by_id(tenant_id=tracker.task.tenant_id, task_id=tracker.task.id)
                if task is None:
                    raise AgentAuditError("Agent task missing after workflow error")
                if task.status == "running":
                    await tracker.service.mark_failed(task=task, error_message=f"Workflow failed: {type(original).__name__}")
            except Exception as audit_error:
                if isinstance(original, AgentAuditError):
                    original.add_note(f"Terminal audit after workflow error failed: {type(audit_error).__name__}")
                    raise original
                failure = AgentAuditError("Agent terminal audit after workflow failure failed")
                failure.add_note(f"Terminal audit error: {type(audit_error).__name__}: {audit_error}")
                raise failure from original
        raise
