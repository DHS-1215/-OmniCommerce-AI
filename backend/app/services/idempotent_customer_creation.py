"""Shared transaction callbacks for customer-service resource creation."""
from __future__ import annotations

from sqlalchemy import select

from app.core.idempotency_command import AuditContext, aftersale_command, ticket_command
from app.core.idempotency_runtime import fingerprint_keys, require_idempotency_key
from app.core.exceptions import ForbiddenException
from app.models.ticket import AfterSaleTicket, CustomerServiceTicket
from app.services.idempotency_transaction_service import IdempotencyTransactionService


async def create_idempotently(db, *, principal, root_key, payload, service, kind, audit=None):
    if payload.tenant_id != principal.tenant_id:
        raise ForbiddenException("Tenant mismatch")
    root_key = require_idempotency_key(root_key)
    version, keys = fingerprint_keys()
    if kind == "ticket":
        command, model, create = ticket_command(payload), CustomerServiceTicket, service.create_ticket
    elif kind == "aftersale":
        command, model, create = aftersale_command(payload), AfterSaleTicket, service.create_after_sale_ticket
    else:
        raise ValueError("Unsupported customer resource")

    async def create_resource(session, _command, _audit):
        return await create(session, request=payload)

    async def read_authorized(session, _resource_type, resource_id, current_principal):
        # Ticket and aftersale detail endpoints currently enforce tenant access.
        # Bind resource identity to the same authenticated tenant on replay.
        statement = select(model).where(model.id == resource_id,
                                       model.tenant_id == current_principal.tenant_id,
                                       model.deleted_at.is_(None))
        return (await session.execute(statement)).scalar_one_or_none()

    return await IdempotencyTransactionService().execute(
        db, principal=principal, root_key=root_key, command=command,
        audit=AuditContext(audit or {}), key_version=version, keys=keys,
        create=create_resource, read_authorized=read_authorized,
        make_snapshot=lambda resource: resource.model_dump(mode="json"),
    )
