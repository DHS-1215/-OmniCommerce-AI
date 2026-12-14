"""Short prompt reads when the caller has no transaction to preserve."""
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import AsyncSessionLocal


async def render_agent_prompt(service, db, *, payload):
    # An existing transaction may contain writes or have snapshot semantics.
    # Never commit, roll back, close, or bypass it on behalf of its owner.
    if (not isinstance(db, AsyncSession) or db.in_transaction()
            or db.new or db.dirty or db.deleted):
        return await service.render_prompt(db, payload=payload)

    async with AsyncSessionLocal() as read_session:
        read_session.info.update(db.info)
        return await service.render_prompt(read_session, payload=payload)
