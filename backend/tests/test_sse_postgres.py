"""Run only against an attested, disposable WS-01 PostgreSQL Case."""
import asyncio
import json
import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from app.api.v1 import llm
from app.db.session import engine, audit_engine, AsyncSessionLocal
from app.llm.gateway import ModelGateway
from conftest import model_test_router
from app.main import app
from app.services.model_call_log_service import ModelCallLogService


@pytest.mark.parametrize("mode", ["success", "disconnect", "log_failure"])
def test_sse_pool_lifecycle(case_client, ws02_case, monkeypatch, caplog, mode):
    token = case_client.sign_in("viewer")
    tenant = UUID(case_client.tenant)
    provider_name = "sse-fault-provider" if mode == "log_failure" else "mock"
    observed = {"checked_out": 0, "checkout": 0, "checkin": 0, "closed": 0}
    fault = {"insert_attempted": False, "sqlstate": None}

    class FailingLogService(ModelCallLogService):
        async def create_log(self, **kwargs):
            kwargs["error_code"] = "x" * 129
            fault["insert_attempted"] = True
            try:
                return await super().create_log(**kwargs)
            except DBAPIError as exc:
                fault["sqlstate"] = getattr(exc.orig, "sqlstate", None)
                raise

    def checkout(*args):
        observed["checked_out"] += 1
        observed["checkout"] += 1

    def checkin(*args):
        observed["checked_out"] -= 1
        observed["checkin"] += 1

    class Provider:
        async def stream_chat(self, request, *, target):
            try:
                # Authentication has finished and released its connection.
                assert observed["checked_out"] == 0
                observed["after_auth"] = observed["checkout"]
                yield "first"
                if mode == "disconnect":
                    await asyncio.Event().wait()
                assert observed["checked_out"] == 0
                yield "second"
            finally:
                observed["closed"] += 1
    provider = Provider()
    provider.provider_name = provider_name
    router = model_test_router(provider, provider_name)
    monkeypatch.setattr(llm, "build_model_gateway",
        lambda **kwargs: ModelGateway(provider_router=router, log_service=(
            FailingLogService() if mode == "log_failure" else ModelCallLogService())))

    async def scenario():
        queue = asyncio.Queue()
        await queue.put({"type": "http.request", "body": json.dumps({
            "tenant_id": str(tenant), "provider": provider_name,
            "messages": [{"role": "user", "content": "test"}],
        }).encode(), "more_body": False})
        messages = []
        async def receive():
            return await queue.get()
        async def send(message):
            messages.append(message)
            if mode == "disconnect" and message["type"] == "http.response.body" and message.get("more_body"):
                await queue.put({"type": "http.disconnect"})
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                 "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": "/api/v1/llm/chat/stream", "raw_path": b"/api/v1/llm/chat/stream",
                 "query_string": b"", "headers": [(b"content-type", b"application/json"),
                 (b"authorization", ("Bearer " + token).encode())],
                 "client": ("127.0.0.1", 1), "server": ("test", 80)}
        await asyncio.wait_for(app(scope, receive, send), timeout=15)
        assert observed["closed"] == 1
        assert observed["checked_out"] == 0
        assert observed["checkout"] == observed["checkin"]
        assert observed["checkout"] - observed["after_auth"] == (0 if mode == "disconnect" else 1)
        body = b"".join(m.get("body", b"") for m in messages)
        assert b"first" in body
        assert (b"[DONE]" in body) == (mode != "disconnect")
        if mode == "log_failure":
            assert "Unable to persist successful stream model-call log" in caplog.text
            assert fault == {"insert_attempted": True, "sqlstate": "22001"}
            print("SSE_LOG_INSERT_FAILURE", fault)
        async with AsyncSessionLocal() as reader:
            identity = (await reader.execute(text("""
                SELECT current_database(), current_user, d.oid, d.datdba, r.oid,
                       shobj_description(d.oid,'pg_database'), has_schema_privilege('app','CREATE'),
                       (SELECT version_num FROM app.alembic_version)
                FROM pg_database d, pg_roles r
                WHERE d.datname=current_database() AND r.rolname=current_user
            """))).one()
            assert tuple(identity) == (
                ws02_case.database, ws02_case.role, ws02_case.database_oid,
                int(os.environ["WS01_TEST_EXPECTED_OWNER_OID"]),
                ws02_case.role_oid, f"ws01:{ws02_case.run}:{ws02_case.case}",
                False, "e13_create_auth_account",
            )
            count = await reader.scalar(text(
                "SELECT count(*) FROM app.model_call_log WHERE tenant_id=:tenant"), {"tenant": tenant})
            assert count == (1 if mode == "success" else 0)
        assert observed["checked_out"] == 0
        print("SSE_POOL", mode, observed, "logs", count)

    event.listen(engine.sync_engine, "checkout", checkout)
    event.listen(engine.sync_engine, "checkin", checkin)
    event.listen(audit_engine.sync_engine, "checkout", checkout)
    event.listen(audit_engine.sync_engine, "checkin", checkin)
    try:
        case_client.portal.call(scenario)
    finally:
        event.remove(engine.sync_engine, "checkout", checkout)
        event.remove(engine.sync_engine, "checkin", checkin)
        event.remove(audit_engine.sync_engine, "checkout", checkout)
        event.remove(audit_engine.sync_engine, "checkin", checkin)
