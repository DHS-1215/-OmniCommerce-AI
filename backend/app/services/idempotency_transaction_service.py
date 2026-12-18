"""One-session PostgreSQL idempotency transaction for business operations.

The caller supplies a fresh session and owns its eventual close. This service
owns exactly one transaction; callbacks must not commit, roll back or close it.
"""
from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.exceptions import BaseAppException
from app.core.idempotency_command import AuditContext, DomainCommand
from app.core.idempotency_contract import fingerprint, operation_key_hash, verify_fingerprint
from app.core.resource_authorization import AuthorizationContext, AuthorizationService
from app.models.idempotency import IdempotencyRecord


class IdempotencyError(BaseAppException):
    def __init__(self, code: str, *, status_code: int, commit_status: str):
        super().__init__(code=code, message=code, status_code=status_code,
                         data={"business_commit_status": commit_status})
        self.business_commit_status = commit_status


@dataclass(frozen=True, slots=True)
class IdempotentResult:
    resource: Any
    replayed: bool
    business_commit_status: str = "COMMITTED"


def _mark_preflight_failure(exc: BaseException) -> None:
    # No write was attempted here, but this does not establish the outcome of
    # an earlier request with the same key.
    exc.business_commit_status = "UNKNOWN"
    exc.attempt_commit_status = "NOT_COMMITTED"
    exc.historical_commit_status = "UNKNOWN"
    if isinstance(exc, IdempotencyError):
        exc.data.update(business_commit_status="UNKNOWN", attempt_commit_status="NOT_COMMITTED",
                        historical_commit_status="UNKNOWN")


def _cancelled_context(exc: BaseException) -> asyncio.CancelledError | None:
    seen = set()
    current = exc.__context__
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, asyncio.CancelledError):
            return current
        current = current.__context__
    return None


