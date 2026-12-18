"""Build (never execute) the isolated WS02-05-04 runtime command.

The caller must first attest the WS-01 Run, Docker Engine, network, Case
record and credential using the formal lifecycle. Paths supplied here must
remain pinned and read-only until the helper exits.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


def _source(value, *, directory=False):
    path = Path(value).resolve(strict=True)
    if not (path.is_dir() if directory else path.is_file()) or "," in str(path):
        raise ValueError("INVALID_MOUNT_SOURCE")
    return path


def build_runtime_args(*, run, case, network_id, image_id, backend_root,
                       case_record, source_digests, credential, program):
    if not re.fullmatch(r"ws01st[0-9a-f]{24}", run) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", case):
        raise ValueError("CASE_ID_INVALID")
    if not re.fullmatch(r"[0-9a-f]{64}", network_id) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise ValueError("RESOURCE_ID_INVALID")
    backend = _source(backend_root, directory=True)
    app = _source(backend / "app", directory=True)
    receipt, digests, password, target = (_source(p) for p in (case_record, source_digests, credential, program))
    preflight = _source(Path(__file__).with_name("ws020504_runtime_preflight.py"))
    row = json.loads(receipt.read_text(encoding="utf-8"))
    nested = row.get("receipt") or {}
    key = hashlib.sha256(f"{run}:{case}".encode("ascii")).hexdigest()[:40]
    if (row.get("run"), row.get("case"), row.get("state"), row.get("database"), row.get("owner"), row.get("runtime")) != (
            run, case, "READY", "ws01_db_" + key, "ws01_owner_" + key, "ws01_rt_" + key):
        raise ValueError("CASE_RECORD_MISMATCH")
    if nested.get("state") != "CASE_READY" or nested.get("case") != case or not all(
            type(nested.get(k)) is int and 0 < nested[k] <= 4294967295
            for k in ("database_oid", "owner_oid", "runtime_oid")):
        raise ValueError("CASE_OIDS_INVALID")
    hashes = json.loads(digests.read_text(encoding="utf-8"))
    for name in ("app/db/session.py", "app/db/ws01_case.py"):
        if hashlib.sha256((backend / name).read_bytes()).hexdigest() != hashes.get(name):
            raise ValueError("SOURCE_HASH_MISMATCH")
    args = ["run", "--rm", "--network", network_id, "--read-only", "--user", "65532:65532",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--workdir", "/opt/case",
            "--entrypoint", "python",
            "--label", "ws01.run=" + run, "--label", "ws01.case=" + case, "--label", "ws01.role=local-runtime"]
    for src, dst in ((app, "/opt/case/app"), (receipt, "/opt/ws02/case-record.json"),
                     (digests, "/opt/ws02/source-digests.json"), (password, "/run/ws01/case/password"),
                     (preflight, "/opt/ws02/preflight.py"), (target, "/opt/ws02/program.py")):
        args += ["--mount", f"type=bind,src={src},dst={dst},readonly"]
    for value in ("PYTHONPATH=/opt/case", "PYTHONDONTWRITEBYTECODE=1", "APP_ENV=test",
                  "WS01_CASE_RUN=" + run, "WS01_CASE_ID=" + case,
                  "WS01_CASE_DATABASE_OID=" + str(nested["database_oid"]),
                  "WS01_CASE_ROLE_OID=" + str(nested["runtime_oid"]), "JWT_SECRET_KEY",
                  "IDEMPOTENCY_KEY_VERSION", "IDEMPOTENCY_FINGERPRINT_KEYS"):
        args += ["--env", value]
    return [*args, image_id, "-B", "/opt/ws02/preflight.py", "--source-root", "/opt/case",
            "--receipt", "/opt/ws02/case-record.json", "--source-digests", "/opt/ws02/source-digests.json",
            "--program", "/opt/ws02/program.py"]
