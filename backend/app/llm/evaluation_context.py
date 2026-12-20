"""Bind server-side Case identity across existing Agent and RAG call chains."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID

from app.core.exceptions import ModelGatewayException


@dataclass
class _CaseScope:
    tenant_id: UUID
    execution_id: UUID
    active: bool = True


_scope: ContextVar[_CaseScope | None] = ContextVar("model_evaluation_case", default=None)


@contextmanager
def bind_evaluation_case(tenant_id: UUID, execution_id: UUID):
    scope = _CaseScope(tenant_id, execution_id)
    token = _scope.set(scope)
    try:
        yield
    finally:
        scope.active = False
        _scope.reset(token)


def bind_model_request(request):
    scope = _scope.get()
    if scope is None:
        return request
    if (not scope.active or request.tenant_id != scope.tenant_id
            or request.evaluation_case_execution_id not in (None, scope.execution_id)):
        raise ModelGatewayException(code="MODEL_EVALUATION_CONTEXT_INVALID",
                                    message="Invalid model evaluation context")
    bound = request.model_copy()
    bound._evaluation_case_execution_id = scope.execution_id
    return bound
