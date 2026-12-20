"""Opt-in tests for an attested disposable WS-01 PostgreSQL Case."""
from contextlib import aclosing
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi import UploadFile
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from app.api.v1.resource_context import bind_principal
from app.core.auth_dependencies import CurrentUser
from app.core.exceptions import BusinessException, ModelGatewayException
from app.db.session import AsyncSessionLocal
from app.models.user import UserProfile
from app.models.prompt import PromptTemplate, PromptVersion
from app.llm.gateway import ModelGateway
from conftest import model_test_router
from app.llm.schemas import ChatRequest, LLMMessage
from app.rag.embedder import RagEmbedder
from app.services.knowledge_service import KnowledgeService
from app.services.model_call_log_service import ModelCallLogService
from app.services.content_generation_service import ContentGenerationService
from app.agents.operation_copilot.service import OperationCopilotAgentService
from app.agents.shopping_guide.service import ShoppingGuideAgentService


def test_independent_log_commit_and_failure(case_client, ws02_case):
    tenant = UUID(case_client.tenant)

    async def scenario():
        async with AsyncSessionLocal() as business:
            first = "independent_" + uuid4().hex
            business.add(UserProfile(tenant_id=tenant, user_no=first))
            await business.flush()
            request_id = uuid4().hex
            log = await ModelCallLogService().create_log(
                tenant_id=tenant, request_id=request_id, provider="mock",
                model_name="mock", model_type="llm", call_type="chat", status="success")

            async def snapshot():
                async with AsyncSessionLocal() as reader:
                    return (
                        await reader.scalar(text("SELECT count(*) FROM app.user_profile WHERE user_no=:name"), {"name": first}),
                        await reader.scalar(text("SELECT count(*) FROM app.model_call_log WHERE id=:id"), {"id": log.id}),
                    )

            assert await snapshot() == (0, 1)
            await business.rollback()
            assert await snapshot() == (0, 1)

            second = "log_failure_" + uuid4().hex
            business.add(UserProfile(tenant_id=tenant, user_no=second))
            await business.flush()
            with pytest.raises(DBAPIError):
                await ModelCallLogService().create_log(
                    tenant_id=tenant, provider="x" * 65, model_name="mock",
                    model_type="llm", call_type="chat", status="failed")
            assert business.is_active
            await business.commit()
            async with AsyncSessionLocal() as reader:
                assert await reader.scalar(text(
                    "SELECT count(*) FROM app.user_profile WHERE user_no=:name"), {"name": second}) == 1
            print("WS04 log independent, rollback isolated, business commit verified")

    case_client.portal.call(scenario)


def test_prompt_foreign_key_visibility(case_client):
    tenant = UUID(case_client.tenant)

    async def scenario():
        async with AsyncSessionLocal() as business:
            prompt = PromptTemplate(tenant_id=tenant, template_key=uuid4().hex,
                                    name="case", scene="transaction")
            business.add(prompt)
            await business.flush()
            version = PromptVersion(tenant_id=tenant, template_id=prompt.id,
                                    version=1, content="case")
            business.add(version)
            await business.flush()
            params = dict(tenant_id=tenant, provider="mock", model_name="mock",
                          model_type="llm", call_type="chat", status="success",
                          prompt_template_id=prompt.id, prompt_version_id=version.id)
            with pytest.raises(ValueError, match="not independently visible"):
                await ModelCallLogService().create_log(**params)
            assert business.is_active
            await business.commit()
            log = await ModelCallLogService().create_log(**params)
            async with AsyncSessionLocal() as reader:
                row = (await reader.execute(text(
                    "SELECT prompt_template_id,prompt_version_id FROM app.model_call_log WHERE id=:id"),
                    {"id": log.id})).one()
                assert tuple(row) == (prompt.id, version.id)
            print("WS04 prompt foreign key retained after committed visibility")

    case_client.portal.call(scenario)


