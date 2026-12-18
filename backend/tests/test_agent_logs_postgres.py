"""Only run in a new, attested WS-01 PostgreSQL Case."""
import asyncio
import os
import time
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from app.db.session import AsyncSessionLocal, AuditSessionLocal, audit_engine, engine
from app.models.user import UserProfile
from app.services.agent_log_transaction import AgentAuditError, AgentLogSessionFactory
from app.services.agent_task_service import AgentTaskService
from app.services.agent_step_log_service import AgentStepLogService
from app.services.tool_call_log_service import ToolCallLogService


async def verify_identity(db, case):
    row = (await db.execute(text("""SELECT current_database(), current_user, d.oid, d.datdba,
        r.oid, shobj_description(d.oid, 'pg_database'), has_schema_privilege('app','CREATE'),
        (SELECT version_num FROM app.alembic_version)
        FROM pg_database d JOIN pg_roles r ON r.rolname=current_user
        WHERE d.datname=current_database()"""))).one()
    assert tuple(row) == (case.database, case.role, case.database_oid,
                          int(os.environ['WS01_CASE_OWNER_OID']), case.role_oid,
                          f'ws01:{case.run}:{case.case}', False, 'e13_create_auth_account')


def test_agent_isolation_and_foreign_keys(case_client, ws02_case):
    tenant = UUID(case_client.tenant)
    async def scenario():
        assert AgentLogSessionFactory is AuditSessionLocal
        assert audit_engine.sync_engine.pool is not engine.sync_engine.pool
        async with AuditSessionLocal() as audit:
            await verify_identity(audit, ws02_case)
        async with AsyncSessionLocal() as business:
            await verify_identity(business, ws02_case)
            name = 'agent_pending_' + uuid4().hex
            profile = UserProfile(tenant_id=tenant, user_no=name)
            business.add(profile)
            await business.flush()
            task = await AgentTaskService().create_task(tenant_id=tenant, agent_type='customer_service',
                                                         session_id='isolated', input_summary='test')
            step = await AgentStepLogService().create_step(tenant_id=tenant, agent_task_id=task.id,
                                                           step_name='test', step_order=1)
            log = await ToolCallLogService().create_tool_call_log(tenant_id=tenant, agent_task_id=task.id,
                agent_step_log_id=step.id, tool_name='read', tool_type='test')
            async with AsyncSessionLocal() as reader:
                await verify_identity(reader, ws02_case)
                row = (await reader.execute(text('''SELECT
                    (SELECT count(*) FROM app.user_profile WHERE id=:profile),
                    (SELECT count(*) FROM app.agent_task WHERE id=:task),
                    (SELECT count(*) FROM app.agent_step_log WHERE id=:step AND agent_task_id=:task),
                    (SELECT count(*) FROM app.tool_call_log WHERE id=:log AND agent_task_id=:task AND agent_step_log_id=:step)'''),
                    dict(profile=profile.id, task=task.id, step=step.id, log=log.id))).one()
                assert tuple(row) == (0, 1, 1, 1)
            await business.rollback()
            async with AsyncSessionLocal() as reader:
                assert await reader.scalar(text('SELECT count(*) FROM app.user_profile WHERE id=:id'), {'id': profile.id}) == 0
                assert await reader.scalar(text('SELECT count(*) FROM app.tool_call_log WHERE id=:id'), {'id': log.id}) == 1
            print('AGENT_ISOLATION pending_task_step_tool=0,1,1,1 after_rollback=0,1')
        missing = uuid4()
        with pytest.raises(AgentAuditError) as failure:
            await AgentStepLogService().create_step(tenant_id=tenant, agent_task_id=missing, step_name='invalid', step_order=1)
        assert isinstance(failure.value.__cause__, DBAPIError)
        with pytest.raises(AgentAuditError) as failure:
            await ToolCallLogService().create_tool_call_log(tenant_id=tenant, agent_task_id=task.id,
                agent_step_log_id=uuid4(), tool_name='bad_fk', tool_type='test')
        assert isinstance(failure.value.__cause__, DBAPIError)
        async with AsyncSessionLocal() as reader:
            assert await reader.scalar(text("SELECT count(*) FROM app.agent_step_log WHERE agent_task_id=:id"), {'id': missing}) == 0
            assert await reader.scalar(text("SELECT count(*) FROM app.tool_call_log WHERE tool_name='bad_fk' AND agent_task_id=:id"), {'id': task.id}) == 0
        print('AGENT_FOREIGN_KEYS valid_and_invalid_verified')
    case_client.portal.call(scenario)


