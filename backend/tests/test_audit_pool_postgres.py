"""Requires a separately authorized, attested WS-01 V3 PostgreSQL Case.

This file is preparation only. Never run against the default DATABASE_URL.
"""
import asyncio
from uuid import UUID, uuid4

from sqlalchemy import event, text

from app.db.session import AsyncSessionLocal, AuditSessionLocal, engine, audit_engine
from app.services.agent_task_service import AgentTaskService
from app.services.model_call_log_service import ModelCallLogService
from app.services.agent_step_log_service import AgentStepLogService
from app.services.tool_call_log_service import ToolCallLogService


def test_business_pool_full_agent_and_model_audits(case_client, ws02_case):
    tenant = UUID(case_client.tenant)
    business_pool, audit_pool = engine.sync_engine.pool, audit_engine.sync_engine.pool
    assert business_pool is not audit_pool
    counts = {name: {'checkout': 0, 'checkin': 0} for name in ('business', 'audit')}
    listeners = []
    for name, sync_engine in (('business', engine.sync_engine), ('audit', audit_engine.sync_engine)):
        for action in ('checkout', 'checkin'):
            def counter(*args, name=name, action=action): counts[name][action] += 1
            event.listen(sync_engine, action, counter)
            listeners.append((sync_engine, action, counter))

    async def run():
        assert business_pool.checkedout() == audit_pool.checkedout() == 0
        capacity = business_pool.size() + business_pool._max_overflow
        assert 1 <= capacity <= 30
        held = []
        try:
            for _ in range(capacity):
                db = AsyncSessionLocal(); held.append(db)
                row = (await db.execute(text('SELECT current_database(), current_user'))).one()
                assert tuple(row) == (ws02_case.database, ws02_case.role)
            assert business_pool.checkedout() == capacity
            async with AuditSessionLocal() as db:
                row = (await db.execute(text('SELECT current_database(), current_user'))).one()
                assert tuple(row) == (ws02_case.database, ws02_case.role)
            async def agent(i):
                return await AgentTaskService().create_task(tenant_id=tenant, agent_type='pool_test',
                    session_id=f'pool_{uuid4().hex}_{i}', input_summary='pool isolation')
            async def model():
                return await ModelCallLogService().create_log(tenant_id=tenant, provider='fake',
                    model_name='fake', model_type='chat', call_type='chat', status='success')
            await asyncio.wait_for(asyncio.gather(*(agent(i) for i in range(3)), model()), timeout=10)
            assert business_pool.checkedout() == capacity
        finally:
            await asyncio.gather(*(db.close() for db in held))
        assert business_pool.checkedout() == audit_pool.checkedout() == 0
        assert all(value['checkout'] == value['checkin'] for value in counts.values())

    try:
        case_client.portal.call(run)
    finally:
        for sync_engine, action, counter in listeners:
            event.remove(sync_engine, action, counter)


def test_real_pool_isolation_transactions_and_cancellation(case_client, ws02_case):
    """Requires the authorized Case: no ordinary DATABASE_URL fallback."""
    tenant = UUID(case_client.tenant)
    pools = {'business': engine.sync_engine.pool, 'audit': audit_engine.sync_engine.pool}
    counts = {name: {'checkout': 0, 'checkin': 0} for name in pools}
    listeners = []
    for name, eng in (('business', engine.sync_engine), ('audit', audit_engine.sync_engine)):
        for action in ('checkout', 'checkin'):
            def count(*args, name=name, action=action): counts[name][action] += 1
            event.listen(eng, action, count)
            listeners.append((eng, action, count))

    async def run():
        from app.models.agent import AgentTask, AgentStepLog, ToolCallLog
        from app.models.llm import ModelCallLog
        from sqlalchemy import select
        assert engine is not audit_engine and pools['business'] is not pools['audit']
        for factory in (AsyncSessionLocal, AuditSessionLocal):
            async with factory() as db:
                row = (await db.execute(text("SELECT current_database(), current_user, "
                    "(SELECT oid::bigint FROM pg_database WHERE datname=current_database()), "
                    "(SELECT oid::bigint FROM pg_roles WHERE rolname=current_user), "
                    "has_schema_privilege('app','CREATE')"))).one()
                assert tuple(row) == (ws02_case.database, ws02_case.role, ws02_case.database_oid, ws02_case.role_oid, False)
        capacity = pools['business'].size() + pools['business']._max_overflow
        held = []
        try:
            for _ in range(capacity):
                db = AsyncSessionLocal(); held.append(db)
                await db.execute(text('SELECT 1'))
            assert pools['business'].checkedout() == capacity
            task = await asyncio.wait_for(AgentTaskService().create_task(tenant_id=tenant, agent_type='pool_test',
                session_id='dual-' + uuid4().hex, input_summary='isolation'), 10)
            step = await asyncio.wait_for(AgentStepLogService().create_step(tenant_id=tenant,
                agent_task_id=task.id, step_name='dual_pool', step_order=1), 10)
            tool = await asyncio.wait_for(ToolCallLogService().create_tool_call_log(tenant_id=tenant,
                agent_task_id=task.id, agent_step_log_id=step.id, tool_name='dual_pool', tool_type='test'), 10)
            model = await asyncio.wait_for(ModelCallLogService().create_log(tenant_id=tenant, provider='fake',
                model_name='fake', model_type='chat', call_type='chat', status='success'), 10)
            async with AuditSessionLocal() as audit:
                for cls, ident in ((AgentTask, task.id), (AgentStepLog, step.id), (ToolCallLog, tool.id), (ModelCallLog, model.id)):
                    assert await audit.scalar(select(cls.id).where(cls.id == ident)) == ident
            assert pools['business'].checkedout() == capacity
        finally:
            await asyncio.gather(*(db.close() for db in held))

        marker = uuid4().hex
        async with AsyncSessionLocal() as business:
            # A local table is unnecessary: a new user row is uncommitted business data.
            from app.models.user import UserProfile
            user = UserProfile(tenant_id=tenant, user_no='dual-' + marker)
            business.add(user); await business.flush()
            user_id = user.id
            committed = await AgentTaskService().create_task(tenant_id=tenant, agent_type='pool_test',
                session_id='tx-' + marker, input_summary='independent audit')
            assert business.in_transaction()
            assert await business.get(UserProfile, user_id) is not None
            await business.rollback()
        async with AsyncSessionLocal() as db:
            assert await db.get(UserProfile, user_id) is None
        async with AuditSessionLocal() as db:
            assert await db.get(AgentTask, committed.id) is not None

        for factory in (AsyncSessionLocal, AuditSessionLocal):
            with pytest.raises(Exception):
                async with factory() as db:
                    await db.execute(text('SELECT 1 / 0'))
            ready = asyncio.Event()
            async def wait_query():
                async with factory() as db:
                    await db.execute(text('SELECT 1'))
                    ready.set()
                    await db.execute(text('SELECT pg_sleep(30)'))
            pending = asyncio.create_task(wait_query())
            await asyncio.wait_for(ready.wait(), 3)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError): await pending
        assert all(pool.checkedout() == 0 for pool in pools.values())
        assert all(value['checkout'] == value['checkin'] for value in counts.values())
        print({'pool_events': counts, 'checkedout': {k: v.checkedout() for k, v in pools.items()}})

    import pytest
    try:
        case_client.portal.call(run)
    finally:
        for eng, action, count in listeners: event.remove(eng, action, count)
