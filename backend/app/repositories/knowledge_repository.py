# -*- coding: utf-8 -*-
from __future__ import annotations

"""
创建时间    :2026/05/01 22:43
IDE       :PyCharm
作者      :董宏升
"""
# 每次解决问题，我都在成长，不要着急，不要气馁！
from typing import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.core.exceptions import ForbiddenException
from app.core.resource_authorization import AuthorizationService, principal_for
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument


class KnowledgeRepository:
    """
    知识库数据库访问层。

    只负责 PostgreSQL 数据访问，不负责解析、切片、Embedding、Qdrant。
    """

    def __init__(self, db_session: AsyncSession) -> None:
        self.db_session = db_session

    async def create_document(
        self,
        document: KnowledgeDocument,
    ) -> KnowledgeDocument:
        principal_for(self.db_session, document.tenant_id, write=True)
        self.db_session.add(document)
        await self.db_session.flush()
        await self.db_session.refresh(document)
        return document

    async def update_document_status(
        self,
        *,
        tenant_id: UUID,
        document_id: UUID,
        status: str | None = None,
        parser_status: str | None = None,
    ) -> KnowledgeDocument | None:
        principal_for(self.db_session, tenant_id, write=True)
        document = await self.get_document_by_id(tenant_id=tenant_id, document_id=document_id)

        if document is None:
            return None

        if status is not None:
            document.status = status

        if parser_status is not None:
            document.parser_status = parser_status

        await self.db_session.flush()
        await self.db_session.refresh(document)

        return document

    def _documents(self, tenant_id):
        principal_for(self.db_session, tenant_id)
        return select(KnowledgeDocument).options(raiseload("*")).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.deleted_at.is_(None),
        ).execution_options(populate_existing=True)

    async def _one(self, tenant_id, condition):
        actor = principal_for(self.db_session, tenant_id)
        doc = await self.db_session.scalar(self._documents(tenant_id).where(condition))
        if doc is not None and AuthorizationService.allows(actor, doc, "read"):
            return doc
        return None

    async def get_document_by_id(self, *, tenant_id: UUID, document_id: UUID):
        return await self._one(tenant_id, KnowledgeDocument.id == document_id)

    async def get_document_by_no(self, *, tenant_id: UUID, document_no: str):
        return await self._one(tenant_id, KnowledgeDocument.document_no == document_no)

    async def list_documents(self, *, tenant_id: UUID, page: int, page_size: int,
                             status: str | None = None, keyword: str | None = None):
        actor = principal_for(self.db_session, tenant_id)
        stmt = self._documents(tenant_id)
        if status:
            stmt = stmt.where(KnowledgeDocument.status == status)
        if keyword:
            stmt = stmt.where(KnowledgeDocument.title.ilike(f"%{keyword}%"))
        stmt = stmt.order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        # Apply the same policy before counting and paging, including malformed legacy rows.
        start = (page - 1) * page_size
        items, total = [], 0
        rows = await self.db_session.stream_scalars(stmt.execution_options(yield_per=128))
        async for doc in rows:
            if AuthorizationService.allows(actor, doc, "read"):
                if start <= total < start + page_size:
                    items.append(doc)
                total += 1
        return items, total

    async def retrieval_scope(self, tenant_id: UUID) -> set[tuple[UUID, UUID]]:
        """Snapshot allowed document/chunk pairs before calling an external retriever."""
        actor = principal_for(self.db_session, tenant_id)
        stmt = self._documents(tenant_id).with_only_columns(
            KnowledgeDocument.id, KnowledgeDocument.tenant_id, KnowledgeDocument.status,
            KnowledgeDocument.deleted_at, KnowledgeDocument.acl_json, KnowledgeChunk.id.label("chunk_id"),
        ).join(
            KnowledgeChunk, KnowledgeChunk.document_id == KnowledgeDocument.id
        ).where(KnowledgeChunk.tenant_id == tenant_id, KnowledgeChunk.deleted_at.is_(None))
        rows = await self.db_session.stream(stmt.execution_options(yield_per=256))
        return {(doc.id, doc.chunk_id) async for doc in rows
                if AuthorizationService.allows(actor, doc, "read", retrieval=True)}

    async def create_chunks(self, chunks: Sequence[KnowledgeChunk]):
        for chunk in chunks:
            principal_for(self.db_session, chunk.tenant_id, write=True)
        for tenant_id, document_id in {(c.tenant_id, c.document_id) for c in chunks}:
            if not await self.get_document_by_id(tenant_id=tenant_id, document_id=document_id):
                raise ForbiddenException("Knowledge permission denied")
        self.db_session.add_all(list(chunks))
        await self.db_session.flush()
        return list(chunks)

    async def _chunks(self, tenant_id, condition):
        actor = principal_for(self.db_session, tenant_id)
        stmt = (
            select(KnowledgeChunk, KnowledgeDocument).options(raiseload("*"))
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(KnowledgeChunk.tenant_id == tenant_id, KnowledgeDocument.tenant_id == tenant_id,
                   KnowledgeChunk.deleted_at.is_(None), KnowledgeDocument.deleted_at.is_(None),
                   condition)
            .order_by(KnowledgeChunk.chunk_no.asc())
            .execution_options(populate_existing=True)
        )
        rows = await self.db_session.execute(stmt)
        return [(chunk, doc) for chunk, doc in rows
                if AuthorizationService.allows(actor, doc, "read", retrieval=True)]

    async def list_chunks_by_document_id(self, *, tenant_id: UUID, document_id: UUID):
        rows = await self._chunks(tenant_id, KnowledgeChunk.document_id == document_id)
        return [chunk for chunk, _ in rows]

    async def get_chunk_by_id(self, *, tenant_id: UUID, chunk_id: UUID):
        rows = await self._chunks(tenant_id, KnowledgeChunk.id == chunk_id)
        return rows[0][0] if rows else None

    async def get_chunks_with_documents_by_ids(self, *, tenant_id: UUID, chunk_ids: Sequence[UUID]):
        return await self._chunks(tenant_id, KnowledgeChunk.id.in_(chunk_ids))
