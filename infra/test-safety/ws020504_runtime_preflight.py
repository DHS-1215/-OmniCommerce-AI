"""Fail-closed entrypoint for a mounted WS-01 application runtime.

The host must mount an independently attested Case receipt and a read-only
source snapshot.  No connection is made by this preflight.  Run the desired
test script through --program only after the checks succeed.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import runpy
import sys


class PreflightError(RuntimeError):
    pass


def require(condition: bool, code: str) -> None:
    if not condition:
        raise PreflightError(code)


def check_source(root: Path, hashes: dict) -> None:
    root = root.resolve(strict=True)
    require(Path.cwd().resolve(strict=True) == root, "WORKING_DIRECTORY_MISMATCH")
    spec = importlib.util.find_spec("app")
    require(spec is not None and spec.origin is not None and
            Path(spec.origin).resolve(strict=True) == root / "app" / "__init__.py",
            "APP_IMPORT_PATH_MISMATCH")
    for name in ("app/db/session.py", "app/db/ws01_case.py"):
        expected = hashes.get(name)
        require(isinstance(expected, str) and len(expected) == 64, "SOURCE_HASH_MISSING")
        path = (root / name).resolve(strict=True)
        require(path == root / name and hashlib.sha256(path.read_bytes()).hexdigest() == expected.lower(),
                "SOURCE_HASH_MISMATCH")


def check_engine(root: Path, receipt: dict) -> None:
    require(not os.environ.get("DATABASE_URL"), "ORDINARY_DATABASE_URL_FORBIDDEN")
    case_module = importlib.import_module("app.db.ws01_case")
    session = importlib.import_module("app.db.session")
    require(Path(case_module.__file__).resolve(strict=True) == root / "app/db/ws01_case.py" and
            Path(session.__file__).resolve(strict=True) == root / "app/db/session.py",
            "MODULE_ORIGIN_MISMATCH")
    require(session.settings.app_env == "test", "TEST_ENVIRONMENT_REQUIRED")
    identity = case_module.CaseIdentity.from_environment(os.environ)
    require(identity is not None and session.case_identity == identity, "CASE_IDENTITY_MISSING")
    require(receipt.get("state") == "READY" and isinstance(receipt.get("receipt"), dict), "CASE_RECORD_NOT_READY")
    recorded = receipt["receipt"]
    require(recorded.get("case") == receipt.get("case") and recorded.get("state") == "CASE_READY", "CASE_RECORD_INVALID")
    require(receipt.get("owner") == "ws01_owner_" + identity.key and
            type(recorded.get("owner_oid")) is int and 0 < recorded["owner_oid"] <= 4294967295,
            "CASE_OWNER_MISMATCH")
    require((identity.run, identity.case, identity.database_oid, identity.role_oid,
             identity.database, identity.role) ==
            (receipt.get("run"), receipt.get("case"), recorded.get("database_oid"),
             recorded.get("runtime_oid"), receipt.get("database"), receipt.get("runtime")),
            "CASE_RECEIPT_MISMATCH")
    engine, audit_engine = session.engine, session.audit_engine
    require(engine is not audit_engine and engine.sync_engine.pool is not audit_engine.sync_engine.pool,
            "CASE_POOLS_NOT_ISOLATED")
    creators = []
    for candidate, factory in ((engine, session.AsyncSessionLocal), (audit_engine, session.AuditSessionLocal)):
        url = candidate.url
        require(url.drivername == "postgresql+asyncpg" and url.host is None and url.port is None and
                url.database is None and url.username is None and url.password is None and not url.query,
                "ORDINARY_DATABASE_ENGINE_FORBIDDEN")
        require(factory.kw.get("bind") is candidate, "FACTORY_BINDING_MISMATCH")
        try:
            actual = inspect.getclosurevars(candidate.sync_engine.pool._creator).nonlocals.get("async_creator")
        except (TypeError, AttributeError):
            actual = None
        require(actual is getattr(session, "_case_connection", None) and actual is not None and
                session.connect_case is case_module.connect_case, "CASE_CREATOR_MISMATCH")
        creators.append(actual)

    # Exercise only the connection factory with a stub; neither credentials nor
    # network are accessed. The target is compared with the attested receipt.
    captured = []
    class Captured(Exception):
        pass
    async def fake_connect(**kwargs):
        captured.append(kwargs)
        raise Captured()
    original_connect = case_module.asyncpg.connect
    original_password = case_module.read_case_password
    try:
        case_module.asyncpg.connect = fake_connect
        case_module.read_case_password = lambda *args, **kwargs: "preflight-only"
        for actual in creators:
            try:
                asyncio.run(actual())
            except case_module.CaseConnectionError:
                pass
    finally:
        case_module.asyncpg.connect = original_connect
        case_module.read_case_password = original_password
    require(len(captured) == 2 and all(item.get("host") == "postgres" and
            item.get("port") == 5432 and item.get("database") == receipt.get("database") and
            item.get("user") == receipt.get("runtime") for item in captured), "CASE_CONNECTION_TARGET_MISMATCH")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", required=True)
    parser.add_argument("--receipt", required=True)
    parser.add_argument("--source-digests", required=True)
    parser.add_argument("--program")
    args, program_args = parser.parse_known_args()
    try:
        root = Path(args.source_root).resolve(strict=True)
        receipt = json.loads(Path(args.receipt).read_text(encoding="utf-8"))
        digests = json.loads(Path(args.source_digests).read_text(encoding="utf-8"))
        require(isinstance(receipt, dict) and isinstance(digests, dict), "RECEIPT_INVALID")
        check_source(root, digests)
        check_engine(root, receipt)
    except (PreflightError, OSError, ValueError, RuntimeError, ImportError, AttributeError) as exc:
        print("RUNTIME_PREFLIGHT_REFUSED: " + (str(exc) if isinstance(exc, PreflightError) else type(exc).__name__), file=sys.stderr)
        return 1
    print(json.dumps({"state": "RUNTIME_PREFLIGHT_VERIFIED",
                      "session_file": str(Path(sys.modules["app.db.session"].__file__).resolve()),
                      "case_file": str(Path(sys.modules["app.db.ws01_case"].__file__).resolve())}), flush=True)
    if args.program:
        sys.argv = [args.program, *program_args]
        runpy.run_path(args.program, run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
