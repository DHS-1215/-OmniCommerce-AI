from __future__ import annotations

import os
import secrets
from uuid import uuid4

import pytest


"""
测试环境代理隔离。

Windows / Conda / 本地代理工具可能会设置 HTTP_PROXY / HTTPS_PROXY / ALL_PROXY，
httpx 默认会读取这些环境变量，导致访问 localhost / 127.0.0.1 时误走代理，
出现 502 Bad Gateway。

测试进程内默认禁用代理。
"""

_LOCAL_NO_PROXY = "127.0.0.1,localhost"

# Isolated pytest processes need a signing key before application imports.
if not os.environ.get("WS01_TEST_RUN_ID"):
    os.environ.setdefault("JWT_SECRET_KEY", secrets.token_urlsafe(48))

os.environ["NO_PROXY"] = _LOCAL_NO_PROXY
os.environ["no_proxy"] = _LOCAL_NO_PROXY

for proxy_env_name in (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
):
    os.environ.pop(proxy_env_name, None)


@pytest.fixture
def ws02_case():
    from app.db import session

    identity = getattr(session, "case_identity", None)
    if identity is None:
        pytest.skip("Requires a disposable WS-01 PostgreSQL Case")
    assert os.environ.get("WS01_TEST_RUN_ID") == identity.run
    assert session.settings.app_env == "test" and session.settings.auth_enabled
    return identity


@pytest.fixture
def case_client(ws02_case):
    """Run login, business requests and pool disposal on the same ASGI loop."""
    from fastapi.testclient import TestClient
    from app.db.session import AsyncSessionLocal, engine
    from app.main import app
    from app.models.user import UserProfile
    from app.services.auth_service import AuthService

    tenant = uuid4()
    password = secrets.token_urlsafe()

    def username(role):
        return f"{role}_{tenant.hex}"

    async def seed():
        async with AsyncSessionLocal() as db:
            for role in ("admin", "operator", "viewer"):
                profile = UserProfile(tenant_id=tenant, user_no=username(role))
                db.add(profile)
                await db.flush()
                await AuthService(db).create_account(
                    tenant_id=tenant, user_id=profile.id, username=username(role),
                    password=password, role=role,
                )

    with TestClient(app) as client:
        def sign_in(role):
            response = client.post("/api/v1/auth/login", json={
                "username": username(role), "password": password, "tenant_id": str(tenant),
            })
            assert response.status_code == 200
            return response.json()["data"]["access_token"]

        assert not app.dependency_overrides
        client.tenant = str(tenant)
        client.sign_in = sign_in
        client.username = username
        client.login_password = password
        try:
            client.portal.call(seed)
            yield client
        finally:
            client.portal.call(engine.dispose)


@pytest.fixture
def prompt_client(case_client):
    client = case_client
    client.headers["Authorization"] = "Bearer " + client.sign_in("admin")
    template = client.post("/api/v1/prompts", json={
        "tenant_id": client.tenant, "template_key": "cs_intent_default",
        "name": "WS02 intent", "scene": "customer_service_intent",
    })
    assert template.status_code == 200
    template_id = template.json()["data"]["id"]
    version = client.post(f"/api/v1/prompts/{template_id}/versions", json={
        "tenant_id": client.tenant, "content": "{{user_message}} {{conversation_summary}}",
        "variable_schema_json": {"required": ["user_message", "conversation_summary"]},
        "is_active": True,
    })
    assert version.status_code == 200
    return client


def model_test_router(provider, provider_id="fake"):
    """Register a local adapter substitute with both test model operations."""
    from app.llm.router import ModelProviderRouter, ProviderRegistration
    from app.llm.schemas import ModelRegistration

    names = {"chat": "fake-chat-model", "stream_chat": "fake-chat-model",
             "embedding": "fake-embedding-model"}
    return ModelProviderRouter(
        [ProviderRegistration(provider_id, "mock", "v1", provider)],
        [ModelRegistration(provider_id, names["chat"], names["chat"], frozenset({"chat", "stream_chat"})),
         ModelRegistration(provider_id, names["embedding"], names["embedding"], frozenset({"embedding"}))],
        dict.fromkeys(names, provider_id),
        {(provider_id, operation): model for operation, model in names.items()},
    )
