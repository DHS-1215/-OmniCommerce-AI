from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.agents.shopping_guide.nodes import finalize_task_node as shopping_finalize
from app.agents.operation_copilot.nodes import finalize_task_node as operation_finalize
from app.services.agent_log_transaction import AgentAuditError


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.mark.anyio
@pytest.mark.parametrize('finalize', [shopping_finalize, operation_finalize])
async def test_mismatched_task_id_fails_before_update(finalize):
    service = SimpleNamespace(mark_success=AsyncMock(), mark_failed=AsyncMock())
    state = {'tenant_id': uuid4(), 'agent_task_id': uuid4(), 'message': 'test',
             'runtime': {'agent_task_service': service, 'agent_task': SimpleNamespace(id=uuid4())}}
    with pytest.raises(AgentAuditError) as caught:
        await finalize(state)
    assert caught.value.code == 'AGENT_AUDIT_PERSISTENCE_FAILED'
    service.mark_success.assert_not_awaited()
    service.mark_failed.assert_not_awaited()
