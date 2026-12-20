# -*- coding: utf-8 -*-
from __future__ import annotations

"""
创建时间    :2026/04/28 18:31
IDE       :PyCharm
作者      :董宏升
"""
# 每次解决问题，我都在成长，不要着急，不要气馁！
import json
from typing import TypeVar

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import success_response
from app.core.auth_dependencies import CurrentUser, ensure_tenant_allowed, require_current_user
from app.core.exceptions import ValidationException
from app.db.session import get_db_session
from app.llm.gateway import build_model_gateway
from app.llm.schemas import ChatRequest, EmbeddingRequest
from app.llm.stream_cleanup import closing_stream
from app.services.model_call_log_service import (
    InvalidModelLogPromptReference, ModelCallLogService, validate_model_log_prompt_reference,
)

router = APIRouter()
LLMRequest = TypeVar("LLMRequest", ChatRequest, EmbeddingRequest)


class ClosingStreamingResponse(StreamingResponse):
    async def stream_response(self, send):
        async with closing_stream(self.body_iterator):
            await super().stream_response(send)


def get_request_id(request: Request, fallback: str | None = None) -> str | None:
    return getattr(request.state, "request_id", None) or fallback


async def _checked_request(
        payload: LLMRequest, request: Request,
        db_session: AsyncSession, current_user: CurrentUser,
) -> LLMRequest:
    tenant_id = ensure_tenant_allowed(payload.tenant_id, current_user)
    try:
        await validate_model_log_prompt_reference(
            db_session, tenant_id=tenant_id, prompt_template_id=payload.prompt_template_id,
            prompt_version_id=payload.prompt_version_id,
        )
    except InvalidModelLogPromptReference:
        raise ValidationException("Invalid Prompt reference") from None
    return payload.model_copy(update={
        "tenant_id": tenant_id,
        "request_id": get_request_id(request, payload.request_id),
        "user_id": current_user.user_id,
    })


@router.post("/chat")
async def chat(
        payload: ChatRequest,
        request: Request,
        db_session: AsyncSession = Depends(get_db_session),
        current_user: CurrentUser = Depends(require_current_user),
):
    payload = await _checked_request(payload, request, db_session, current_user)

    gateway = build_model_gateway(
        log_service=ModelCallLogService(),
    )
    result = await gateway.chat(payload)

    return success_response(
        data=result.model_dump(mode="json"),
        request_id=payload.request_id,
    )


@router.post("/embeddings")
async def embeddings(
        payload: EmbeddingRequest,
        request: Request,
        db_session: AsyncSession = Depends(get_db_session),
        current_user: CurrentUser = Depends(require_current_user),
):
    payload = await _checked_request(payload, request, db_session, current_user)

    gateway = build_model_gateway(
        log_service=ModelCallLogService(),
    )
    result = await gateway.embeddings(payload)

    return success_response(
        data=result.model_dump(mode="json"),
        request_id=payload.request_id,
    )


@router.post("/chat/stream")
async def stream_chat(
        payload: ChatRequest,
        request: Request,
        db_session: AsyncSession = Depends(get_db_session),
        current_user: CurrentUser = Depends(require_current_user),
):
    """
    SSE 流式输出测试接口。

    本接口返回 text/event-stream，不走普通 JSON 包裹。
    原因：SSE 协议要求持续返回 data: xxx 格式的事件流。
    但仍然返回 X-Request-ID，满足请求追踪要求。
    """
    payload = await _checked_request(payload, request, db_session, current_user)

    # Authentication's read transaction must not keep its connection during
    # the model stream. The dependency's later close remains idempotent.
    await db_session.close()

    gateway = build_model_gateway(
        log_service=ModelCallLogService(),
    )

    # Resolve and validate before sending HTTP response headers.
    model_stream = gateway.stream_chat(payload)

    async def event_generator():
        try:
            async with closing_stream(model_stream) as stream:
                async for chunk in stream:
                    yield f"data: {json.dumps({'content': chunk}, ensure_ascii=False)}\n\n"
        except Exception as exc:
            # Abort after headers without passing raw Provider or cleanup
            # exceptions to the server logger. Leave transport errors to ASGI.
            raise RuntimeError(f"MODEL_STREAM_FAILED exception_type={type(exc).__name__}") from None
        yield "data: [DONE]\n\n"

    return ClosingStreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "X-Request-ID": payload.request_id or "",
        },
    )
