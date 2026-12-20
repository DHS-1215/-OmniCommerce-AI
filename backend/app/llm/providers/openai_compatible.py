# -*- coding: utf-8 -*-
from __future__ import annotations

"""
创建时间    :2026/04/28 18:00
IDE       :PyCharm
作者      :董宏升
"""
# 每次解决问题，我都在成长，不要着急，不要气馁！
import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import ModelGatewayException
from app.llm.base import BaseModelProvider, validate_extra_body
from app.llm.stream_cleanup import finish_cleanup
from app.llm.schemas import (
    ChatRequest,
    ChatResponse,
    EmbeddingRequest,
    EmbeddingResponse,
    ResolvedTarget,
    StreamModelReport, StreamUsageReport,
    TokenUsage,
)

@asynccontextmanager
async def _preserve_stream_error(manager, resource_name):
    resource = await manager.__aenter__()
    try:
        yield resource
    except BaseException as original:
        await finish_cleanup(manager.__aexit__(type(original), original, original.__traceback__),
                             original=original, error_message=f"Failed to close model HTTP {resource_name}")
        raise
    else:
        await finish_cleanup(manager.__aexit__(None, None, None),
                             error_message=f"Failed to close model HTTP {resource_name}")


class OpenAICompatibleProvider(BaseModelProvider):
    """
    OpenAI-compatible Provider。

    支持普通 chat / embeddings 调用。
    对 timeout、network error、5xx 做失败重试。
    400 / 401 / 403 不重试。
    """

    provider_name = "openai_compatible"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.base_url = self.settings.llm_base_url.rstrip("/")
        self.api_key = self.settings.llm_api_key
        self.timeout_seconds = self.settings.llm_timeout_seconds
        self.max_retries = self.settings.llm_max_retries

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_AUTH_MISSING",
                message="LLM_API_KEY is not configured",
            )

        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _usage_from_response(data: dict[str, Any]) -> TokenUsage:
        usage = data.get("usage") or {}
        return TokenUsage(
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
        )

    @staticmethod
    def _is_retryable_status(status_code: int) -> bool:
        return status_code >= 500

    @staticmethod
    def _build_http_exception(response: httpx.Response) -> ModelGatewayException:
        message = f"Model provider HTTP error: {response.status_code}"

        return ModelGatewayException(
            code="MODEL_PROVIDER_HTTP_ERROR",
            message=message,
            data={
                "status_code": response.status_code,
            },
        )

    async def _request_with_retry(
            self,
            *,
            method: str,
            url: str,
            json_body: dict[str, Any],
    ) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.request(
                        method,
                        url,
                        headers=self._headers(),
                        json=json_body,
                    )

                if response.status_code in {400, 401, 403}:
                    raise self._build_http_exception(response)

                if self._is_retryable_status(response.status_code):
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.2 * (attempt + 1))
                        continue

                    exc = self._build_http_exception(response)
                    exc.data = {
                        **(exc.data or {}),
                        "retry_count": attempt,
                    }
                    raise exc

                response.raise_for_status()
                return response

            except httpx.TimeoutException as exc:
                if attempt < self.max_retries:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue

                raise ModelGatewayException(
                    code="MODEL_PROVIDER_TIMEOUT",
                    message="Model provider request timeout",
                    data={
                        "retry_count": attempt,
                    },
                ) from exc

            except httpx.NetworkError as exc:
                if attempt < self.max_retries:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue

                raise ModelGatewayException(
                    code="MODEL_PROVIDER_NETWORK_ERROR",
                    message="Model provider network error",
                    data={
                        "retry_count": attempt,
                    },
                ) from exc

            except httpx.HTTPError as exc:
                raise ModelGatewayException(
                    code="MODEL_PROVIDER_HTTP_ERROR",
                    message="Model provider HTTP error",
                    data={
                        "retry_count": attempt,
                    },
                ) from exc

        raise ModelGatewayException(
            code="MODEL_PROVIDER_REQUEST_FAILED",
            message="Model provider request failed",
        )

    async def chat(self, request: ChatRequest, *, target: ResolvedTarget) -> ChatResponse:
        validate_extra_body(request.extra_body)
        model_name = target.upstream_model_id

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [message.model_dump() for message in request.messages],
            "stream": False,
        }

        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens

        start = time.perf_counter()

        try:
            response = await self._request_with_retry(
                method="POST",
                url=f"{self.base_url}/chat/completions",
                json_body=payload,
            )
            data = response.json()
        except json.JSONDecodeError as exc:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_INVALID_RESPONSE",
                message="Model provider returned invalid JSON",
            ) from exc

        try:
            content = data["choices"][0]["message"]["content"]
        except Exception as exc:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_INVALID_RESPONSE",
                message="Model provider response missing choices[0].message.content",
            ) from exc

        latency_ms = int((time.perf_counter() - start) * 1000)

        return ChatResponse(
            provider=target.provider_instance_id,
            model_name=model_name,
            content=content,
            usage=self._usage_from_response(data),
            latency_ms=latency_ms,
            raw_response_id=data.get("id"),
            provider_reported_model=data.get("model") if isinstance(data.get("model"), str) else None,
        )

    async def embeddings(self, request: EmbeddingRequest, *, target: ResolvedTarget) -> EmbeddingResponse:
        validate_extra_body(request.extra_body)
        model_name = target.upstream_model_id

        payload: dict[str, Any] = {
            "model": model_name,
            "input": request.texts,
        }

        start = time.perf_counter()

        try:
            response = await self._request_with_retry(
                method="POST",
                url=f"{self.base_url}/embeddings",
                json_body=payload,
            )
            data = response.json()
        except json.JSONDecodeError as exc:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_INVALID_RESPONSE",
                message="Model provider returned invalid JSON",
            ) from exc

        try:
            embeddings = [item["embedding"] for item in data["data"]]
        except Exception as exc:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_INVALID_RESPONSE",
                message="Model provider response missing embedding data",
            ) from exc

        latency_ms = int((time.perf_counter() - start) * 1000)

        return EmbeddingResponse(
            provider=target.provider_instance_id,
            model_name=model_name,
            embeddings=embeddings,
            usage=self._usage_from_response(data),
            latency_ms=latency_ms,
            raw_response_id=data.get("id"),
            provider_reported_model=data.get("model") if isinstance(data.get("model"), str) else None,
        )

    async def stream_chat(self, request: ChatRequest, *, target: ResolvedTarget) -> AsyncIterator[str | StreamModelReport | StreamUsageReport]:
        validate_extra_body(request.extra_body)
        model_name = target.upstream_model_id

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [message.model_dump() for message in request.messages],
            "stream": True,
        }
        if request._probe_stream_usage:
            payload["stream_options"] = {"include_usage": True}

        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens

        try:
            async with _preserve_stream_error(httpx.AsyncClient(timeout=self.timeout_seconds), "client") as client:
                async with _preserve_stream_error(client.stream(
                        "POST",
                        f"{self.base_url}/chat/completions",
                        headers=self._headers(),
                        json=payload,
                ), "stream") as response:
                    if response.status_code in {400, 401, 403}:
                        raise self._build_http_exception(response)

                    response.raise_for_status()

                    reported_model = None
                    stream_done = False
                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue

                        data_text = line.removeprefix("data:").strip()
                        if data_text == "[DONE]":
                            stream_done = True
                            break

                        try:
                            data = json.loads(data_text)
                        except json.JSONDecodeError:
                            continue

                        usage = data.get("usage")
                        if isinstance(usage, dict):
                            values = [usage.get(key) for key in
                                      ("prompt_tokens", "completion_tokens", "total_tokens")]
                            if (any(value is not None for value in values) and
                                    all(value is None or type(value) is int and 0 <= value <= 2147483647
                                        for value in values)):
                                yield StreamUsageReport(*values)
                        model = data.get("model")
                        if isinstance(model, str) and model != reported_model:
                            reported_model = model
                            yield StreamModelReport(model)

                        delta = (
                            (data.get("choices") or [{}])[0]
                            .get("delta", {})
                            .get("content")
                        )
                        if delta:
                            yield delta

                    if request._probe_stream_usage and not stream_done:
                        raise ModelGatewayException(
                            code="MODEL_PROVIDER_STREAM_INCOMPLETE",
                            message="Model provider stream ended before completion",
                        )

        except httpx.TimeoutException as exc:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_TIMEOUT",
                message="Model provider stream request timeout",
            ) from exc
        except httpx.NetworkError as exc:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_NETWORK_ERROR",
                message="Model provider stream network error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise ModelGatewayException(
                code="MODEL_PROVIDER_HTTP_ERROR",
                message=f"Model provider stream HTTP error: {exc.response.status_code}",
            ) from exc