def test_original_model_error_survives_real_log_error(case_client, caplog):
    tenant = UUID(case_client.tenant)
    original = ModelGatewayException(code="UPSTREAM_FAILURE", message="upstream failure")
    provider_name = "case-fault-provider"
    observed = {"model_called": False, "database_failure": False}

    class Provider:
        async def chat(self, request, *, target):
            observed["model_called"] = True
            raise original

    router = model_test_router(Provider(), provider_name)
    class FailingLogService(ModelCallLogService):
        async def create_log(self, **kwargs):
            # Force a real PostgreSQL varchar(128) failure during the insert.
            kwargs["error_code"] = "x" * 129
            try:
                return await super().create_log(**kwargs)
            except DBAPIError as exc:
                assert getattr(exc.orig, "sqlstate", None) == "22001"
                observed["database_failure"] = True
                raise

    gateway = ModelGateway(provider_router=router, log_service=FailingLogService())

    async def scenario():
        async with AsyncSessionLocal() as business:
            profile = UserProfile(tenant_id=tenant, user_no="original_" + uuid4().hex)
            business.add(profile)
            await business.flush()
            with pytest.raises(ModelGatewayException) as caught:
                await gateway.chat(ChatRequest(tenant_id=tenant, provider=provider_name,
                    messages=[LLMMessage(role="user", content="test")]))
            assert caught.value is original and business.is_active
            assert observed == {"model_called": True, "database_failure": True}
            await business.commit()
            async with AsyncSessionLocal() as reader:
                assert await reader.scalar(text(
                    "SELECT count(*) FROM app.user_profile WHERE id=:id"), {"id": profile.id}) == 1
        assert "recording the failure also failed" in caplog.text
        print("WS04 original model error retained on real log failure")

    case_client.portal.call(scenario)


def test_content_and_agent_gateways_keep_business_transaction(case_client):
    tenant = UUID(case_client.tenant)

    async def scenario():
        async with AsyncSessionLocal() as business:
            profile = UserProfile(tenant_id=tenant, user_no="gateway_" + uuid4().hex)
            business.add(profile)
            await business.flush()
            profile_id = profile.id
            request_ids = [uuid4().hex for _ in range(3)]
            response = await ContentGenerationService()._call_model_gateway(
                business, tenant_id=tenant, rendered_prompt="case", model_config={"provider": "mock"},
                prompt_template_id=None, prompt_version_id=None, request_id=request_ids[0])
            assert response.provider == "mock"
            for service, request_id in (
                (OperationCopilotAgentService(business), request_ids[1]),
                (ShoppingGuideAgentService(business), request_ids[2]),
            ):
                result = await service.model_gateway.chat(ChatRequest(
                    tenant_id=tenant, provider="mock", request_id=request_id,
                    messages=[LLMMessage(role="user", content="case")]))
                assert result.provider == "mock"
            async with AsyncSessionLocal() as reader:
                assert await reader.scalar(text(
                    "SELECT count(*) FROM app.user_profile WHERE id=:id"), {"id": profile_id}) == 0
                for request_id in request_ids:
                    assert await reader.scalar(text(
                        "SELECT count(*) FROM app.model_call_log WHERE request_id=:id"),
                        {"id": request_id}) == 1
            await business.rollback()
            async with AsyncSessionLocal() as reader:
                assert await reader.scalar(text(
                    "SELECT count(*) FROM app.user_profile WHERE id=:id"), {"id": profile_id}) == 0
            print("WS04 content and agent gateways retain independent model logs")

    case_client.portal.call(scenario)


def test_llm_api_chat_and_embeddings(case_client):
    headers = {"Authorization": "Bearer " + case_client.sign_in("viewer")}
    chat = case_client.post("/api/v1/llm/chat", headers=headers, json={
        "tenant_id": case_client.tenant, "provider": "mock",
        "messages": [{"role": "user", "content": "case"}],
    })
    embedding = case_client.post("/api/v1/llm/embeddings", headers=headers, json={
        "tenant_id": case_client.tenant, "provider": "mock", "texts": ["case"],
    })
    assert chat.status_code == embedding.status_code == 200
    assert chat.json()["data"]["provider"] == embedding.json()["data"]["provider"] == "mock"

    async def verify():
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(text("""
                SELECT call_type,status FROM app.model_call_log
                WHERE tenant_id=:tenant AND request_id IN (:chat,:embedding)
            """), {"tenant": UUID(case_client.tenant),
                     "chat": chat.json()["request_id"],
                     "embedding": embedding.json()["request_id"]})).all()
            assert set(rows) == {("chat", "success"), ("embedding", "success")}
            print("WS04 LLM API writes independent model logs")

    case_client.portal.call(verify)


