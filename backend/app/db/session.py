# -*- coding: utf-8 -*-
"""
创建时间    :2026/04/26 17:10
IDE       :PyCharm
作者      :董宏升
"""
# 每次解决问题，我都在成长，不要着急，不要气馁！
from collections.abc import AsyncGenerator
import os

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.db.ws01_case import CaseIdentity, connect_case

settings = get_settings()

case_identity = CaseIdentity.from_environment(os.environ)


async def _case_connection():
    return await connect_case(case_identity)


def _create_engine(*, pool_size, max_overflow, pool_timeout):
    options = dict(pool_size=pool_size, max_overflow=max_overflow,
                   pool_timeout=pool_timeout, pool_pre_ping=True, future=True, hide_parameters=True)
    if case_identity is not None:
        return create_async_engine('postgresql+asyncpg://', async_creator=_case_connection,
                                   echo=settings.db_sql_echo, **options)
    return create_async_engine(settings.database_url, echo=settings.db_sql_echo, **options)


engine = _create_engine(pool_size=settings.db_business_pool_size,
                        max_overflow=settings.db_business_max_overflow,
                        pool_timeout=settings.db_business_pool_timeout)
audit_engine = _create_engine(pool_size=settings.db_audit_pool_size,
                              max_overflow=settings.db_audit_max_overflow,
                              pool_timeout=settings.db_audit_pool_timeout)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
    autocommit=False,
)

AuditSessionLocal = async_sessionmaker(
    bind=audit_engine, class_=AsyncSession, expire_on_commit=False,
    autoflush=False, autocommit=False,
)


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI 依赖项：获取数据库会话。

    当前窗口只提供基础连接能力。
    后续 repository/service 层通过该依赖访问数据库。
    """

    async with AsyncSessionLocal() as session:
        yield session
