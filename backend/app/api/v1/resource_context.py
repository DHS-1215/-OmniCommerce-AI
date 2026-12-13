from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_dependencies import CurrentUser, require_current_user
from app.core.resource_authorization import AuthorizationContext, _CONTEXT
from app.db.session import get_db_session


async def bind_principal(
    user: CurrentUser = Depends(require_current_user),
    db: AsyncSession = Depends(get_db_session),
):
    """Share the verified caller with nested tools using the same request session."""
    db.info[_CONTEXT] = AuthorizationContext(user.user_id, user.tenant_id, user.role)
    try:
        yield
    finally:
        db.info.pop(_CONTEXT, None)
