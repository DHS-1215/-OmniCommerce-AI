"""WS02 route security checks. No external services are contacted."""
from datetime import timedelta
from pathlib import Path
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.core.security import create_access_token
from app.db.session import get_db_session
from app.main import app
from app.services.auth_service import AuthService


@pytest.fixture
def api(monkeypatch):
    tenant, user, account_id = uuid4(), uuid4(), uuid4()
    account = SimpleNamespace(id=account_id, user_id=user, tenant_id=tenant,
        role="admin", status="active", username="admin",
        user=SimpleNamespace(user_no="U1", deleted_at=None, tenant_id=tenant))

    async def fake_session():
        yield object()

    async def fake_account(self, requested_id):
        return account if requested_id == account.id else None

    app.dependency_overrides[get_db_session] = fake_session
    monkeypatch.setattr(AuthService, "get_account_by_id", fake_account)
    claims = {"sub": str(user), "account_id": str(account_id), "user_id": str(user),
              "tenant_id": str(tenant), "role": "admin", "user_no": "U1"}
    with TestClient(app) as client:
        yield client, account, claims
    app.dependency_overrides.clear()


def test_settings_are_fail_closed(monkeypatch):
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    assert Settings(_env_file=None, JWT_SECRET_KEY="isolated-test-key").auth_enabled
    for env in ("prod", "staging"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, APP_ENV=env, AUTH_ENABLED=False, JWT_SECRET_KEY="isolated-test-key")
    for key in ("", "change_me", "change_me_in_local_env"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, AUTH_ENABLED=True, JWT_SECRET_KEY=key)


def test_authentication_and_disabled_account(api):
    client, account, claims = api
    url = "/api/v1/agents/operation-copilot/chat"
    assert client.post(url, json={}).status_code == 401
    assert client.post(url, json={}, headers={"Authorization": "Bearer invalid"}).status_code == 401
    expired = create_access_token(claims, timedelta(seconds=-1))
    assert client.post(url, json={}, headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    token = create_access_token(claims)
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    unsigned, signature = token.rsplit(".", 1)
    changed = ("A" if signature[0] != "A" else "B") + signature[1:]
    assert client.get("/api/v1/auth/me", headers={
        "Authorization": f"Bearer {unsigned}.{changed}"
    }).status_code == 401
    account.user.tenant_id = uuid4()
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    account.user.tenant_id = account.tenant_id
    account.status = "disabled"
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_tenant_rejected_before_order_service(api, monkeypatch):
    from app.api.v1.orders import order_service
    client, account, claims = api
    calls = []

    async def list_orders(*args, **kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(order_service, "list_orders", list_orders)
    headers = {"Authorization": f"Bearer {create_access_token(claims)}"}
    response = client.get("/api/v1/orders", params={"tenant_id": str(uuid4())}, headers=headers)
    assert response.status_code == 403
    assert calls == []


def test_health_remains_public(api, monkeypatch):
    from app.api.v1 import health

    async def healthy():
        return "ok"

    monkeypatch.setattr(health, "check_database", healthy)
    monkeypatch.setattr(health, "check_redis", healthy)
    response = api[0].get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "ok"


def test_every_business_route_rejects_anonymous(api):
    client = api[0]
    routes = [r for r in app.routes if r.path not in {"/api/v1/health", "/api/v1/auth/login"}]
    assert routes
    for route in routes:
        path = re.sub(r"\{[^}]+\}", str(uuid4()), route.path)
        for method in route.methods:
            response = client.request(method, path)
            assert response.status_code == 401, (method, path, response.status_code)


def test_registered_routes_match_permission_matrix():
    matrix = Path(__file__).resolve().parents[2] / (
        "docs/upgrade-v2/workstreams/WS02-API-PERMISSION-MATRIX.md"
    )
    entries = [line.split("|") for line in matrix.read_text(encoding="utf8").splitlines()
               if line.startswith("| ") and "`/" in line]
    documented = [(row[1].strip(), row[2].strip(" `")) for row in entries]
    actual = [(method, route.path) for route in app.routes for method in route.methods]
    assert sorted(actual) == sorted(documented)
    assert len(set(actual)) == len(actual)
    assert ("POST", "/api/v1/prompts/versions/{version_id}/activate") in actual
    assert {key for key, row in zip(documented, entries) if row[3].strip() == "PUBLIC"} == {
        ("GET", "/api/v1/health"), ("POST", "/api/v1/auth/login"),
    }


@pytest.mark.parametrize("role", ["admin", "operator", "viewer"])
def test_llm_accepts_all_authorized_roles_and_rejects_wrong_tenant(api, monkeypatch, role):
    from unittest.mock import AsyncMock

    from app.api.v1 import llm
    from app.llm.gateway import ModelGateway
    from app.llm.providers.mock import MockProvider
    from conftest import model_test_router

    client, account, claims = api
    account.role = claims["role"] = role
    headers = {"Authorization": f"Bearer {create_access_token(claims)}"}
    log = AsyncMock()
    monkeypatch.setattr(llm, "build_model_gateway", lambda **_: ModelGateway(
        model_test_router(MockProvider()), SimpleNamespace(create_log=log),
    ))
    payload = {"tenant_id": str(account.tenant_id), "messages": [{"role": "user", "content": "test"}]}
    assert client.post("/api/v1/llm/chat", json=payload, headers=headers).status_code == 200
    payload["tenant_id"] = str(uuid4())
    assert client.post("/api/v1/llm/chat", json=payload, headers=headers).status_code == 403
    assert log.await_count == 1
