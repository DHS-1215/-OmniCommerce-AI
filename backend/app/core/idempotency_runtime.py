"""Request-scoped inputs for the customer-service idempotency transaction."""
from __future__ import annotations

from app.core.config import get_settings
from app.core.exceptions import BaseAppException
from app.core.idempotency_contract import operation_key_hash

_ROOT_KEY = object()


def require_idempotency_key(value: str | None) -> str:
    if value is None or not value.strip():
        raise BaseAppException(code="IDEMPOTENCY_KEY_REQUIRED", message="Idempotency-Key required", status_code=400)
    try:
        operation_key_hash(value, "ticket.create")
    except (ValueError, UnicodeError) as exc:
        raise BaseAppException(code="IDEMPOTENCY_KEY_INVALID", message="Invalid Idempotency-Key", status_code=400) from exc
    return value


def fingerprint_keys() -> tuple[str, dict[str, bytes]]:
    settings = get_settings()
    version = settings.idempotency_key_version
    keys = {name: value.encode("utf-8") for name, value in settings.idempotency_fingerprint_keys.items() if value}
    if not version or version not in keys:
        raise BaseAppException(code="IDEMPOTENCY_CONFIGURATION_UNAVAILABLE", message="Idempotency unavailable", status_code=503,
                               data={"business_commit_status": "UNKNOWN"})
    return version, keys
