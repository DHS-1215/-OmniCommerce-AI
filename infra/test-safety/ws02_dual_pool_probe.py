"""Disposable attested Case only; run through WS02 runtime preflight."""
import asyncio
import json
from uuid import uuid4

from sqlalchemy import event, select, text
from app.db.session import AsyncSessionLocal, AuditSessionLocal, engine, audit_engine, case_identity
from app.models.agent import AgentTask, AgentStepLog, ToolCallLog
from app.models.llm import ModelCallLog
from app.models.user import UserProfile
from app.services.agent_task_service import AgentTaskService
from app.services.agent_step_log_service import AgentStepLogService
from app.services.tool_call_log_service import ToolCallLogService
from app.services.model_call_log_service import ModelCallLogService


def emit(name, **values):
    print(json.dumps({'event': name, **values}, default=str), flush=True)


async def main():
    tenant, marker = uuid4(), uuid4().hex
    pools = {'business': engine.sync_engine.pool, 'audit': audit_engine.sync_engine.pool}
    counts = {name: {'checkout': 0, 'checkin': 0} for name in pools}
    for name, eng in (('business', engine.sync_engine), ('audit', audit_engine.sync_engine)):
        for action in ('checkout', 'checkin'):
            def count(*args, name=name, action=action): counts[name][action] += 1
            event.listen(eng, action, count)
    assert engine is not audit_engine and pools['business'] is not pools['audit']
    for name, factory in (('business', AsyncSessionLocal), ('audit', AuditSessionLocal)):
        async with factory() as db:
            row = (await db.execute(text("SELECT current_database(), current_user, "
                "(SELECT oid::bigint FROM pg_database WHERE datname=current_database()), "
                "(SELECT oid::bigint FROM pg_roles WHERE rolname=current_user), "
                "has_schema_privilege('app','CREATE')"))).one()
            assert tuple(row) == (case_identity.database, case_identity.role, case_identity.database_oid, case_identity.role_oid, False)
            revision = await db.scalar(text('SELECT version_num FROM app.alembic_version'))
            assert revision == 'f14_idempotency_records'
            emit('revision', pool=name, revision=revision, max_connections=await db.scalar(text('SHOW max_connections')))
            emit('identity', pool=name, database=row[0], role=row[1], database_oid=row[2], role_oid=row[3], create=row[4],
                 engine_id=id(db.bind), pool_id=id(db.bind.sync_engine.pool), run=case_identity.run, case=case_identity.case)
    capacity = pools['business'].size() + pools['business']._max_overflow
    held = []
    try:
        for _ in range(capacity):
            db = AsyncSessionLocal(); held.append(db); await db.execute(text('SELECT 1'))
        assert pools['business'].checkedout() == capacity
        task = await asyncio.wait_for(AgentTaskService().create_task(tenant_id=tenant, agent_type='pool_test', session_id='pool-'+marker, input_summary='pool'), 10)
        step = await asyncio.wait_for(AgentStepLogService().create_step(tenant_id=tenant, agent_task_id=task.id, step_name='pool', step_order=1), 10)
        tool = await asyncio.wait_for(ToolCallLogService().create_tool_call_log(tenant_id=tenant, agent_task_id=task.id, agent_step_log_id=step.id, tool_name='pool', tool_type='test'), 10)
        model = await asyncio.wait_for(ModelCallLogService().create_log(tenant_id=tenant, provider='fake', model_name='fake', model_type='chat', call_type='chat', status='success'), 10)
        async with AuditSessionLocal() as db:
            for cls, identifier in ((AgentTask, task.id), (AgentStepLog, step.id), (ToolCallLog, tool.id), (ModelCallLog, model.id)):
                assert await db.scalar(select(cls.id).where(cls.id == identifier)) == identifier
        assert pools['business'].checkedout() == capacity
        emit('business_full_audit', business_checkedout=capacity, task=str(task.id), step=str(step.id), tool=str(tool.id), model=str(model.id))
    finally:
        await asyncio.gather(*(db.close() for db in held))
    async with AsyncSessionLocal() as db:
        user = UserProfile(tenant_id=tenant, user_no='pool-'+marker)
        db.add(user); await db.flush(); uid=user.id
        task = await AgentTaskService().create_task(tenant_id=tenant, agent_type='pool_test', session_id='tx-'+marker, input_summary='independent')
        assert db.in_transaction() and await db.scalar(select(UserProfile.id).where(UserProfile.id == uid)) == uid
        async with AuditSessionLocal() as observer:
            assert await observer.get(UserProfile, uid) is None
            assert await observer.get(AgentTask, task.id) is not None
        await db.rollback()
    async with AsyncSessionLocal() as db: assert await db.get(UserProfile, uid) is None
    async with AuditSessionLocal() as db: assert await db.get(AgentTask, task.id) is not None
    emit('transaction_isolation', business_visible_to_writer=1, business_visible_to_audit=0,
         audit_before_rollback=1, business_after_rollback=0, audit_after_rollback=1)
    for name, factory in (('business', AsyncSessionLocal), ('audit', AuditSessionLocal)):
        try:
            async with factory() as db: await db.execute(text('SELECT 1 / 0'))
        except Exception as exc:
            assert getattr(getattr(exc, 'orig', None), 'sqlstate', None) == '22012'
            emit('database_fault', pool=name, sqlstate='22012', checkedout=pools[name].checkedout())
        else: raise AssertionError('expected database exception')
        ready=asyncio.get_running_loop().create_future()
        async def wait_query():
            async with factory() as db:
                ready.set_result(await db.scalar(text('SELECT pg_backend_pid()')))
                await db.execute(text('SELECT pg_sleep(30)'))
        pending=asyncio.create_task(wait_query())
        try:
            pid = await asyncio.wait_for(ready, 3)
            observer_factory = AuditSessionLocal if factory is AsyncSessionLocal else AsyncSessionLocal
            async with observer_factory() as observer:
                async with asyncio.timeout(2):
                    while not await observer.scalar(text(
                        "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE pid=:pid AND state='active' "
                        "AND wait_event='PgSleep')"), {'pid': pid}):
                        await observer.rollback()
                        await asyncio.sleep(.02)
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        try: await pending
        except asyncio.CancelledError: emit('cancelled', pool=name, server_wait='PgSleep', checkedout=pools[name].checkedout())
        else: raise AssertionError('cancellation lost')
    assert all(p.checkedout() == 0 for p in pools.values())
    assert all(v['checkout'] == v['checkin'] for v in counts.values())
    emit('pool_events', counts=counts, checkedout={k:v.checkedout() for k,v in pools.items()},
         limits={k:{'size':v.size(),'overflow':v._max_overflow} for k,v in pools.items()})
    await audit_engine.dispose(); await engine.dispose()


asyncio.run(main())
