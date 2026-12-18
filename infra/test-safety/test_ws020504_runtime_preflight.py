"""No database, network or Docker: verify the runtime launcher fails closed."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
SCRIPT = Path(__file__).with_name("ws020504_runtime_preflight.py")
RUN = "ws01st000000000000000000000000"
CASE = "preflight"


def setup_receipt(tmp_path):
    from app.db.ws01_case import CaseIdentity
    identity = CaseIdentity(RUN, CASE, 16402, 16401)
    paths = ("app/db/session.py", "app/db/ws01_case.py")
    receipt = {"run": RUN, "case": CASE, "state": "READY", "database": identity.database, "runtime": identity.role,
               "owner": "ws01_owner_" + identity.key,
               "receipt": {"case": CASE, "state": "CASE_READY", "database_oid": 16402, "owner_oid": 16400, "runtime_oid": 16401}}
    file = tmp_path / "receipt.json"
    file.write_text(json.dumps(receipt), encoding="utf-8")
    (tmp_path / "digests.json").write_text(json.dumps({p: hashlib.sha256((BACKEND / p).read_bytes()).hexdigest() for p in paths}), encoding="utf-8")
    env = os.environ.copy()
    for name in list(env):
        if name.startswith("WS01_CASE_") or name in {"WS01_TEST_RUN_ID", "DATABASE_URL"}:
            env.pop(name, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(BACKEND), APP_ENV="test",
               JWT_SECRET_KEY="preflight-disposable-key-not-for-authentication",
               WS01_CASE_RUN=RUN, WS01_CASE_ID=CASE, WS01_CASE_DATABASE_OID="16402", WS01_CASE_ROLE_OID="16401")
    return file, receipt, env


def run_preflight(file, env, cwd=BACKEND):
    return subprocess.run([sys.executable, "-B", str(SCRIPT), "--source-root", str(BACKEND),
                           "--receipt", str(file), "--source-digests", str(file.parent / "digests.json")], cwd=cwd, env=env, capture_output=True, text=True, timeout=15)


def test_correct_case_and_mounted_source_pass_without_connecting(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    result = run_preflight(file, env)
    assert result.returncode == 0 and "RUNTIME_PREFLIGHT_VERIFIED" in result.stdout
    info = json.loads(result.stdout)
    assert Path(info["session_file"]) == (BACKEND / "app/db/session.py").resolve()
    assert Path(info["case_file"]) == (BACKEND / "app/db/ws01_case.py").resolve()


def test_wrong_working_directory_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    result = run_preflight(file, env, cwd=tmp_path)
    assert result.returncode != 0 and "WORKING_DIRECTORY_MISMATCH" in result.stderr


def test_old_application_shadowed_on_pythonpath_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    old = tmp_path / "old" / "app"
    old.mkdir(parents=True)
    (old / "__init__.py").write_text("# old image application\n", encoding="utf-8")
    env["PYTHONPATH"] = os.pathsep.join([str(old.parent), str(BACKEND)])
    result = run_preflight(file, env)
    assert result.returncode != 0 and "APP_IMPORT_PATH_MISMATCH" in result.stderr


def test_unbound_engine_and_ordinary_url_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    for name in ("WS01_CASE_RUN", "WS01_CASE_ID", "WS01_CASE_DATABASE_OID", "WS01_CASE_ROLE_OID"):
        env.pop(name)
    result = run_preflight(file, env)
    assert result.returncode != 0 and "CASE_IDENTITY_MISSING" in result.stderr
    env["DATABASE_URL"] = "postgresql+asyncpg://localhost:5432/not_allowed"
    result = run_preflight(file, env)
    assert result.returncode != 0 and "ORDINARY_DATABASE_URL_FORBIDDEN" in result.stderr


def test_invalid_case_identity_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    env["WS01_CASE_ROLE_OID"] = "invalid"
    result = run_preflight(file, env)
    assert result.returncode != 0 and "RUNTIME_PREFLIGHT_REFUSED" in result.stderr


def test_non_test_environment_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    env["APP_ENV"] = "dev"
    result = run_preflight(file, env)
    assert result.returncode != 0 and "TEST_ENVIRONMENT_REQUIRED" in result.stderr


@pytest.mark.parametrize("field,value", [("database_oid", 16403), ("runtime_oid", 16402),
                                         ("database", "different"), ("runtime", "different")])
def test_receipt_identity_mismatch_rejected(tmp_path, field, value):
    file, receipt, env = setup_receipt(tmp_path)
    if field in {"database_oid", "runtime_oid"}:
        receipt["receipt"][field] = value
    else:
        receipt[field] = value
    file.write_text(json.dumps(receipt), encoding="utf-8")
    result = run_preflight(file, env)
    assert result.returncode != 0 and "CASE_RECEIPT_MISMATCH" in result.stderr


def test_source_hash_mismatch_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    hashes = json.loads((tmp_path / "digests.json").read_text(encoding="utf-8"))
    hashes["app/db/session.py"] = "0" * 64
    (tmp_path / "digests.json").write_text(json.dumps(hashes), encoding="utf-8")
    result = run_preflight(file, env)
    assert result.returncode != 0 and "SOURCE_HASH_MISMATCH" in result.stderr


def test_cleaned_case_record_rejected(tmp_path):
    file, receipt, env = setup_receipt(tmp_path)
    receipt["state"] = "CLEANED"
    file.write_text(json.dumps(receipt), encoding="utf-8")
    result = run_preflight(file, env)
    assert result.returncode != 0 and "CASE_RECORD_NOT_READY" in result.stderr


def test_owner_record_mismatch_rejected(tmp_path):
    file, receipt, env = setup_receipt(tmp_path)
    receipt["owner"] = "unrelated_owner"
    file.write_text(json.dumps(receipt), encoding="utf-8")
    result = run_preflight(file, env)
    assert result.returncode != 0 and "CASE_OWNER_MISMATCH" in result.stderr


def test_captured_connection_target_mismatch_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    code = '''import json,sys,importlib.util
spec=importlib.util.spec_from_file_location("preflight",sys.argv[1]); p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
import app.db.session as session
import app.db.ws01_case as case
async def bad_target(identity):
 try: await case.asyncpg.connect(host="localhost",port=5432,database=identity.database,user=identity.role)
 except Exception: raise case.CaseConnectionError("REFUSED")
session.connect_case=case.connect_case=bad_target
try: p.check_engine(__import__("pathlib").Path(sys.argv[2]),json.load(open(sys.argv[3])))
except p.PreflightError as error: print(str(error)); sys.exit(1)
sys.exit(0)
'''
    result = subprocess.run([sys.executable, "-B", "-c", code, str(SCRIPT), str(BACKEND), str(file)],
                            cwd=BACKEND, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and "CASE_CONNECTION_TARGET_MISMATCH" in result.stdout


def test_engine_creator_without_case_factory_rejected(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    code = '''import json,sys,importlib.util
spec=importlib.util.spec_from_file_location("preflight",sys.argv[1]); p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
import app.db.session as session
session.engine.sync_engine.pool._creator=lambda: None
try: p.check_engine(__import__("pathlib").Path(sys.argv[2]),json.load(open(sys.argv[3])))
except p.PreflightError as error: print(str(error)); sys.exit(1)
sys.exit(0)
'''
    result = subprocess.run([sys.executable, "-B", "-c", code, str(SCRIPT), str(BACKEND), str(file)],
                            cwd=BACKEND, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and "CASE_CREATOR_MISMATCH" in result.stdout


@pytest.mark.parametrize('mutation,expected', [
    ('session.audit_engine=session.engine', 'CASE_POOLS_NOT_ISOLATED'),
    ("session.AuditSessionLocal.configure(bind=session.engine)", 'FACTORY_BINDING_MISMATCH'),
    ('session.audit_engine.sync_engine.pool._creator=lambda: None', 'CASE_CREATOR_MISMATCH'),
    ("session.audit_engine.sync_engine.url=session.audit_engine.sync_engine.url.set(host='localhost')", 'ORDINARY_DATABASE_ENGINE_FORBIDDEN'),
    ('del session.audit_engine', 'AUDIT_ENGINE_MISSING'),
])
def test_audit_engine_faults_refused_before_connect(tmp_path, mutation, expected):
    file, _, env = setup_receipt(tmp_path)
    code = '''import json,sys,importlib.util
spec=importlib.util.spec_from_file_location("preflight",sys.argv[1]);p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
import app.db.session as session
import app.db.ws01_case as case
async def forbidden(**kwargs): raise AssertionError("network attempted")
case.asyncpg.connect=forbidden
exec(sys.argv[4])
try: p.check_engine(__import__("pathlib").Path(sys.argv[2]),json.load(open(sys.argv[3])))
except (p.PreflightError,AttributeError) as error: print(str(error) if isinstance(error,p.PreflightError) else "AUDIT_ENGINE_MISSING");sys.exit(1)
sys.exit(0)
'''
    result = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT), str(BACKEND), str(file), mutation],
                            cwd=BACKEND, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and expected in result.stdout, result.stderr
    assert 'network attempted' not in result.stderr


def test_second_creator_target_mismatch_rejected_without_network(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    code = '''import json,sys,importlib.util
spec=importlib.util.spec_from_file_location("preflight",sys.argv[1]);p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
import app.db.session as session
import app.db.ws01_case as case
n=0
async def bad_second(identity):
 global n
 n+=1
 try: await case.asyncpg.connect(host="postgres",port=5432,database=identity.database,user=identity.role if n==1 else "ws01_owner_"+identity.key)
 except Exception: raise case.CaseConnectionError("REFUSED")
session.connect_case=case.connect_case=bad_second
try: p.check_engine(__import__("pathlib").Path(sys.argv[2]),json.load(open(sys.argv[3])))
except p.PreflightError as error: print(str(error));sys.exit(1)
sys.exit(0)
'''
    result = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT), str(BACKEND), str(file)],
                            cwd=BACKEND, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and 'CASE_CONNECTION_TARGET_MISMATCH' in result.stdout


def test_failed_preflight_never_runs_target_program(tmp_path):
    file, _, env = setup_receipt(tmp_path)
    marker = tmp_path / "program-ran"
    target = tmp_path / "program.py"
    target.write_text("from pathlib import Path\nPath(%r).write_text('ran')\n" % str(marker), encoding="utf-8")
    command = [sys.executable, "-B", str(SCRIPT), "--source-root", str(BACKEND),
               "--receipt", str(file), "--source-digests", str(file.parent / "digests.json"), "--program", str(target)]
    denied = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15)
    assert denied.returncode != 0 and not marker.exists()
    accepted = subprocess.run(command, cwd=BACKEND, env=env, capture_output=True, text=True, timeout=15)
    assert accepted.returncode == 0 and marker.read_text(encoding="utf-8") == "ran"


def test_python_c_prefers_working_directory_over_pythonpath(tmp_path):
    image_root, mounted_root = tmp_path / "image", tmp_path / "mounted"
    for root in (image_root, mounted_root):
        (root / "app").mkdir(parents=True)
        (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(mounted_root)
    result = subprocess.run([sys.executable, "-B", "-c", "import app; print(app.__file__)"],
                            cwd=image_root, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0
    assert Path(result.stdout.strip()).resolve() == (image_root / "app" / "__init__.py").resolve()


def test_runtime_command_pins_workdir_sources_and_case_identity(tmp_path):
    import importlib.util
    file, _, _ = setup_receipt(tmp_path)
    credential = tmp_path / "password"
    credential.write_text("test-only", encoding="utf-8")
    target = tmp_path / "program.py"
    target.write_text("pass\n", encoding="utf-8")
    launch = Path(__file__).with_name("ws020504_runtime_launch.py")
    spec = importlib.util.spec_from_file_location("runtime_launch", launch)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    args = module.build_runtime_args(run=RUN, case=CASE, network_id="a" * 64, image_id="sha256:" + "b" * 64,
                                     backend_root=BACKEND, case_record=file, source_digests=tmp_path / "digests.json",
                                     credential=credential, program=target)
    assert args[args.index("--workdir") + 1] == "/opt/case"
    assert args[args.index("--entrypoint") + 1] == "python"
    assert all(x.endswith(",readonly") for x in args if x.startswith("type=bind,"))
    assert "/opt/ws02/preflight.py" in args and "/opt/ws02/program.py" in args
    assert not any("DATABASE_URL" in x or "test-only" in x for x in args)
    assert "WS01_CASE_DATABASE_OID=16402" in args and "WS01_CASE_ROLE_OID=16401" in args


def test_runtime_command_rejects_case_record_for_other_run(tmp_path):
    import importlib.util
    file, receipt, _ = setup_receipt(tmp_path)
    receipt["run"] = "ws01st" + "f" * 24
    file.write_text(json.dumps(receipt), encoding="utf-8")
    credential, target = tmp_path / "password", tmp_path / "program.py"
    credential.write_text("test-only", encoding="utf-8")
    target.write_text("pass\n", encoding="utf-8")
    spec = importlib.util.spec_from_file_location("runtime_launch", Path(__file__).with_name("ws020504_runtime_launch.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(ValueError, match="CASE_RECORD_MISMATCH"):
        module.build_runtime_args(run=RUN, case=CASE, network_id="a" * 64, image_id="sha256:" + "b" * 64,
                                  backend_root=BACKEND, case_record=file, source_digests=tmp_path / "digests.json",
                                  credential=credential, program=target)
