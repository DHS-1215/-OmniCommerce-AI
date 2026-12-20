"""Case transaction contract using a fake session and repository."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.schemas.evaluation import AgentEvaluationRunRequest
from app.services import evaluation_service as module


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("persist_failure", [False, True])
async def test_independent_case_results_survive_later_failure(monkeypatch, persist_failure):
    tenant = uuid4()
    cases = [SimpleNamespace(id=uuid4(), case_no=str(i), case_type="agent_customer_service",
                             input_json={}, metadata_json={}) for i in range(2)]
    sessions = []
    persisted = []

    class CaseSession:
        def __init__(self):
            self.info = {}
            self.pending = None
            self.closed = False
            sessions.append(self)

        async def __aenter__(self): return self
        async def __aexit__(self, *args): self.closed = True
        async def commit(self):
            if persist_failure and len(sessions) == 2:
                raise ValueError("commit failed")
            persisted.append(self.pending)
        async def rollback(self): self.pending = None
        async def refresh(self, item): pass

    async def create_result(db, **fields):
        db.pending = SimpleNamespace(id=uuid4(), created_at=datetime.now(timezone.utc), **fields)
        return db.pending

    monkeypatch.setattr(module, "AsyncSessionLocal", CaseSession)
    service = module.EvaluationService()
    service._load_cases = AsyncMock(return_value=cases)
    service.repository.create_result = AsyncMock(side_effect=create_result)
    service.agent_evaluator.run_case = AsyncMock(side_effect=[({}, {}, 1, None), ValueError("case failed")])
    business = SimpleNamespace(info={"principal": "verified"}, commit=AsyncMock(), rollback=AsyncMock())
    payload = AgentEvaluationRunRequest(tenant_id=tenant, agent_type="customer_service")
    if persist_failure:
        with pytest.raises(ValueError, match="commit failed"):
            await service._run_agent_unversioned_compat(business, payload=payload)
        assert len(persisted) == 1
    else:
        result = await service._run_agent_unversioned_compat(business, payload=payload)
        assert (result.success_count, result.failed_count) == (1, 1)
        assert [item.status for item in persisted] == ["success", "failed"]
    assert all(s.closed and s.info == business.info for s in sessions)
    business.commit.assert_not_awaited()
    business.rollback.assert_not_awaited()
