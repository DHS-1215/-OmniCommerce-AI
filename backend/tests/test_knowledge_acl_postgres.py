"""Run only with the attested WS-01 Case fixtures."""
from contextlib import aclosing
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from fastapi import UploadFile
from sqlalchemy import text

from app.api.v1.resource_context import bind_principal
from app.core.auth_dependencies import CurrentUser
from app.core.exceptions import ForbiddenException, UnauthorizedException
from app.db.session import AsyncSessionLocal
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.rag.retriever import HybridRetriever, RetrievalHit
from app.repositories.knowledge_repository import KnowledgeRepository
from app.services.knowledge_service import KnowledgeService
from app.tools.knowledge_tools import KnowledgeTools


@pytest.fixture
def documents(case_client):
    client = case_client
    tenant = UUID(client.tenant)
    headers = {r: {"Authorization": "Bearer " + client.sign_in(r)}
               for r in ("viewer", "operator", "admin")}

    def current(role):
        data = client.get("/api/v1/auth/me", headers=headers[role]).json()["data"]["user"]
        for key in ("tenant_id", "account_id", "user_id"):
            data[key] = UUID(data[key])
        return CurrentUser(**data)

    viewer, admin = current("viewer"), current("admin")

    def restricted(kind, subject):
        return dict(schema_version=1, visibility="restricted", grants=[
            dict(subject_type=kind, subject_id=str(subject), actions=["read"])
        ])

    async def seed():
        pairs = {}
        async with AsyncSessionLocal() as db:
            for title, acl in {
                "default": None, "empty": {}, "null": None, "legacy": {}, "invalid": {},
                "user": restricted("user", viewer.user_id), "role": restricted("role", "operator"),
                "foreign": restricted("user", viewer.user_id), "disabled": {}, "deleted": {},
                "removed_chunk": {},
            }.items():
                doc = KnowledgeDocument(
                    tenant_id=uuid4() if title == "foreign" else tenant,
                    document_no=title, title=title, acl_json=acl,
                    status="disabled" if title == "disabled" else "indexed",
                    deleted_at=datetime.now(timezone.utc) if title == "deleted" else None,
                )
                db.add(doc)
                await db.flush()
                chunk = KnowledgeChunk(
                    tenant_id=doc.tenant_id, document_id=doc.id, chunk_no="1", content=title,
                    deleted_at=datetime.now(timezone.utc) if title == "removed_chunk" else None,
                )
                db.add(chunk)
                await db.flush()
                pairs[title] = (doc.id, chunk.id)
            await db.execute(text("""
                UPDATE app.knowledge_document SET acl_json = CASE title
                  WHEN 'null' THEN NULL WHEN 'legacy' THEN '{}'::jsonb
                  ELSE '{"roles":["viewer"]}'::jsonb END
                WHERE tenant_id=:tenant AND title IN ('null','legacy','invalid')
            """), {"tenant": tenant})
            await db.commit()
        return pairs

    return viewer, admin, headers, client.portal.call(seed)


def test_acl_storage_and_access(case_client, documents):
    viewer, admin, headers, pairs = documents
    tenant = viewer.tenant_id
    call = case_client.portal.call

    async def snapshot():
        async with AsyncSessionLocal() as db:
            rows = await db.execute(text("""
                SELECT title,acl_json,status FROM app.knowledge_document WHERE tenant_id=:tenant
            """), {"tenant": tenant})
            return {title: (acl, status) for title, acl, status in rows}

    before = call(snapshot)
    assert before["default"] == before["empty"] == (
        {"schema_version": 1, "visibility": "tenant", "grants": []}, "indexed")
    assert before["null"][0] is None and before["legacy"][0] == {}
    path = "/api/v1/knowledge/documents"
    assert case_client.get(path, params={"tenant_id": str(tenant)}).status_code == 401
    assert case_client.get(path, headers=headers["viewer"],
                           params={"tenant_id": str(uuid4())}).status_code == 403
    common = {"default", "empty", "null", "legacy", "disabled", "removed_chunk"}
    for role, extra in [("viewer", {"user"}), ("admin", set()), ("operator", {"role"})]:
        titles = []
        for page in range(1, 5):
            result = case_client.get(path, headers=headers[role], params={
                "tenant_id": str(tenant), "page_size": 2, "page": page, "user_id": str(viewer.user_id),
            }).json()["data"]
            assert result["total"] == len(common | extra)
            titles.extend(item["title"] for item in result["items"])
        assert set(titles) == common | extra and len(titles) == len(set(titles))

    async def verify():
        async with AsyncSessionLocal() as db:
            repo = KnowledgeRepository(db)
            async with aclosing(bind_principal(viewer, db)) as binding:
                await anext(binding)
                allowed = {pairs[k] for k in ("default", "empty", "null", "legacy", "user")}
                assert await repo.retrieval_scope(tenant) == allowed
                rows = await repo.get_chunks_with_documents_by_ids(
                    tenant_id=tenant, chunk_ids=[c for _, c in pairs.values()])
                assert {(doc.id, chunk.id) for chunk, doc in rows} == allowed
                for title, (doc, chunk) in pairs.items():
                    assert bool(await repo.get_chunk_by_id(tenant_id=tenant, chunk_id=chunk)) == (
                        (doc, chunk) in allowed)
                    assert bool(await repo.list_chunks_by_document_id(
                        tenant_id=tenant, document_id=doc)) == ((doc, chunk) in allowed)
                    visible = title in common | {"user"}
                    assert bool(await repo.get_document_by_no(
                        tenant_id=tenant, document_no=title)) == visible
                    assert bool(await KnowledgeService().get_document(
                        db, tenant_id=tenant, document_id=doc)) == visible
                with pytest.raises(ForbiddenException):
                    await repo.update_document_status(
                        tenant_id=tenant, document_id=pairs["default"][0], status="disabled")
            with pytest.raises(UnauthorizedException):
                await repo.retrieval_scope(tenant)
            async with aclosing(bind_principal(admin, db)) as binding:
                await anext(binding)
                for key in ("user", "invalid", "deleted", "foreign"):
                    assert await repo.update_document_status(
                        tenant_id=tenant, document_id=pairs[key][0], status="disabled") is None
                await repo.update_document_status(
                    tenant_id=tenant, document_id=pairs["default"][0], status="disabled")
                await db.commit()

    call(verify)
    assert call(snapshot) == dict(before, default=(before["default"][0], "disabled"))
    print("WS03 storage, pagination, role, tenant, status, batch and parent ACL verified")