class IdempotencyTransactionService:
    """A single unique-key claim and business write in the same transaction."""

    async def execute(self, db, *, principal: AuthorizationContext, root_key: str,
                      command: DomainCommand, audit: AuditContext,
                      key_version: str, keys: Mapping[str, bytes],
                      create: Callable[[Any, DomainCommand, AuditContext], Awaitable[Any]],
                      read_authorized: Callable[[Any, str, UUID, AuthorizationContext], Awaitable[Any]],
                      make_snapshot: Callable[[Any], dict[str, Any]],
                      wait_ms: int = 3000) -> IdempotentResult:
        if not AuthorizationService.valid(principal) or principal.role not in {"admin", "operator", "viewer"}:
            error = IdempotencyError("IDEMPOTENCY_PRINCIPAL_INVALID", status_code=401, commit_status="UNKNOWN")
            _mark_preflight_failure(error)
            raise error
        if db.in_transaction():
            error = IdempotencyError("IDEMPOTENCY_TRANSACTION_ALREADY_ACTIVE", status_code=409, commit_status="UNKNOWN")
            _mark_preflight_failure(error)
            raise error
        try:
            if not 1 <= wait_ms <= 30000:
                raise ValueError("Invalid idempotency wait limit")
            command = DomainCommand(command.operation, copy.deepcopy(command.fields))
            digest = operation_key_hash(root_key, command.operation)
            current_fingerprint = fingerprint(command.operation, command.fields, key_version=key_version, keys=keys)
        except Exception as exc:
            _mark_preflight_failure(exc)
            raise
        scope = (IdempotencyRecord.tenant_id == principal.tenant_id,
                 IdempotencyRecord.principal_id == principal.user_id,
                 IdempotencyRecord.operation == command.operation,
                 IdempotencyRecord.key_hash == digest)
        phase = "before_commit"
        claiming = False
        try:
            async with db.begin():
                # Transaction-local setting limits the unique-index wait without
                # changing the engine or a shared connection's persistent state.
                previous_timeout = (await db.execute(text("SELECT current_setting('lock_timeout')"))).scalar_one()
                await db.execute(text("SELECT set_config('lock_timeout', :timeout, true)"), {"timeout": f"{wait_ms}ms"})
                claiming = True
                stmt = (insert(IdempotencyRecord).values(
                    id=uuid4(), tenant_id=principal.tenant_id, principal_id=principal.user_id,
                    operation=command.operation, key_hash=digest,
                    request_fingerprint=current_fingerprint, fingerprint_version=key_version,
                    status="processing").on_conflict_do_nothing(
                    constraint="uq_idempotency_scope").returning(IdempotencyRecord.id))
                claimed_id = (await db.execute(stmt)).scalar_one_or_none()
                claiming = False
                phase = "owned" if claimed_id is not None else "existing_unverified"
                await db.execute(text("SELECT set_config('lock_timeout', :timeout, true)"), {"timeout": previous_timeout})
                if claimed_id is not None:
                    resource = await create(db, command, audit)
                    resource_id = getattr(resource, "id", None)
                    if not isinstance(resource_id, UUID):
                        raise ValueError("Business creation must return a UUID resource id")
                    record = (await db.execute(select(IdempotencyRecord).where(IdempotencyRecord.id == claimed_id))).scalar_one()
                    record.status = "completed"
                    record.resource_type = command.operation.split(".", 1)[0]
                    record.resource_id = resource_id
                    snapshot = make_snapshot(resource)
                    if not isinstance(snapshot, dict):
                        raise ValueError("Business result snapshot must be an object")
                    snapshot = json.loads(json.dumps(snapshot, allow_nan=False))
                    if fingerprint(command.operation, command.fields, key_version=key_version, keys=keys) != current_fingerprint:
                        raise ValueError("Business command changed during execution")
                    record.result_json = snapshot
                    record.completed_at = datetime.now(timezone.utc)
                    await db.flush()
                    replayed = False
                else:
                    record = (await db.execute(select(IdempotencyRecord).where(*scope))).scalar_one_or_none()
                    if record is None or record.status != "completed" or record.resource_id is None or not isinstance(record.result_json, dict):
                        raise IdempotencyError("IDEMPOTENCY_OUTCOME_UNRESOLVED", status_code=503, commit_status="UNKNOWN")
                    if record.resource_type != command.operation.split(".", 1)[0]:
                        raise IdempotencyError("IDEMPOTENCY_OUTCOME_UNRESOLVED", status_code=503, commit_status="UNKNOWN")
                    if not verify_fingerprint(record.request_fingerprint, command.operation, command.fields,
                                              key_version=record.fingerprint_version, keys=keys):
                        raise IdempotencyError("IDEMPOTENCY_KEY_CONFLICT", status_code=409, commit_status="NOT_COMMITTED")
                    phase = "replay_known"
                    current_resource = await read_authorized(db, record.resource_type, record.resource_id, principal)
                    if current_resource is None:
                        raise IdempotencyError("IDEMPOTENCY_RESOURCE_UNAVAILABLE", status_code=404, commit_status="COMMITTED")
                    snapshot = record.result_json
                    replayed = True
                phase = "replay_committing" if replayed else "committing"
            return IdempotentResult(resource=snapshot, replayed=replayed)
        except asyncio.CancelledError as exc:
            exc.business_commit_status = ("COMMITTED" if phase in {"replay_known", "replay_committing"} else
                                          "UNKNOWN" if phase in {"before_commit", "committing", "existing_unverified"} or claiming else "NOT_COMMITTED")
            raise
        except Exception as exc:
            cancelled = _cancelled_context(exc)
            if cancelled is not None:
                cancelled.business_commit_status = ("COMMITTED" if phase in {"replay_known", "replay_committing"} else
                    "UNKNOWN" if phase in {"before_commit", "committing", "existing_unverified"} or claiming else "NOT_COMMITTED")
                raise cancelled from exc
            if isinstance(exc, IdempotencyError):
                raise
            if isinstance(exc, DBAPIError):
                state = getattr(exc.orig, "sqlstate", None)
                if claiming and state == "55P03":
                    raise IdempotencyError("IDEMPOTENCY_IN_PROGRESS", status_code=409, commit_status="UNKNOWN") from exc
                if (phase == "committing" and isinstance(exc, IntegrityError)
                        and exc.__context__ is None and str(state or "").startswith("23")):
                    raise IdempotencyError("IDEMPOTENCY_COMMIT_REJECTED", status_code=409, commit_status="NOT_COMMITTED") from exc
                raise IdempotencyError("IDEMPOTENCY_OUTCOME_UNRESOLVED", status_code=503,
                                       commit_status=("COMMITTED" if phase in {"replay_known", "replay_committing"} else "UNKNOWN")) from exc
            if phase in {"committing", "replay_committing"}:
                raise IdempotencyError("IDEMPOTENCY_OUTCOME_UNRESOLVED", status_code=503,
                                       commit_status="COMMITTED" if phase == "replay_committing" else "UNKNOWN") from exc
            exc.business_commit_status = ("COMMITTED" if phase == "replay_known" else
                                          "UNKNOWN" if phase in {"before_commit", "existing_unverified"} or claiming else "NOT_COMMITTED")
            raise
