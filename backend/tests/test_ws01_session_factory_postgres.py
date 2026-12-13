"""Real PostgreSQL test. Requires an explicitly provisioned WS-01 Case."""
import os
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from sqlalchemy import text

from app.db import session as db_session
from app.models.user import UserProfile
from app.services.model_call_log_service import ModelCallLogService


def test_business_and_log_factory_share_verified_case(case_client, ws02_case):
    expected = ws02_case
    owner_oid = os.environ.get("WS01_CASE_OWNER_OID", "")
    assert owner_oid.isascii() and owner_oid.isdecimal() and int(owner_oid) > 0
    owner_name = "ws01_owner_" + expected.key
    tenant = UUID(case_client.tenant)

    async def identity(session):
        row = (await session.execute(text("""
            SELECT current_database(), current_user, d.oid, d.datdba, owner.rolname,
                   runtime.oid, shobj_description(d.oid,'pg_database'),
                   has_schema_privilege('app','CREATE'),
                   (SELECT version_num FROM app.alembic_version)
            FROM pg_database d
            JOIN pg_roles owner ON owner.oid=d.datdba
            JOIN pg_roles runtime ON runtime.rolname=current_user
            WHERE d.datname=current_database()
        """))).one()
        assert tuple(row) == (
            expected.database, expected.role, expected.database_oid,
            int(owner_oid), owner_name, expected.role_oid,
            f"ws01:{expected.run}:{expected.case}", False, "e13_create_auth_account",
        )
        return tuple(row)

    async def scenario():
        service = ModelCallLogService()
        factory = service.session_factory
        assert factory is db_session.AsyncSessionLocal
        observed_log_identities = []

        @asynccontextmanager
        async def observe_real_session():
            async with factory() as log_session:
                observed_log_identities.append(await identity(log_session))
                yield log_session

        service.session_factory = observe_real_session
        async with db_session.AsyncSessionLocal() as business:
            business_identity = await identity(business)
            user_no = "factory_" + uuid4().hex
            business.add(UserProfile(tenant_id=tenant, user_no=user_no))
            await business.flush()
            request_id = uuid4().hex
            result = await service.create_log(
                tenant_id=tenant, request_id=request_id, provider="mock",
                model_name="case", model_type="llm", call_type="chat", status="success",
            )
            assert observed_log_identities == [business_identity]

            async def snapshot():
                async with db_session.AsyncSessionLocal() as reader:
                    assert await identity(reader) == business_identity
                    data = (await reader.execute(text("""
                        SELECT
                            (SELECT count(*) FROM app.user_profile WHERE tenant_id=:tenant AND user_no=:user_no),
                            (SELECT count(*) FROM app.model_call_log WHERE tenant_id=:tenant AND id=:log_id)
                    """), {"tenant": tenant, "user_no": user_no, "log_id": result.id})).one()
                    return tuple(data)

            assert await snapshot() == (0, 1)
            await business.rollback()
            assert await snapshot() == (0, 1)
            print("WS01 factory identity", *business_identity, "rollback/log", (0, 1))

    case_client.portal.call(scenario)
