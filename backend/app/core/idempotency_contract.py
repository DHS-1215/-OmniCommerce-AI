"""Deterministic idempotency primitives; no database or generated secrets."""
from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping


OPERATIONS = frozenset({"ticket.create", "aftersale.create"})
ACTION_SLOT = "primary"


def _frame(parts: tuple[bytes, ...]) -> bytes:
    return b"".join(len(part).to_bytes(4, "big") + part for part in parts)


def operation_key_hash(root_key: str, operation: str, action_slot: str = ACTION_SLOT) -> str:
    if not isinstance(root_key, str) or not root_key or len(root_key.encode("utf-8")) > 256:
        raise ValueError("Invalid idempotency key")
    if operation not in OPERATIONS or action_slot != ACTION_SLOT:
        raise ValueError("Unsupported idempotency operation or action slot")
    raw = _frame((b"ws02-action-v1", root_key.encode("utf-8"),
                  operation.encode("ascii"), action_slot.encode("ascii")))
    return hashlib.sha256(raw).hexdigest()


def canonical_bytes(operation: str, command: Mapping) -> bytes:
    if operation not in OPERATIONS:
        raise ValueError("Unsupported idempotency operation")
    # Command construction must separate business metadata before this point.
    return json.dumps({"version": 1, "operation": operation, "command": command},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def fingerprint(operation: str, command: Mapping, *, key_version: str,
                keys: Mapping[str, bytes]) -> str:
    key = keys.get(key_version)
    if not isinstance(key, bytes) or not key:
        raise ValueError("Idempotency fingerprint key unavailable")
    return hmac.new(key, canonical_bytes(operation, command), hashlib.sha256).hexdigest()


def verify_fingerprint(expected: str, operation: str, command: Mapping, *,
                       key_version: str, keys: Mapping[str, bytes]) -> bool:
    return hmac.compare_digest(expected, fingerprint(operation, command, key_version=key_version, keys=keys))