def test_search_boundary(case_client, documents, monkeypatch):
    viewer, admin, headers, pairs = documents
    calls = []

    async def candidates(self, **kwargs):
        calls.append(kwargs["user_id"])
        return [RetrievalHit(chunk, doc, 1.0, payload={"content": title})
                for title, (doc, chunk) in pairs.items() if title not in {"empty", "legacy", "null"}]

    monkeypatch.setattr(HybridRetriever, "retrieve", candidates)
    monkeypatch.setattr(KnowledgeService, "_build_vector_store", lambda self: None)
    monkeypatch.setattr(KnowledgeService, "_build_keyword_store", lambda self, db: None)
    monkeypatch.setattr("app.services.knowledge_service.build_model_gateway", lambda **kw: None)
    api = case_client.post("/api/v1/knowledge/search", headers=headers["viewer"],
                           json={"tenant_id": case_client.tenant, "query": "test", "top_k": 10})

    async def tool():
        async with AsyncSessionLocal() as db, aclosing(bind_principal(viewer, db)) as binding:
            await anext(binding)
            return await KnowledgeTools(db, KnowledgeService()).search_knowledge(
                tenant_id=viewer.tenant_id, user_id=admin.user_id, query="test", top_k=10)

    result = case_client.portal.call(tool)
    assert result.success
    for data in (result.data, api.json()["data"]):
        assert {item["content_snippet"] for item in data["items"]} == {"default", "user"}
    assert calls == [viewer.user_id, viewer.user_id]


def test_upload_acl(case_client, documents, monkeypatch):
    viewer, admin, headers, _ = documents
    storage = Mock()
    storage.put_bytes.return_value = SimpleNamespace(
        bucket="case", object_key="file.txt", size=10, content_type="text/plain")
    monkeypatch.setattr(KnowledgeService, "_build_minio_storage_client", lambda self: storage)
    monkeypatch.setattr(KnowledgeService, "_build_vector_store", lambda self: Mock())
    monkeypatch.setattr(KnowledgeService, "_build_opensearch_keyword_store", lambda self: Mock())
    monkeypatch.setattr("app.services.knowledge_service.build_model_gateway", lambda **kw: None)
    monkeypatch.setattr("app.services.knowledge_service.RagEmbedder.embed_texts",
                        AsyncMock(return_value=[[0.5]]))
    content = b"A short test document for case ingestion."
    path = "/api/v1/knowledge/documents/upload"
    for role, expected in [("viewer", 403), ("admin", 200)]:
        response = case_client.post(
            path, headers=headers[role], files={"file": ("file.txt", content, "text/plain")},
            data={"tenant_id": case_client.tenant, "title": "from-api",
                  "acl_json": '{"visibility":"restricted"}', "user_id": str(viewer.user_id)})
        assert response.status_code == expected
    acl = dict(schema_version=1, visibility="restricted", grants=[
        dict(subject_type="user", subject_id=str(viewer.user_id), actions=["read"])])

    async def upload():
        async with AsyncSessionLocal() as db, aclosing(bind_principal(admin, db)) as binding:
            await anext(binding)
            result = await KnowledgeService().upload_document(
                db, tenant_id=admin.tenant_id, title="from-service", acl_json=acl,
                owns_transaction=True,
                file=UploadFile(filename="file.txt", file=BytesIO(content)))
            assert result.chunk_count == 1
            assert await KnowledgeService().get_document(
                db, tenant_id=admin.tenant_id, document_id=result.document.id) is None
        async with AsyncSessionLocal() as db:
            rows = await db.execute(text("""
                SELECT d.title,d.acl_json,d.status,c.content FROM app.knowledge_document d
                JOIN app.knowledge_chunk c ON c.document_id=d.id AND c.tenant_id=d.tenant_id
                WHERE d.tenant_id=:tenant AND d.title IN ('from-api','from-service')
                ORDER BY d.title
            """), {"tenant": admin.tenant_id})
            stored = rows.all()
            assert [tuple(row[:3]) for row in stored] == [
                ("from-api", dict(schema_version=1, visibility="tenant", grants=[]), "indexed"),
                ("from-service", acl, "indexed"),
            ]
            # ParsedSection includes a generated heading before the source text.
            assert all(row.content.endswith(content.decode()) for row in stored)

    case_client.portal.call(upload)
    assert storage.put_bytes.call_count == 2
