"""Independent, Case-aware transactions for mandatory Agent audit records."""
import logging
from contextlib import asynccontextmanager

from app.core.exceptions import BaseAppException
from app.db.session import AsyncSessionLocal

logger = logging.getLogger(__name__)
AgentLogSessionFactory = AsyncSessionLocal


class AgentAuditError(BaseAppException):
    def __init__(self, message="Agent audit record could not be persisted", *, data=None):
        super().__init__(code="AGENT_AUDIT_PERSISTENCE_FAILED", message=message,
                         status_code=503, data=data)


@asynccontextmanager
async def agent_log_session(factory):
    try:
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise
    except Exception as exc:
        logger.exception("Agent audit persistence failed")
        raise AgentAuditError() from exc
