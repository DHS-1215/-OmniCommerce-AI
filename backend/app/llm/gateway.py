# -*- coding: utf-8 -*-
from __future__ import annotations

"""
创建时间    :2026/04/28 18:17
IDE       :PyCharm
作者      :董宏升
"""
# 每次解决问题，我都在成长，不要着急，不要气馁！
import logging
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from app.core.exceptions import BaseAppException, ModelGatewayException
from app.llm.base import BaseModelProvider, validate_extra_body
from app.llm.evaluation_context import bind_model_request
from app.llm.router import ModelProviderRouter, build_default_provider_router
from app.llm.schemas import ChatRequest, ChatResponse, EmbeddingRequest, EmbeddingResponse, Operation, ResolvedTarget, StreamModelReport, StreamUsageReport
from app.llm.stream_cleanup import closing_stream
from app.services.model_call_log_service import ModelCallLogService

logger = logging.getLogger(__name__)


def get_retry_count(exc: ModelGatewayException) -> int | None:
    if not exc.data:
        return None

    retry_count = exc.data.get("retry_count")
    if isinstance(retry_count, int):
        return retry_count

    return None


class ModelGateway:
    """
    统一模型网关。

    后续所有 LLM / Embedding 调用都应该从这里进入。
    """

    def __init__(
            self,
            provider_router: ModelProviderRouter | None,
            log_service: ModelCallLogService | Any,
    ) -> None:
        self.provider_router = provider_router
        self.log_service = log_service

    def _resolve(
        self, operation: Operation, request: ChatRequest | EmbeddingRequest,
    ) -> tuple[ResolvedTarget, BaseModelProvider]:
        try:
            validate_extra_body(request.extra_body)
            router = self.provider_router
            if router is None:
                router = build_default_provider_router()
            return router.resolve(operation, request.provider, request.model)
        except BaseAppException as exc:
            logger.info("Model request rejected operation=%s code=%s request_id=%r",
                        operation, exc.code, (request.request_id or "")[:128])
            raise

    @staticmethod
    def _route_metadata(
        request: ChatRequest | EmbeddingRequest, target: ResolvedTarget, reported: str | None = None,
    ) -> dict[str, Any]:
        metadata = {
            "requested_model": request.model,
            "internal_model_id": target.internal_model_id,
            "provider_type": target.provider_type,
            "selection_source": target.selection_source,
            "capability_version": target.capability_version,
            "parameter_policy_version": target.parameter_policy_version,
        }
        if reported and len(reported) <= 128 and reported.isprintable():
            metadata["provider_reported_model"] = reported
        return metadata

    async def _write_call_log(self, **values: Any) -> None:
        if values.get("case_execution_id") is not None:
            metadata = values.get("metadata_json", {})
            values["metadata_json"] = {
                key: metadata[key] for key in (
                    "provider_type", "internal_model_id", "selection_source", "capability_version",
                    "parameter_policy_version", "provider_reported_model", "retry_count",
                    "stream", "chunk_count", "embedding_count",
                ) if key in metadata
            }
        await self.log_service.create_log(**values)

    async def _record_failure(self, original_error: Exception, **values: Any) -> None:
        try:
            await self._write_call_log(**values)
        except Exception as log_error:
            logger.error(
                "Model call failed (%s); recording the failure also failed (%s) "
                "code=MODEL_AUDIT_WRITE_FAILED model_error_code=%s logical_call_id=%s",
                type(original_error).__name__, type(log_error).__name__,
                values["error_code"], values["logical_call_id"],
            )
            original_error.add_note(
                f"Model failure logging failed: {type(log_error).__name__}"
            )

    async def chat(self, request: ChatRequest) -> ChatResponse:
        request = bind_model_request(request)
        identity = {"logical_call_id": uuid4(), "case_execution_id": request.evaluation_case_execution_id}
        target, provider = self._resolve("chat", request)
        start = time.perf_counter()

        try:
            response = await provider.chat(
                request, target=target
            )

            await self._write_call_log(
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="llm",
                call_type="chat",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                total_tokens=response.usage.total_tokens,
                latency_ms=response.latency_ms,
                status="success",
                metadata_json={
                    **self._route_metadata(request, target, response.provider_reported_model),
                    "retry_count": 0,
                },
            )

            return response

        except ModelGatewayException as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            await self._record_failure(
                exc,
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="llm",
                call_type="chat",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                latency_ms=latency_ms,
                status="failed",
                error_code=exc.code,
                metadata_json={
                    **self._route_metadata(request, target),
                    "retry_count": get_retry_count(exc),
                },
            )
            raise

        except Exception as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            await self._record_failure(
                exc,
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="llm",
                call_type="chat",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                latency_ms=latency_ms,
                status="failed",
                error_code="MODEL_CALL_FAILED",
                metadata_json=self._route_metadata(request, target),
            )
            raise ModelGatewayException(
                code="MODEL_CALL_FAILED",
                message="Model call failed",
            ) from exc

    async def embeddings(self, request: EmbeddingRequest) -> EmbeddingResponse:
        request = bind_model_request(request)
        identity = {"logical_call_id": uuid4(), "case_execution_id": request.evaluation_case_execution_id}
        target, provider = self._resolve("embedding", request)
        start = time.perf_counter()

        try:
            response = await provider.embeddings(
                request, target=target
            )

            await self._write_call_log(
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="embedding",
                call_type="embedding",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                total_tokens=response.usage.total_tokens,
                latency_ms=response.latency_ms,
                status="success",
                metadata_json={
                    **self._route_metadata(request, target, response.provider_reported_model),
                    "embedding_count": len(response.embeddings),
                    "retry_count": 0,
                },
            )

            return response

        except ModelGatewayException as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            await self._record_failure(
                exc,
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="embedding",
                call_type="embedding",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                latency_ms=latency_ms,
                status="failed",
                error_code=exc.code,
                metadata_json={
                    **self._route_metadata(request, target),
                    "retry_count": get_retry_count(exc),
                },
            )
            raise

        except Exception as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            await self._record_failure(
                exc,
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="embedding",
                call_type="embedding",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                latency_ms=latency_ms,
                status="failed",
                error_code="MODEL_EMBEDDING_CALL_FAILED",
                metadata_json=self._route_metadata(request, target),
            )
            raise ModelGatewayException(
                code="MODEL_EMBEDDING_CALL_FAILED",
                message="Model embedding call failed",
            ) from exc

    def stream_chat(self, request: ChatRequest) -> AsyncIterator[str]:
        request = bind_model_request(request)
        target, provider = self._resolve("stream_chat", request)
        return self._stream_chat(request, target, provider)

    async def _stream_chat(
        self, request: ChatRequest, target: ResolvedTarget, provider: BaseModelProvider,
    ) -> AsyncIterator[str]:
        identity = {"logical_call_id": uuid4(), "case_execution_id": request.evaluation_case_execution_id}
        start = time.perf_counter()
        chunk_count = 0
        reported_model = None
        reported_usage = None

        try:
            async with closing_stream(provider.stream_chat(
                    request, target=target
            )) as stream:
                async for chunk in stream:
                    if isinstance(chunk, StreamModelReport):
                        reported_model = chunk.model
                        continue
                    if isinstance(chunk, StreamUsageReport):
                        reported_usage = chunk
                        continue
                    chunk_count += 1
                    yield chunk

            latency_ms = int((time.perf_counter() - start) * 1000)
            try:
                await self._write_call_log(
                    **identity,
                    tenant_id=request.tenant_id,
                    request_id=request.request_id,
                    user_id=request.user_id,
                    provider=target.provider_instance_id,
                    model_name=target.upstream_model_id,
                    model_type="llm",
                    call_type="stream_chat",
                    prompt_template_id=request.prompt_template_id,
                    prompt_version_id=request.prompt_version_id,
                    input_tokens=reported_usage.input_tokens if reported_usage else None,
                    output_tokens=reported_usage.output_tokens if reported_usage else None,
                    total_tokens=reported_usage.total_tokens if reported_usage else None,
                    latency_ms=latency_ms,
                    status="success",
                    metadata_json={
                        **self._route_metadata(request, target, reported_model),
                        "stream": True,
                        "chunk_count": chunk_count,
                        "retry_count": 0,
                    },
                )
            except Exception as exc:
                logger.error(
                    "Unable to persist successful stream model-call log "
                    "code=MODEL_AUDIT_WRITE_FAILED exception_type=%s logical_call_id=%s",
                    type(exc).__name__, identity["logical_call_id"],
                )

        except ModelGatewayException as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            await self._record_failure(
                exc,
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="llm",
                call_type="stream_chat",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                latency_ms=latency_ms,
                status="failed",
                error_code=exc.code,
                metadata_json={
                    "stream": True,
                    "chunk_count": chunk_count,
                    **self._route_metadata(request, target, reported_model),
                    "retry_count": get_retry_count(exc),
                },
            )
            raise

        except Exception as exc:
            await self._record_failure(
                exc,
                **identity,
                tenant_id=request.tenant_id,
                request_id=request.request_id,
                user_id=request.user_id,
                provider=target.provider_instance_id,
                model_name=target.upstream_model_id,
                model_type="llm",
                call_type="stream_chat",
                prompt_template_id=request.prompt_template_id,
                prompt_version_id=request.prompt_version_id,
                latency_ms=int((time.perf_counter() - start) * 1000),
                status="failed",
                error_code="MODEL_STREAM_FAILED",
                metadata_json={**self._route_metadata(request, target, reported_model),
                               "stream": True, "chunk_count": chunk_count},
            )
            raise


def build_model_gateway(log_service: ModelCallLogService) -> ModelGateway:
    return ModelGateway(
        provider_router=None,
        log_service=log_service,
    )
