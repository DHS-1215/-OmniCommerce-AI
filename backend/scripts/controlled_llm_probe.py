"""Bounded Gateway probe. Live execution requires an authorized WS-01 Case."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings
from app.llm.router import build_default_provider_router
from app.llm.schemas import ChatRequest, EmbeddingRequest, LLMMessage

OPERATIONS = ("chat", "stream_chat", "embedding")
USAGE_FIELDS = ("input_tokens", "output_tokens", "total_tokens")
WS03_PROVIDER = "openai_compatible"
WS03_CHAT_MODEL = "qwen4-max"
WS03_EMBEDDING_MODEL = "text-embedding-v3"
WS03_EMBEDDING_DIMENSION = 1024
WS03_BASE_URL = "https://ws-ywfba51dsg9nwh9w.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"


class ProbeError(Exception):
    pass


def load_probe_settings(*, ws03_live=False):
    # Translate the workspace credential only for the approved live probe.
    # An explicit LLM_API_KEY, including an empty value, remains authoritative.
    if ws03_live and "LLM_API_KEY" not in os.environ and "DASHSCOPE_API_KEY" in os.environ:
        return Settings(_env_file=None, LLM_API_KEY=os.environ["DASHSCOPE_API_KEY"])
    return Settings(_env_file=None)


class ObservedAudit:
    def __init__(self, delegate):
        self.delegate = delegate
        self.success = {}
        self.failed = False

    async def create_log(self, **values):
        try:
            result = await self.delegate.create_log(**values)
        except Exception:
            self.failed = True
            raise
        if values["status"] == "success":
            self.success[values["request_id"]] = {key: values.get(key) for key in USAGE_FIELDS}
        return result


async def verify_database(tenant):
    # Import only on the explicitly authorized path. WS-01 identity checks
    # occur in the engine creator before any SQL is executed.
    from sqlalchemy import select, text
    from fastapi import Request
    from fastapi.security import HTTPAuthorizationCredentials
    from app.core.auth_dependencies import _load_user_from_credentials
    from app.db.session import AsyncSessionLocal, AuditSessionLocal, case_identity
    from app.models.llm import ModelCallLog

    if case_identity is None:
        raise ProbeError("ISOLATED_CASE_REQUIRED")
    token = os.environ.get("WS03_PROBE_ACCESS_TOKEN")
    if not token:
        raise ProbeError("AUTHENTICATION_REQUIRED")
    request = Request({"type": "http", "headers": [], "method": "GET", "path": "/"})
    async with AsyncSessionLocal() as session:
        user = await _load_user_from_credentials(
            request, HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), session,
        )
    if user.tenant_id != tenant:
        raise ProbeError("TENANT_MISMATCH")
    request_id = "ws03-readiness-" + uuid4().hex
    async with AuditSessionLocal() as session:
        await session.execute(text("SELECT 1"))
        session.add(ModelCallLog(tenant_id=tenant, request_id=request_id,
                                 provider="probe", model_name="probe", model_type="llm",
                                 call_type="chat", status="success", logical_call_id=uuid4()))
        await session.flush()
        await session.rollback()
    async with AuditSessionLocal() as session:
        found = await session.scalar(select(ModelCallLog.id).where(
            ModelCallLog.tenant_id == tenant, ModelCallLog.request_id == request_id,
        ))
        if found is not None:
            raise ProbeError("AUDIT_READINESS_ROLLBACK_FAILED")


async def verify_audit(request_id, tenant, target, operation, *, expected_status="success"):
    from sqlalchemy import select
    from app.db.session import AuditSessionLocal
    from app.models.llm import ModelCallLog

    async with AuditSessionLocal() as session:
        stmt = select(
            ModelCallLog.input_tokens, ModelCallLog.output_tokens, ModelCallLog.total_tokens,
            ModelCallLog.provider, ModelCallLog.model_name, ModelCallLog.call_type, ModelCallLog.status,
        ).where(
            ModelCallLog.request_id == request_id, ModelCallLog.tenant_id == tenant,
        )
        row = (await session.execute(stmt)).one_or_none()
        if row is None or (row.provider, row.model_name, row.call_type, row.status) != (
                target.provider_instance_id, target.upstream_model_id, operation, expected_status):
            return None
        return {key: getattr(row, key) for key in USAGE_FIELDS}


async def run_probe(settings, provider, model, operations, *, live=False, authorized=False,
                    tenant=None, readiness=verify_database, audit_check=verify_audit, audit_service=None,
                    embedding_dimension=None, ws03_real_01=False):
    if ws03_real_01:
        provider, model, operations = WS03_PROVIDER, WS03_CHAT_MODEL, OPERATIONS
        embedding_dimension = WS03_EMBEDDING_DIMENSION
        if settings.llm_base_url.rstrip("/") != WS03_BASE_URL:
            raise ProbeError("WS03_ENDPOINT_MISMATCH")
    if not provider or not model or not operations or any(op not in OPERATIONS for op in operations):
        raise ProbeError("EXPLICIT_TARGET_REQUIRED")
    if len(operations) > 3 or len(set(operations)) != len(operations):
        raise ProbeError("CALL_LIMIT_EXCEEDED")
    if embedding_dimension is not None and (type(embedding_dimension) is not int or embedding_dimension < 1):
        raise ProbeError("EMBEDDING_DIMENSION_INVALID")
    settings = settings.model_copy(update={"llm_max_retries": 0, "llm_timeout_seconds": 30})
    router = build_default_provider_router(settings)
    targets = {}
    for operation in operations:
        operation_model = WS03_EMBEDDING_MODEL if ws03_real_01 and operation == "embedding" else model
        target, adapter = (router.resolve(operation, None, None) if ws03_real_01
                           else router.resolve(operation, provider, operation_model))
        if target.provider_instance_id != provider or target.provider_type != "openai_compatible":
            raise ProbeError("PROVIDER_NOT_ALLOWED")
        if ws03_real_01 and target.upstream_model_id != operation_model:
            raise ProbeError("WS03_UPSTREAM_MODEL_MISMATCH")
        if ws03_real_01 and (adapter.base_url != WS03_BASE_URL or adapter.api_key != settings.llm_api_key):
            raise ProbeError("WS03_ADAPTER_MISMATCH")
        if adapter.max_retries != 0 or adapter.timeout_seconds != 30:
            raise ProbeError("PROVIDER_LIMITS_INVALID")
        if operation == "embedding":
            original = adapter._request_with_retry

            async def checked_embedding(*, method, url, json_body):
                if ws03_real_01 and url.endswith("/embeddings"):
                    json_body = {**json_body, "dimensions": embedding_dimension}
                result = await original(method=method, url=url, json_body=json_body)
                if not url.endswith("/embeddings"):
                    return result
                data = result.json().get("data")
                if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
                    raise ProbeError("EMBEDDING_INVALID")
                item = data[0]
                vector = item.get("embedding")
                if (type(item.get("index")) is not int or item["index"] != 0 or
                        not isinstance(vector, list) or not vector or
                        (embedding_dimension is not None and len(vector) != embedding_dimension) or
                        any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)):
                    raise ProbeError("EMBEDDING_INVALID")
                return result

            adapter._request_with_retry = checked_embedding
        targets[operation] = target
    if not live:
        result = {"mode": "DRY_RUN", "calls": 0, "operations": list(operations), "cost": "UNKNOWN"}
        if ws03_real_01:
            result.update(provider=provider, base_url=WS03_BASE_URL, embedding_dimension=embedding_dimension,
                          models={op: target.upstream_model_id for op, target in targets.items()})
        return result
    if not authorized:
        raise ProbeError("LIVE_AUTHORIZATION_REQUIRED")
    if tenant is None:
        raise ProbeError("TENANT_REQUIRED")
    if ws03_real_01 and not settings.llm_api_key.strip():
        raise ProbeError("LLM_API_KEY_REQUIRED")
    await asyncio.wait_for(readiness(tenant), timeout=10)
    from app.llm.gateway import ModelGateway

    if audit_service is None:
        from app.services.model_call_log_service import ModelCallLogService
        audit_service = ModelCallLogService()
    audit = ObservedAudit(audit_service)
    gateway = ModelGateway(router, audit)
    results = []
    for operation in operations:
        request_id = "ws03-probe-" + uuid4().hex
        common = dict(tenant_id=tenant, provider=provider, model=targets[operation].internal_model_id,
                      request_id=request_id)
        stream_chunks = 0
        try:
            if operation == "embedding":
                response = await gateway.embeddings(EmbeddingRequest(**common, texts=["synthetic probe"]))
                if len(response.embeddings) != 1 or not response.embeddings[0] or not all(
                    math.isfinite(value) for value in response.embeddings[0]
                ) or (ws03_real_01 and len(response.embeddings[0]) != embedding_dimension):
                    raise ProbeError("EMBEDDING_INVALID")
                usage = response.usage.model_dump()
            else:
                request = ChatRequest(**common, messages=[LLMMessage(role="user", content="synthetic probe")],
                                      max_tokens=128)
                if operation == "chat":
                    response = await gateway.chat(request)
                    usage = response.usage.model_dump()
                else:
                    request._probe_stream_usage = True
                    async for chunk in gateway.stream_chat(request):
                        if chunk:
                            stream_chunks += 1
                    usage = None
            try:
                persisted = None
                if not audit.failed and request_id in audit.success:
                    persisted = await asyncio.wait_for(
                        audit_check(request_id, tenant, targets[operation], operation), timeout=10,
                    )
            except Exception:
                persisted = None
            if operation == "stream_chat" and isinstance(persisted, dict):
                usage = audit.success.get(request_id) if ws03_real_01 else persisted
            present = persisted is not None and persisted is not False
            status = "SUCCESS"
            if not present:
                status = "AUDIT_FAILED"
            elif ws03_real_01 and operation == "chat" and not response.content.strip():
                status = "EMPTY_CHAT"
            elif operation == "stream_chat" and not stream_chunks:
                status = "EMPTY_STREAM"
            elif ws03_real_01 and (usage != persisted or usage != audit.success[request_id]):
                status = "AUDIT_USAGE_MISMATCH"
            elif ws03_real_01 and not (
                    isinstance(usage, dict) and type(usage.get("total_tokens")) is int and usage["total_tokens"] > 0
                    and all(value is None or (type(value) is int and value >= 0) for value in usage.values())):
                status = "PROVIDER_USAGE_INVALID"
            results.append(dict(operation=operation, request_id=request_id, provider=provider,
                                model=targets[operation].upstream_model_id,
                                status=status,
                                **({"chat_nonempty": bool(response.content.strip())}
                                   if ws03_real_01 and operation == "chat" else {}),
                                **({"returned_dimension": len(response.embeddings[0])}
                                   if operation == "embedding" else {}),
                                **({"stream_nonempty_chunks": stream_chunks} if operation == "stream_chat" else {}),
                                usage_source="PROVIDER_REPORTED" if usage and any(v is not None for v in usage.values())
                                else "UNKNOWN", usage=usage, cost="UNKNOWN"))
            if not present or (ws03_real_01 and status != "SUCCESS"):
                break
        except Exception as exc:
            evidence = {}
            if ws03_real_01:
                evidence["model"] = targets[operation].upstream_model_id
                evidence["failure_audit_verified"] = False
                try:
                    row = await asyncio.wait_for(audit_check(
                        request_id, tenant, targets[operation], operation, expected_status="failed",
                    ), timeout=10)
                    evidence["failure_audit_verified"] = isinstance(row, dict)
                except Exception:
                    pass  # Preserve the original sanitized failure even if the audit DB is unavailable.
            code = getattr(exc, "code", None)
            allowed = {"MODEL_PROVIDER_HTTP_ERROR", "MODEL_PROVIDER_TIMEOUT", "MODEL_PROVIDER_NETWORK_ERROR",
                       "MODEL_CALL_FAILED", "MODEL_EMBEDDING_CALL_FAILED", "MODEL_PROVIDER_STREAM_INCOMPLETE"}
            results.append(dict(operation=operation, request_id=request_id, provider=provider,
                                status="FAILED", error=code if code in allowed else "PROBE_FAILED",
                                usage_source="UNKNOWN", usage=None, cost="UNKNOWN", **evidence))
            break
    return {"mode": "LIVE", "calls": len(results), "results": results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ws03-real-01", action="store_true", help="Use the fixed WS03-REAL-01 call plan")
    parser.add_argument("--provider")
    parser.add_argument("--model")
    parser.add_argument("--operation", action="append", choices=OPERATIONS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--runtime-check", action="store_true",
                      help="Check the WS03 process settings and routes without database or provider calls")
    mode.add_argument("--case-readiness", action="store_true",
                      help="Check WS03 Case authentication and the audit transaction without provider calls")
    parser.add_argument("--authorize-live", action="store_true")
    parser.add_argument("--tenant-id")
    parser.add_argument("--embedding-dimension", type=int)
    args = parser.parse_args()
    if args.runtime_check and not args.ws03_real_01:
        parser.error("--runtime-check requires --ws03-real-01")
    if args.ws03_real_01 and any(value is not None for value in (
            args.provider, args.model, args.operation, args.embedding_dimension)):
        parser.error("--ws03-real-01 fixes the provider, models, operations and embedding dimension")
    if not args.ws03_real_01 and not (args.provider and args.model and args.operation):
        parser.error("--provider, --model and --operation are required")
    if args.case_readiness and not (args.ws03_real_01 and args.tenant_id):
        parser.error("--case-readiness requires --ws03-real-01 and --tenant-id")
    logging.disable(logging.CRITICAL)
    try:
        if args.live and not args.authorize_live:
            raise ProbeError("LIVE_AUTHORIZATION_REQUIRED")
        if args.ws03_real_01 and (args.live or args.case_readiness) and not os.environ.get(
                "WS03_PROBE_ACCESS_TOKEN", "").strip():
            raise ProbeError("AUTHENTICATION_REQUIRED")
        settings = load_probe_settings(ws03_live=args.ws03_real_01 and (args.live or args.runtime_check))
        if args.runtime_check and not settings.llm_api_key.strip():
            raise ProbeError("LLM_API_KEY_REQUIRED")
        tenant = UUID(args.tenant_id) if args.tenant_id else None
        if args.case_readiness:
            asyncio.run(asyncio.wait_for(verify_database(tenant), timeout=10))
            print(json.dumps({"mode": "CASE_READINESS", "calls": 0, "status": "SUCCESS"}))
            return 0
        result = asyncio.run(run_probe(settings, args.provider, args.model, args.operation,
                                       live=args.live, authorized=args.authorize_live, tenant=tenant,
                                       embedding_dimension=args.embedding_dimension, ws03_real_01=args.ws03_real_01))
        if args.runtime_check:
            result.update(mode="RUNTIME_CHECK", api_key="PRESENT", adapter_match=True,
                          key_source="LLM_API_KEY" if "LLM_API_KEY" in os.environ else "DASHSCOPE_API_KEY",
                          retries=0, timeout_seconds=30)
        print(json.dumps(result))
        if args.runtime_check:
            return 0
        return 0 if result["mode"] == "DRY_RUN" or all(r["status"] == "SUCCESS" for r in result["results"]) else 1
    except ProbeError as exc:
        print(json.dumps({"status": "REFUSED_OR_FAILED", "error": str(exc), "cost": "UNKNOWN"}))
        return 1
    except Exception:
        print(json.dumps({"status": "REFUSED_OR_FAILED", "cost": "UNKNOWN"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
