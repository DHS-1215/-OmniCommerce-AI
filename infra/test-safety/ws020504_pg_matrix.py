"""WS02-05-04 bounded real-PostgreSQL probe; requires the guarded runtime entrypoint."""
import asyncio
import json
import time
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi import FastAPI
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.auth_dependencies import CurrentUser, require_current_user
from app.core.exceptions import BaseAppException, base_app_exception_handler
from app.core.idempotency_command import AuditContext, ticket_command
from app.core.idempotency_runtime import _ROOT_KEY
from app.core.resource_authorization import AuthorizationContext, _CONTEXT
from app.db.session import AsyncSessionLocal, engine, get_db_session
from app.models.idempotency import IdempotencyRecord
from app.models.order import OrderInfo
from app.models.ticket import AfterSaleTicket, CustomerServiceTicket
from app.models.user import UserProfile
from app.schemas.aftersale import AfterSaleCreateRequest
from app.schemas.ticket import CustomerServiceTicketCreateRequest
from app.services.aftersale_service import AfterSaleService
from app.services.idempotency_transaction_service import IdempotencyError, IdempotencyTransactionService
from app.services.idempotent_customer_creation import create_idempotently
from app.services.ticket_service import CustomerServiceTicketService
from app.tools.aftersale_tools import AftersaleTools
from app.tools.ticket_tools import TicketTools
from app.api.v1 import aftersales, tickets


def emit(name, **details):
    print(json.dumps({"event": name, **details}, default=str, sort_keys=True), flush=True)


