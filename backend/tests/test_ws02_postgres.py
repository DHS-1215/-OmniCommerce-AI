"""Opt-in real WS-01 PostgreSQL Case. Never use a conventional database URL."""
import secrets
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import event, text

from app.db.session import AsyncSessionLocal, engine
from app.main import app
from app.models.user import UserProfile
from app.services.auth_service import AuthService


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_case_prompt_lifecycle(ws02_case):
    expected = ws02_case
    assert not app.dependency_overrides
    async with AsyncSessionLocal() as db:
        identity = (await db.execute(text("""
            SELECT current_database(), current_user, d.oid, r.oid,
                   shobj_description(d.oid,'pg_database'), has_schema_privilege('app','CREATE'),
                   (SELECT version_num FROM app.alembic_version)
            FROM pg_database d, pg_roles r
            WHERE d.datname=current_database() AND r.rolname=current_user
        """))).one()
        assert tuple(identity) == (
            expected.database, expected.role, expected.database_oid, expected.role_oid,
            f"ws01:{expected.run}:{expected.case}", False, "e13_create_auth_account",
        )
        print("WS02 identity", *identity)

    a, b = str(uuid4()), str(uuid4())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://case", trust_env=False) as api:
        async def login(tenant, role):
            username = uuid4().hex
            password = secrets.token_urlsafe()
            async with AsyncSessionLocal() as db:
                profile = UserProfile(tenant_id=UUID(tenant), user_no=username)
                db.add(profile)
                await db.flush()
                await AuthService(db).create_account(
                    tenant_id=profile.tenant_id, user_id=profile.id, username=username,
                    password=password, role=role,
                )
            response = await api.post("/api/v1/auth/login", json=dict(
                tenant_id=tenant, username=username, password=password,
            ))
            assert response.status_code == 200
            headers = {"Authorization": "Bearer " + response.json()["data"]["access_token"]}
            me = (await api.get("/api/v1/auth/me", headers=headers)).json()["data"]["user"]
            assert (me["tenant_id"], me["role"], me["user_no"]) == (tenant, role, username)
            return headers

        admin = await login(a, "admin")
        other = await login(b, "admin")
        operator = await login(a, "operator")
        viewer = await login(a, "viewer")
        base = "/api/v1/prompts"

        async def versions(tenant, headers):
            template = await api.post(base, headers=headers, json=dict(
                tenant_id=tenant, name="WS02", template_key="ws02_" + uuid4().hex, scene="ws02",
            ))
            assert template.status_code == 200
            template_id = template.json()["data"]["id"]
            ids = []
            for i in range(3):
                response = await api.post(f"{base}/{template_id}/versions", headers=headers,
                                          json=dict(tenant_id=tenant, content=f"version {i}", is_active=i == 0))
                assert response.status_code == 200
                ids.append(response.json()["data"]["id"])
            return ids

        first, target, draft = await versions(a, admin)
        sibling = await versions(a, admin)
        foreign = await versions(b, other)

        async def snapshot():
            async with AsyncSessionLocal() as reader:
                rows = await reader.execute(text(
                    "SELECT id, tenant_id, template_id, status, is_active FROM app.prompt_version"
                ))
                return {str(key): (str(t), str(parent), status, active)
                        for key, t, parent, status, active in rows}

        initial = await snapshot()
        assert initial[first][2:] == ("active", True)
        assert initial[target][2:] == initial[draft][2:] == ("draft", False)
        assert initial[sibling[0]][3] and initial[foreign[0]][3]

        async def activate(headers, tenant=a, version=target, action="activate"):
            return await api.post(f"{base}/versions/{version}/{action}",
                                  params={"tenant_id": tenant}, headers=headers)

        for label, headers, tenant, version, code in [
            ("anonymous", {}, a, target, 401), ("viewer", viewer, a, target, 403),
            ("operator", operator, a, target, 403), ("tenant", admin, b, foreign[1], 403),
            ("foreign-id", admin, a, foreign[1], 404), ("missing", admin, a, uuid4(), 404),
        ]:
            result = await activate(headers, tenant, version)
            assert result.status_code == code
            assert result.json()["success"] is False
            assert await snapshot() == initial
            print("WS02", label, code, "unchanged")
        assert (await activate(admin, b, foreign[0], "deactivate")).status_code == 403
        assert await snapshot() == initial

        # Abort a real transaction after the bulk UPDATE affected the old active row.
        updated = []

        def fail_after_update(conn, cursor, statement, parameters, context, many):
            if statement.startswith("UPDATE prompt_version SET"):
                updated.append(cursor.rowcount)
                conn.exec_driver_sql("SELECT 1 / 0")

        event.listen(engine.sync_engine, "after_cursor_execute", fail_after_update)
        try:
            failure = await activate(admin)
        finally:
            event.remove(engine.sync_engine, "after_cursor_execute", fail_after_update)
        assert updated == [1] and failure.status_code == 500
        assert await snapshot() == initial
        print("WS02 rollback after UPDATE", updated, "unchanged")

        final = initial.copy()
        final[first] = (*initial[first][:2], "inactive", False)
        final[target] = (*initial[target][:2], "active", True)
        for attempt in (1, 2):
            response = await activate(admin)
            assert response.status_code == 200
            data = response.json()["data"]
            assert data["id"] == target and data["is_active"] and data["status"] == "active"
            assert await snapshot() == final
            print("WS02 activation", attempt, "inactive active draft; controls unchanged")
    await engine.dispose()