@pytest.mark.parametrize("mode", ["success", "embedding_count", "vector", "keyword", "commit", "after_commit", "post_refresh"])
def test_upload_transaction(case_client, ws02_case, monkeypatch, mode):
    tenant = UUID(case_client.tenant)
    token = case_client.sign_in("admin")
    info = case_client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + token}).json()["data"]["user"]
    for key in ("tenant_id", "account_id", "user_id"):
        info[key] = UUID(info[key])
    admin = CurrentUser(**info)
    request_id = uuid4().hex
    title = "upload_" + uuid4().hex
    storage = Mock()
    storage.put_bytes.return_value = SimpleNamespace(bucket="test", object_key="test",
                                                     size=15, content_type="text/plain")
    vector, keyword = Mock(), Mock()
    if mode == "vector":
        vector.upsert_chunks.side_effect = RuntimeError("vector failure")
    if mode == "keyword":
        keyword.upsert_chunks.side_effect = RuntimeError("keyword failure")
    monkeypatch.setattr(KnowledgeService, "_build_minio_storage_client", lambda self: storage)
    monkeypatch.setattr(KnowledgeService, "_build_vector_store", lambda self: vector)
    monkeypatch.setattr(KnowledgeService, "_build_opensearch_keyword_store", lambda self: keyword)
    embed = RagEmbedder.embed_texts

    async def checking_embed(self, **kwargs):
        values = await embed(self, **kwargs)
        async with AsyncSessionLocal() as reader:
            docs = await reader.scalar(text(
                "SELECT count(*) FROM app.knowledge_document WHERE tenant_id=:tenant AND title=:title"),
                {"tenant": tenant, "title": title})
            logs = await reader.scalar(text(
                "SELECT count(*) FROM app.model_call_log WHERE tenant_id=:tenant AND request_id=:req"),
                {"tenant": tenant, "req": request_id})
            assert (docs, logs) == (0, 1)
        return [] if mode == "embedding_count" else values

    monkeypatch.setattr(RagEmbedder, "embed_texts", checking_embed)

    async def scenario():
        async with AsyncSessionLocal() as db, aclosing(bind_principal(admin, db)) as binding:
            await anext(binding)
            if mode == "commit":
                def fail_before_commit(session):
                    # Abort the live PostgreSQL transaction at the commit boundary.
                    session.connection().exec_driver_sql("SELECT 1 / 0")
                event.listen(db.sync_session, "before_commit", fail_before_commit)
            if mode == "after_commit":
                def fail_after_commit(session):
                    raise RuntimeError("commit acknowledgement failure")
                event.listen(db.sync_session, "after_commit", fail_after_commit)
            if mode == "post_refresh":
                real_commit, real_refresh = db.commit, db.refresh
                committed = False

                async def commit():
                    nonlocal committed
                    await real_commit()
                    committed = True

                async def refresh(*args, **kwargs):
                    if committed:
                        raise RuntimeError("post-commit refresh failure")
                    return await real_refresh(*args, **kwargs)

                monkeypatch.setattr(db, "commit", commit)
                monkeypatch.setattr(db, "refresh", refresh)

            async def upload():
                return await KnowledgeService().upload_document(
                    db, tenant_id=tenant, title=title, owns_transaction=True,
                    request_id=request_id,
                    file=UploadFile(filename="source.txt", file=BytesIO(b"independent transaction test")))

            if mode in ("success", "post_refresh"):
                response = await upload()
                assert response.document.status == "indexed" and response.chunk_count == 1
            else:
                with pytest.raises(BusinessException) as failure:
                    await upload()
                if mode in ("commit", "after_commit"):
                    assert failure.value.code == "KNOWLEDGE_COMMIT_OUTCOME_UNKNOWN"

        async with AsyncSessionLocal() as reader:
            doc = (await reader.execute(text(
                "SELECT id,status FROM app.knowledge_document WHERE tenant_id=:tenant AND title=:title"),
                {"tenant": tenant, "title": title})).one_or_none()
            logs = await reader.scalar(text(
                "SELECT count(*) FROM app.model_call_log WHERE tenant_id=:tenant AND request_id=:req"),
                {"tenant": tenant, "req": request_id})
            chunks = await reader.scalar(text("""
                SELECT count(*) FROM app.knowledge_chunk c
                JOIN app.knowledge_document d ON d.id=c.document_id
                WHERE d.tenant_id=:tenant AND d.title=:title
            """), {"tenant": tenant, "title": title})
            assert logs == 1
            if mode in ("success", "post_refresh", "after_commit"):
                assert doc is not None and doc.status == "indexed" and chunks == 1
                storage.delete_object_safely.assert_not_called()
            else:
                assert doc is None and chunks == 0
                if mode == "commit":
                    storage.delete_object_safely.assert_not_called()
                else:
                    storage.delete_object_safely.assert_called_once()
            print("WS04 upload", mode, "document", bool(doc), "chunks", chunks, "logs", logs)

    case_client.portal.call(scenario)


def test_upload_requires_explicit_transaction_owner(case_client):
    async def scenario():
        async with AsyncSessionLocal() as db:
            with pytest.raises(ValueError, match="requires ownership"):
                await KnowledgeService().upload_document(
                    db, tenant_id=UUID(case_client.tenant),
                    file=UploadFile(filename="source.txt", file=BytesIO(b"test")))
    case_client.portal.call(scenario)
