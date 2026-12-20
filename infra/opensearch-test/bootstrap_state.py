"""Fail-closed state primitives; not an initialization controller.

No network or Docker access. Not wired to bootstrap.sh. Callers must obtain
authenticated evidence independently; untrusted caller booleans are not an
attestation. Windows LOCALAPPDATA state persistence is available for future
integration, subject to access-control and crash-recovery verification.
"""
import contextlib
import json
import os
from pathlib import Path
import re
import tempfile

STATES = frozenset({"NEW", "INITIALIZING", "INITIALIZED", "FAILED_UNKNOWN"})
INDEX_STATES = frozenset({"ABSENT", "PRESENT", "UNKNOWN"})
TARGET_FIELDS = frozenset({"docker_context", "container_id", "image_id", "volume_name", "volume_created_at"})
HEALTH_FIELDS = frozenset({"tcp", "tls_ca", "hostname", "health_identity", "security_plugin", "cluster_health"})
EXPECTED_VOLUME = "omni-commerce-ai-test_test_opensearch_data"


class Refused(ValueError):
    pass


def validate_target(target):
    if not isinstance(target, dict) or set(target) != TARGET_FIELDS:
        raise Refused("TARGET_FIELDS_INVALID")
    if target["volume_name"] != EXPECTED_VOLUME:
        raise Refused("VOLUME_INVALID")
    checks = {
        "docker_context": r"[a-zA-Z0-9_.-]{1,128}",
        "container_id": r"[0-9a-f]{64}",
        "image_id": r"sha256:[0-9a-f]{64}",
        "volume_created_at": r"[0-9TZ:+.\-]{10,64}",
    }
    if any(not isinstance(target[k], str) or re.fullmatch(pattern, target[k]) is None for k, pattern in checks.items()):
        raise Refused("TARGET_ID_INVALID")


def validate_state(state):
    if not isinstance(state, dict) or set(state) != {"status", "target", "config_sha256"}:
        raise Refused("STATE_FORMAT_INVALID")
    if state["status"] not in STATES:
        raise Refused("STATE_INVALID")
    validate_target(state["target"])
    if not isinstance(state["config_sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", state["config_sha256"]) is None:
        raise Refused("CONFIG_HASH_INVALID")


def transition(state, event, target, config_sha256, *, index="UNKNOWN", new_volume_attested=False,
               admin_succeeded=False, health=None):
    """Pure transition logic. Evidence is a placeholder, not trusted proof."""
    validate_state(state)
    validate_target(target)
    if state["target"] != target or state["config_sha256"] != config_sha256:
        raise Refused("TARGET_OR_CONFIG_CHANGED")
    if index not in INDEX_STATES:
        raise Refused("INDEX_STATE_INVALID")
    status = state["status"]
    if event == "begin":
        if status != "NEW" or index != "ABSENT" or new_volume_attested is not True:
            raise Refused("FIRST_INIT_PREREQUISITES_NOT_PROVEN")
        result = "INITIALIZING"
    elif event == "complete":
        if status != "INITIALIZING" or index != "PRESENT" or admin_succeeded is not True:
            raise Refused("INITIALIZATION_NOT_PROVEN")
        if not isinstance(health, dict) or set(health) != HEALTH_FIELDS or any(health[k] is not True for k in HEALTH_FIELDS):
            raise Refused("HEALTH_NOT_PROVEN")
        result = "INITIALIZED"
    elif event == "interrupted":
        if status != "INITIALIZING":
            raise Refused("NOT_INITIALIZING")
        result = "FAILED_UNKNOWN"
    elif event == "verify":
        if status != "INITIALIZED" or index != "PRESENT":
            raise Refused("STATE_OR_INDEX_UNKNOWN")
        if not isinstance(health, dict) or set(health) != HEALTH_FIELDS or any(health[k] is not True for k in HEALTH_FIELDS):
            raise Refused("HEALTH_NOT_PROVEN")
        result = "INITIALIZED"
    else:
        raise Refused("EVENT_INVALID")
    return {"status": result, "target": dict(target), "config_sha256": config_sha256}


def _reject_reparse(path):
    if path.exists() and (path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400):
        raise Refused("REPARSE_POINT_REJECTED")


@contextlib.contextmanager
def locked_state_store():
    """Exclusive cooperative Windows lock at the specified LOCALAPPDATA path.

    The lock protects cooperating controllers only. ACLs, hostile same-user
    modification, Windows crash semantics and target identity remain unproven.
    """
    if os.name != "nt" or not os.environ.get("LOCALAPPDATA"):
        raise Refused("WINDOWS_LOCALAPPDATA_REQUIRED")
    import msvcrt
    base = Path(os.environ["LOCALAPPDATA"])
    if not base.is_absolute() or not base.is_dir():
        raise Refused("LOCALAPPDATA_INVALID")
    _reject_reparse(base)
    folder = base / "OmniCommerceAI"
    for part in (folder, folder / "WS01"):
        _reject_reparse(part)
        part.mkdir(exist_ok=True)
        _reject_reparse(part)
    directory = folder / "WS01"
    lock_path = directory / "opensearch-bootstrap.lock"
    state_path = directory / "opensearch-bootstrap.json"
    _reject_reparse(lock_path)
    _reject_reparse(state_path)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
    fd = os.open(lock_path, flags, 0o600)
    locked = False
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            locked = True
        except OSError as exc:
            raise Refused("STATE_LOCK_HELD") from exc
        yield state_path
    finally:
        if locked:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)


def read_state(path):
    _reject_reparse(path)
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused("STATE_UNREADABLE") from exc
    validate_state(state)
    return state


def write_state_atomic(path, state):
    """Call only while holding locked_state_store(); state contains no secrets."""
    validate_state(state)
    _reject_reparse(path)
    fd, tmp = tempfile.mkstemp(prefix=".opensearch-bootstrap-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(state, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