def test_log_constraint_failure_preserves_business(case_client, ws02_case):
    tenant = UUID(case_client.tenant)
    async def scenario():
        async with AsyncSessionLocal() as business:
            await verify_identity(business, ws02_case)
            profile = UserProfile(tenant_id=tenant, user_no='agent_failure_'+uuid4().hex)
            business.add(profile)
            await business.flush()
            with pytest.raises(AgentAuditError) as failure:
                await AgentTaskService().create_task(tenant_id=tenant, agent_type='x'*65,
                                                    session_id='failure', input_summary='test')
            assert isinstance(failure.value.__cause__, DBAPIError)
            assert await business.scalar(text('SELECT 1')) == 1
            await business.commit()
            async with AsyncSessionLocal() as reader:
                await verify_identity(reader, ws02_case)
                assert await reader.scalar(text('SELECT count(*) FROM app.user_profile WHERE id=:id'), {'id': profile.id}) == 1
                assert await reader.scalar(text("SELECT count(*) FROM app.agent_task WHERE session_id='failure' AND tenant_id=:tenant"), {'tenant': tenant}) == 0
        print('AGENT_FAILURE business_committed=1 invalid_log=0')
    case_client.portal.call(scenario)


def test_pool_concurrency(case_client, ws02_case):
    tenant = UUID(case_client.tenant)
    pool = engine.sync_engine.pool
    size, overflow, timeout = pool.size(), pool._max_overflow, pool._timeout
    capacity = size + overflow
    assert size > 1 and 1 < capacity <= 30 and timeout > 0
    counts = dict(checkout=0, checkin=0, connect=0, close=0)
    handlers = {}
    for name in counts:
        def count(*args, name=name):
            counts[name] += 1
        handlers[name] = count
        event.listen(engine.sync_engine, name, count)

    async def wave(n, deadline):
        gate = asyncio.Event()
        ready = 0
        async def worker(index):
            nonlocal ready
            async with AsyncSessionLocal() as business:
                await verify_identity(business, ws02_case)
                ready += 1
                if ready == n:
                    gate.set()
                await gate.wait()
                task = await AgentTaskService().create_task(tenant_id=tenant, agent_type='shopping_guide',
                    session_id=f'pool_{n}_{index}', input_summary='pool')
                step = await AgentStepLogService().create_step(tenant_id=tenant, agent_task_id=task.id,
                    step_name='pool', step_order=1)
                await ToolCallLogService().create_tool_call_log(tenant_id=tenant, agent_task_id=task.id,
                    agent_step_log_id=step.id, tool_name='pool', tool_type='test')
        start = time.perf_counter()
        tasks = [asyncio.create_task(worker(i)) for i in range(n)]
        try:
            await asyncio.wait_for(asyncio.gather(*tasks), deadline)
            result = 'PASS'
        except TimeoutError:
            result = 'TIMEOUT'
            await asyncio.gather(*tasks, return_exceptions=True)
        elapsed = round(time.perf_counter()-start, 2)
        assert pool.checkedout() == 0
        print('AGENT_POOL_WAVE', n, result, 'seconds', elapsed, 'checkedout', pool.checkedout(), flush=True)
        return result

    async def scenario():
        print('AGENT_POOL_CONFIG', 'size', size, 'overflow', overflow, 'timeout', timeout,
              'pre_ping', pool._pre_ping, 'capacity', capacity, flush=True)
        for n in sorted(set([2, min(size, capacity-1)])):
            assert await wave(n, 12) == 'PASS'
        result = await wave(capacity, 4)
        print('AGENT_POOL_BOUNDARY', capacity, result, flush=True)
        assert counts['checkout'] == counts['checkin'] and pool.checkedout() == 0
        print('AGENT_POOL_EVENTS', counts, flush=True)
        assert result == 'PASS', 'business sessions occupied all pool connections while independent logs waited'
    try:
        case_client.portal.call(scenario)
    finally:
        for name, handler in handlers.items():
            event.remove(engine.sync_engine, name, handler)
