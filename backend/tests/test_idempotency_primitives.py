"""No-database tests for versioned idempotency primitives."""
import pytest

from app.core.idempotency_contract import canonical_bytes, fingerprint, operation_key_hash, verify_fingerprint


def test_stable_framed_keys_and_distinct_operations():
    assert operation_key_hash("same", "ticket.create") == operation_key_hash("same", "ticket.create", "primary")
    assert operation_key_hash("same", "ticket.create") != operation_key_hash("same", "aftersale.create")
    assert operation_key_hash("a", "ticket.create") != operation_key_hash("aa", "ticket.create")


@pytest.mark.parametrize("key,operation,slot", [("", "ticket.create", "primary"), ("a", "unknown", "primary"), ("a", "ticket.create", "other")])
def test_invalid_key_or_action_fails_closed(key, operation, slot):
    with pytest.raises(ValueError):
        operation_key_hash(key, operation, slot)


def test_fingerprint_normalizes_object_order_and_detects_changes():
    keys = {"v1": b"test-only-key"}
    first = {"user_no": "u", "metadata": {"b": 2, "a": 1}}
    second = {"metadata": {"a": 1, "b": 2}, "user_no": "u"}
    assert canonical_bytes("ticket.create", first) == canonical_bytes("ticket.create", second)
    expected = fingerprint("ticket.create", first, key_version="v1", keys=keys)
    assert verify_fingerprint(expected, "ticket.create", second, key_version="v1", keys=keys)
    assert not verify_fingerprint(expected, "ticket.create", {**second, "user_no": "v"}, key_version="v1", keys=keys)


def test_missing_historical_fingerprint_key_fails_closed():
    with pytest.raises(ValueError, match="unavailable"):
        verify_fingerprint("0" * 64, "aftersale.create", {}, key_version="old", keys={"new": b"key"})
