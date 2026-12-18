"""Second-case PostgreSQL fault probe, executed only after WS-01 preflight."""
import asyncio
import json
from decimal import Decimal
from uuid import uuid4
import httpx
from fastapi import FastAPI
from sqlalchemy import event, func, select, text
from app.api.v1 import tickets
from app.core.auth_dependencies import CurrentUser, require_current_user
from app.core.exceptions import BaseAppException, base_app_exception_handler
from app.core.idempotency_command import AuditContext, aftersale_command
from app.core.resource_authorization import AuthorizationContext
from app.db.session import AsyncSessionLocal, engine
from app.models.idempotency import IdempotencyRecord
from app.models.order import OrderInfo
from app.models.ticket import AfterSaleTicket, CustomerServiceTicket
from app.models.user import UserProfile
from app.schemas.aftersale import AfterSaleCreateRequest
from app.schemas.ticket import CustomerServiceTicketCreateRequest
from app.services.aftersale_service import AfterSaleService
from app.services.idempotent_customer_creation import create_idempotently
from app.services.idempotency_transaction_service import IdempotencyError, IdempotencyTransactionService
from app.services.ticket_service import CustomerServiceTicketService

def emit(name, **fields):
    print(json.dumps({'event': name, **fields}, default=str), flush=True)

async def main():
    events = {'checkout': 0, 'checkin': 0}
    for name in events:
        event.listen(engine.sync_engine, name, lambda *a, n=name: events.__setitem__(n, events[n]+1))
    pool=engine.sync_engine.pool
    tenant, uid = uuid4(), uuid4()
    principal=AuthorizationContext(uid,tenant,'operator')
    user_no='fault-'+uuid4().hex[:10];order_no='fault-'+uuid4().hex[:10]
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("SELECT version_num FROM app.alembic_version")) == 'f14_idempotency_records'
        assert not await db.scalar(text("SELECT has_schema_privilege('app','CREATE')"))
        await db.rollback()
        async with db.begin():
            user=UserProfile(tenant_id=tenant,user_no=user_no);db.add(user);await db.flush()
            db.add(OrderInfo(tenant_id=tenant,user_id=user.id,order_no=order_no,total_amount=Decimal('10')))
    after=AfterSaleCreateRequest(tenant_id=tenant,user_no=user_no,order_no=order_no,after_sale_type='refund',reason='rollback')
    calls=[]; service=AfterSaleService()
    async def failing(db,command,audit):
        calls.append('create');await service.create_after_sale_ticket(db,request=after);raise ValueError('after-insert')
    try:
        async with AsyncSessionLocal() as db:
            await IdempotencyTransactionService().execute(db,principal=principal,root_key='after-rollback',command=aftersale_command(after),audit=AuditContext({}),key_version='v1',keys={'v1':b'ws020504-case-only-fingerprint-secret'},create=failing,read_authorized=lambda *a:None,make_snapshot=lambda x:{})
    except ValueError as exc:
        assert exc.business_commit_status=='NOT_COMMITTED'
    else: raise AssertionError('fault did not occur')
    async with AsyncSessionLocal() as db:
        b=await db.scalar(select(func.count()).select_from(AfterSaleTicket).where(AfterSaleTicket.tenant_id==tenant))
        i=await db.scalar(select(func.count()).select_from(IdempotencyRecord).where(IdempotencyRecord.tenant_id==tenant,IdempotencyRecord.operation=='aftersale.create'))
        assert (b,i)==(0,0)
    async with AsyncSessionLocal() as db:
        r=await create_idempotently(db,principal=principal,root_key='after-rollback',payload=after,service=service,kind='aftersale');assert not r.replayed
    emit('aftersale_rollback',before_retry_business=b,before_retry_idempotency=i,fault_calls=len(calls),retry='created')
    app=FastAPI();app.include_router(tickets.router,prefix='/tickets');app.add_exception_handler(BaseAppException,base_app_exception_handler)
    actor=CurrentUser(uuid4(),uid,user_no,'case',tenant,'operator');app.dependency_overrides[require_current_user]=lambda:actor
    payload=CustomerServiceTicketCreateRequest(tenant_id=tenant,category='other',title='response-lost')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://case.invalid') as client:
        first=await client.post('/tickets',json=payload.model_dump(mode='json'),headers={'Idempotency-Key':'lost-response'});assert first.status_code==201
        original=first.json()['data']['id']
        second=await client.post('/tickets',json=payload.model_dump(mode='json'),headers={'Idempotency-Key':'lost-response'});assert second.status_code==200 and second.json()['data']['id']==original
    async with AsyncSessionLocal() as db:
        b=await db.scalar(select(func.count()).select_from(CustomerServiceTicket).where(CustomerServiceTicket.tenant_id==tenant))
        i=await db.scalar(select(func.count()).select_from(IdempotencyRecord).where(IdempotencyRecord.tenant_id==tenant,IdempotencyRecord.operation=='ticket.create'))
        assert (b,i)==(1,1)
    emit('discarded_response_retry',business=b,idempotency=i,first=201,replay=200,transport='in-process ASGI; response deliberately ignored after complete receipt')
    await engine.dispose();emit('pool',**events,checkedout=pool.checkedout());assert events['checkout']==events['checkin'] and pool.checkedout()==0

asyncio.run(main())