async def main():
    metrics = {"checkout": 0, "checkin": 0, "connect": 0, "close": 0}
    for name in metrics:
        event.listen(engine.sync_engine, name, lambda *args, n=name: metrics.__setitem__(n, metrics[n] + 1))
    pool = engine.sync_engine.pool
    emit("pool_config", size=pool.size(), max_overflow=pool._max_overflow,
         timeout=pool._timeout, pre_ping=pool._pre_ping, checkedout=pool.checkedout())
    async with AsyncSessionLocal() as db:
        revision = await db.scalar(text("SELECT version_num FROM app.alembic_version"))
        constraint = await db.scalar(text("SELECT count(*) FROM pg_constraint WHERE conrelid='app.idempotency_records'::regclass AND conname='uq_idempotency_scope' AND contype='u'"))
        indexes = (await db.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname='app' AND tablename='idempotency_records' ORDER BY indexname"))).scalars().all()
        snapshot = await db.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_schema='app' AND table_name='idempotency_records' AND column_name='result_json' AND udt_name='jsonb'"))
        privilege = await db.scalar(text("SELECT has_schema_privilege('app','CREATE')"))
        assert revision == 'f14_idempotency_records' and constraint == 1 and snapshot == 1 and not privilege
        emit('schema', revision=revision, unique_constraint=constraint, indexes=indexes, snapshot_jsonb=snapshot, runtime_create=privilege)

    tenant, principal_id = uuid4(), uuid4()
    principal = AuthorizationContext(principal_id, tenant, 'operator')
    user_no = 'case-' + uuid4().hex[:12]; order_no = 'case-' + uuid4().hex[:12]
    async with AsyncSessionLocal() as db:
        async with db.begin():
            user = UserProfile(tenant_id=tenant, user_no=user_no)
            db.add(user); await db.flush()
            db.add(OrderInfo(tenant_id=tenant, user_id=user.id, order_no=order_no, total_amount=Decimal('10.00')))
    payloads = {'ticket': CustomerServiceTicketCreateRequest(tenant_id=tenant, category='other', title='case-test'),
                'aftersale': AfterSaleCreateRequest(tenant_id=tenant,user_no=user_no,order_no=order_no,after_sale_type='refund',reason='case-test')}
    services = {'ticket': CustomerServiceTicketService(), 'aftersale': AfterSaleService()}
    models = {'ticket': CustomerServiceTicket, 'aftersale': AfterSaleTicket}
    async def create(kind, key, payload=None):
        async with AsyncSessionLocal() as db:
            return await create_idempotently(db, principal=principal, root_key=key, payload=payload or payloads[kind], service=services[kind], kind=kind)
    async def counts(kind):
        async with AsyncSessionLocal() as db:
            business = await db.scalar(select(func.count()).select_from(models[kind]).where(models[kind].tenant_id==tenant))
            records = await db.scalar(select(func.count()).select_from(IdempotencyRecord).where(IdempotencyRecord.tenant_id==tenant, IdempotencyRecord.operation==('ticket.create' if kind=='ticket' else 'aftersale.create')))
            return business, records
    for kind in ('ticket','aftersale'):
        start=time.monotonic(); results=await asyncio.gather(create(kind,'same-key'),create(kind,'same-key'))
        assert sorted(x.replayed for x in results)==[False, True] and results[0].resource==results[1].resource
        assert await counts(kind)==(1,1)
        changed=payloads[kind].model_copy(update={'title':'changed'} if kind=='ticket' else {'reason':'changed'})
        try: await create(kind,'same-key',changed)
        except IdempotencyError as exc: assert exc.code=='IDEMPOTENCY_KEY_CONFLICT' and exc.status_code==409
        else: raise AssertionError('conflict missing')
        assert await counts(kind)==(1,1)
        distinct=await asyncio.gather(create(kind,'distinct-1'),create(kind,'distinct-2'))
        assert all(not x.replayed for x in distinct) and distinct[0].resource['id']!=distinct[1].resource['id']
        assert await counts(kind)==(3,3)
        emit('concurrent',kind=kind,same_key_business=1,same_key_records=1,different_key_total=3,elapsed_ms=round((time.monotonic()-start)*1000,2))

    # The create callback raises after a real business INSERT and flush; the
    # idempotency record and the inserted row must both disappear.
    cmd=ticket_command(payloads['ticket']); callback_calls=[]
    async def failing(db, command, audit):
        callback_calls.append('create')
        await services['ticket'].create_ticket(db,request=payloads['ticket'])
        raise ValueError('intentional rollback')
    before=await counts('ticket')
    try:
        async with AsyncSessionLocal() as db:
            await IdempotencyTransactionService().execute(db,principal=principal,root_key='rollback-key',command=cmd,audit=AuditContext({}),key_version='v1',keys={'v1':b'ws020504-case-only-fingerprint-secret'},create=failing,read_authorized=lambda *a:None,make_snapshot=lambda x:{})
    except ValueError as exc: assert exc.business_commit_status=='NOT_COMMITTED'
    else: raise AssertionError('rollback not triggered')
    assert await counts('ticket')==before and callback_calls==['create']
    retried=await create('ticket','rollback-key'); assert not retried.replayed
    assert await counts('ticket')==(before[0]+1,before[1]+1)
    emit('atomic_rollback',before=before,after_retry=await counts('ticket'),callback_calls=len(callback_calls))

    # Hold the real unique key in the first transaction while the second waits.
    entered=asyncio.Event(); release=asyncio.Event(); callback_count=[]
    async def hold(db,command,audit):
        callback_count.append('owner'); entered.set(); await release.wait()
        return await services['ticket'].create_ticket(db,request=payloads['ticket'])
    async def race(db,command,audit):
        callback_count.append('contender'); return await services['ticket'].create_ticket(db,request=payloads['ticket'])
    async def op(callback, wait):
        async with AsyncSessionLocal() as db:
            return await IdempotencyTransactionService().execute(db,principal=principal,root_key='lock-key',command=cmd,audit=AuditContext({}),key_version='v1',keys={'v1':b'ws020504-case-only-fingerprint-secret'},create=callback,read_authorized=lambda *a:None,make_snapshot=lambda x:x.model_dump(mode='json'),wait_ms=wait)
    first=asyncio.create_task(op(hold,2000))
    try:
        await asyncio.wait_for(entered.wait(),5)
        try: await op(race,250)
        except IdempotencyError as exc: assert exc.code=='IDEMPOTENCY_IN_PROGRESS' and exc.business_commit_status=='UNKNOWN'
        else: raise AssertionError('lock wait did not time out')
    finally:
        release.set(); await first
    assert callback_count==['owner']
    replay=await create('ticket','lock-key'); assert replay.replayed
    emit('lock_timeout',callback_count=callback_count,replayed_after_release=replay.replayed)

    # Cross entrypoints use real Tool, HTTP route, services and PostgreSQL;
    # authentication dependency is an in-process substitute.
    app=FastAPI(); app.include_router(tickets.router,prefix='/tickets'); app.include_router(aftersales.router,prefix='/aftersales')
    app.add_exception_handler(BaseAppException,base_app_exception_handler)
    actor=CurrentUser(uuid4(),principal_id,user_no,'case',tenant,'operator')
    app.dependency_overrides[require_current_user]=lambda:actor
    transport=httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport,base_url='http://case.invalid') as client:
        for kind in ('ticket','aftersale'):
            toolcls=TicketTools if kind=='ticket' else AftersaleTools
            method='create_customer_service_ticket' if kind=='ticket' else 'create_aftersale_ticket'
            for first_entry in ('http','agent'):
                key='cross-'+kind+'-'+first_entry
                async with AsyncSessionLocal() as caller:
                    caller.info[_CONTEXT]=principal; caller.info[_ROOT_KEY]=key
                    tool=getattr(toolcls(caller,services[kind]),method)
                    if first_entry=='http':
                        response=await client.post('/'+('tickets' if kind=='ticket' else 'aftersales'),json=payloads[kind].model_dump(mode='json'),headers={'Idempotency-Key':key})
                        assert response.status_code==201
                        result=await tool(payload=payloads[kind]); assert result.success and result.data==response.json()['data']
                    else:
                        result=await tool(payload=payloads[kind]); assert result.success
                        response=await client.post('/'+('tickets' if kind=='ticket' else 'aftersales'),json=payloads[kind].model_dump(mode='json'),headers={'Idempotency-Key':key})
                        assert response.status_code==200 and response.headers['Idempotency-Replayed']=='true' and response.json()['data']==result.data
                emit('cross_replay',kind=kind,direction=first_entry+'-first',http_status=response.status_code)
    await engine.dispose()
    emit('pool_final',events=metrics,checkedout=pool.checkedout())
    assert metrics['checkout']==metrics['checkin'] and pool.checkedout()==0


asyncio.run(main())
