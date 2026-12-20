"""Evaluation contracts on an explicitly selected WS-01 PostgreSQL Case."""
import asyncio
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import AsyncSessionLocal, AuditSessionLocal, audit_engine, engine
from app.evaluations.rag_eval import RagEvaluator
from app.llm.gateway import ModelGateway
from app.llm.providers.mock import MockProvider
from app.llm.schemas import ChatRequest, EmbeddingRequest, LLMMessage
from app.models.evaluation import EvaluationCaseExecution, EvaluationResult, EvaluationRun
from app.models.llm import ModelCallLog
from app.repositories.evaluation_repository import EvaluationRepository
from app.services.model_call_log_service import ModelCallLogService
from conftest import model_test_router

pytestmark = pytest.mark.usefixtures("ws02_case")


def test_migration_catalog(case_client, ws02_case):
    async def verify():
        async with AsyncSessionLocal() as session:
            identity = (await session.execute(text("""
                SELECT current_database(), current_user,
                       has_schema_privilege(current_user, 'app', 'CREATE'),
                       (SELECT version_num FROM app.alembic_version)
            """))).one()
            assert tuple(identity) == (ws02_case.database, ws02_case.role,
                                       False, "f16_evaluation_case_execution")
            constraints = set((await session.execute(text("""
                SELECT conname, contype::text FROM pg_constraint
                WHERE connamespace = 'app'::regnamespace AND convalidated
            """))).all())
            assert {
                ("fk_eval_version_dataset", "f"), ("fk_eval_run_version", "f"),
                ("fk_eval_execution_run", "f"), ("fk_eval_result_execution", "f"),
                ("fk_model_log_case_execution", "f"), ("uq_model_log_logical_call", "u"),
                ("uq_eval_result_run_snapshot", "u"), ("uq_eval_run_idempotency", "u"),
                ("uq_idempotency_scope", "u"), ("ck_eval_result_execution_scope", "c"),
                ("ck_eval_execution_status", "c"), ("ck_model_log_execution_call", "c"),
            } <= constraints
    case_client.portal.call(verify)


def create_run(client, tenant, headers):
    base = "/api/v1/evaluations"

    def post(path, payload):
        response = client.post(base + path, json=payload, headers=headers)
        assert response.is_success, response.text
        return response.json()["data"]

    case = post("/cases", {"tenant_id": tenant, "case_no": str(uuid4()), "name": "WS07 synthetic",
                           "case_type": "rag", "input_json": {"question": "Synthetic case"}})
    dataset = post("/datasets", {"tenant_id": tenant, "name": "WS07 synthetic"})
    version = post(f"/datasets/{dataset['id']}/versions", {"tenant_id": tenant, "case_ids": [case["id"]]})
    run = post("/runs", {"tenant_id": tenant, "dataset_version_id": version["id"],
                         "kind": "rag", "idempotency_key": str(uuid4())})
    return tenant, headers, base, case["id"], version["id"], run["id"]


@pytest.fixture
def evaluation_run(case_client):
    return create_run(case_client, case_client.tenant,
                      {"Authorization": "Bearer " + case_client.sign_in("admin")})


def test_database_rejects_invalid_scopes_and_accepts_historical_nulls(case_client, evaluation_run):
    tenant, headers, _, case_id, version_id, run_id = evaluation_run
    peer = create_run(case_client, tenant, headers)

    async def verify():
        async with AsyncSessionLocal() as db, db.begin():
            args = dict(tenant=UUID(tenant), case=UUID(case_id), version=UUID(version_id),
                        run=UUID(run_id), other_run=UUID(peer[-1]), foreign=uuid4(), logical=uuid4(),
                        execution=uuid4(), missing=uuid4())

            async def execute(sql):
                return await db.execute(text(sql), args)

            async def rejects(sql, sqlstate, constraint=None):
                with pytest.raises(IntegrityError) as failure:
                    async with db.begin_nested():
                        await execute(sql)
                assert failure.value.orig.sqlstate == sqlstate
                if constraint:
                    assert failure.value.orig.__cause__.constraint_name == constraint

            for mutation in ("UPDATE evaluation_dataset_version SET number=number+1",
                             "DELETE FROM evaluation_dataset_version"):
                await rejects(mutation + " WHERE id=:version", "23514")
            execution = """INSERT INTO evaluation_case_execution
                (id,tenant_id,run_id,snapshot_case_id,status,started_at)
                VALUES (:execution,:tenant,:run,:case,'RUNNING',now())"""
            await rejects(execution.replace(":case", ":missing"), "23514")
            await rejects(execution.replace(":tenant", ":foreign"), "23514")
            await rejects(execution.replace("'RUNNING'", "'INVALID'"), "23514", "ck_eval_execution_status")
            await execute(execution)
            log = """INSERT INTO model_call_log
                (id,tenant_id,case_execution_id,logical_call_id,provider,model_name,model_type,call_type,status)
                VALUES (gen_random_uuid(),:tenant,:execution,:logical,'mock','mock','llm','chat','success')"""
            await rejects(log.replace(":tenant", ":foreign"), "23503", "fk_model_log_case_execution")
            await rejects(log.replace(":logical", "NULL"), "23514", "ck_model_log_execution_call")
            await execute(log)
            await rejects(log, "23505", "uq_model_log_logical_call")
            result = """INSERT INTO evaluation_result
                (id,tenant_id,case_id,run_id,snapshot_case_id,case_execution_id,target_type,status)
                VALUES (gen_random_uuid(),:tenant,:case,:run,:case,:execution,'rag','success')"""
            await rejects(result.replace(":run", ":other_run"), "23514")
            # Same snapshot in a second run passes the membership trigger but cannot use the first execution.
            await execute("""UPDATE evaluation_run SET dataset_version_id=:version,
                dataset_id=(SELECT dataset_id FROM evaluation_dataset_version WHERE id=:version)
                WHERE id=:other_run""")
            await rejects(result.replace(":run", ":other_run"), "23503", "fk_eval_result_execution")
            await execute(result.replace(":run,:case,:execution", "NULL,NULL,NULL"))
            for _ in range(2):
                await execute(log.replace(":execution,:logical", "NULL,NULL"))

        async with AsyncSessionLocal() as reader:
            historical = await reader.scalar(select(EvaluationResult).where(
                EvaluationResult.case_id == UUID(case_id), EvaluationResult.run_id.is_(None)))
            assert historical.case_execution_id is None and historical.snapshot_case_id is None
            old_logs = (await reader.scalars(select(ModelCallLog).where(
                ModelCallLog.tenant_id == UUID(tenant), ModelCallLog.logical_call_id.is_(None)))).all()
            assert len(old_logs) == 2 and all(log.case_execution_id is None for log in old_logs)

    case_client.portal.call(verify)


@pytest.mark.parametrize("outcome", ["success", "result_failure", "commit_failure", "cancel"])
def test_evaluation_http_audit_and_transactions(case_client, evaluation_run, monkeypatch, outcome):
    from app.main import app

    tenant, headers, base, case_id, version_id, run_id = evaluation_run
    gateway = ModelGateway(model_test_router(MockProvider(), "mock"), ModelCallLogService())
    url = f"{base}/runs/{run_id}"
    readback = {}

    async def run():
        entered = asyncio.Event()
        release = asyncio.Event()
        commit_sqlstates = []

        async def evaluate(self, db, **kwargs):
            async with AuditSessionLocal() as reader:
                execution = await reader.scalar(select(EvaluationCaseExecution).where(
                    EvaluationCaseExecution.run_id == UUID(run_id)))
                assert execution.status == "RUNNING"
                readback["execution"] = execution.id
            await gateway.chat(ChatRequest(
                tenant_id=UUID(tenant), request_id="ws07-shared",
                messages=[LLMMessage(role="user", content="Synthetic chat")]))
            await gateway.embeddings(EmbeddingRequest(
                tenant_id=UUID(tenant), request_id="ws07-shared", texts=["Synthetic embedding"]))
            entered.set()
            await asyncio.wait_for(release.wait(), 10)
            return {"answer": "Synthetic answer"}, {}, 1, None

        monkeypatch.setattr(RagEvaluator, "run_case", evaluate)
        if outcome in {"result_failure", "commit_failure"}:
            original_create = EvaluationRepository.create_result
            original_commit = AsyncSession.commit

            async def fail_result(self, db, **values):
                result = await original_create(self, db, **values)
                if outcome == "result_failure":
                    raise RuntimeError("synthetic failure after Result flush")
                await db.execute(text("""INSERT INTO ws07_commit_probe (run_id) VALUES (:missing_run)"""),
                                 {"missing_run": uuid4()})
                db.info["ws07_deferred_fault"] = True
                return result

            monkeypatch.setattr(EvaluationRepository, "create_result", fail_result)
            if outcome == "commit_failure":
                async def observe_commit(db):
                    try:
                        await original_commit(db)
                    except IntegrityError as exc:
                        if db.info.get("ws07_deferred_fault"):
                            commit_sqlstates.append(exc.orig.sqlstate)
                        raise

                monkeypatch.setattr(AsyncSession, "commit", observe_commit)

        counters = {}
        listeners = []
        for name, pool in (("business", engine.sync_engine.pool), ("audit", audit_engine.sync_engine.pool)):
            counters[name] = {"checkout": 0, "checkin": 0}
            for action in counters[name]:
                def count(*args, name=name, action=action):
                    counters[name][action] += 1
                event.listen(pool, action, count)
                listeners.append((pool, action, count))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                         base_url="http://testserver", headers=headers) as client:
                params = {"tenant_id": tenant}
                task = asyncio.create_task(client.post(url + "/start", params=params))
                try:
                    await asyncio.wait_for(entered.wait(), 10)
                    duplicate = await client.post(url + "/start", params=params)
                    assert duplicate.status_code == 409, duplicate.text
                    if outcome == "cancel":
                        task.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await task
                    else:
                        release.set()
                        response = await task
                        assert response.status_code == (200 if outcome == "success" else 500), response.text
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                stats = await client.get(url, params={**params, "include_statistics": "true"})
                assert stats.status_code == 200, stats.text
                data = stats.json()["data"]["statistics"]
                assert data["recorded_call_count"] == 2
                assert data["trace_status"] == data["cost_status"] == "UNKNOWN"
                assert data["input_tokens"]["known_call_count"] == 2
                assert data["input_tokens"]["status"] == "PARTIAL"
                assert (await client.get(url, params={"tenant_id": str(uuid4())})).status_code == 403

            async with AsyncSessionLocal() as reader:
                execution = await reader.get(EvaluationCaseExecution, readback["execution"])
                record = await reader.get(EvaluationRun, UUID(run_id))
                results = (await reader.scalars(select(EvaluationResult).where(
                    EvaluationResult.run_id == UUID(run_id)))).all()
                logs = (await reader.scalars(select(ModelCallLog).where(
                    ModelCallLog.case_execution_id == execution.id))).all()
                assert {log.call_type for log in logs} == {"chat", "embedding"}
                assert len({log.logical_call_id for log in logs}) == len(logs) == 2
                assert all(log.tenant_id == UUID(tenant) and log.request_id == "ws07-shared" for log in logs)
                if outcome == "success":
                    assert execution.status == "SUCCEEDED"
                    assert record.success_count == len(results) == 1
                    assert results[0].case_execution_id == execution.id
                else:
                    assert record.success_count == 0 and results == []
                    assert execution.status == ("RUNNING" if outcome == "cancel" else "UNKNOWN")
            print("WS07 pool observations", outcome, counters, flush=True)
            if outcome == "commit_failure":
                assert commit_sqlstates == ["23503"]
            assert all(counts["checkout"] == counts["checkin"] > 0 for counts in counters.values())
        finally:
            for pool, action, listener in listeners:
                event.remove(pool, action, listener)

    case_client.portal.call(run)


def test_two_tenants_run_concurrently_with_shared_request_id(case_client, evaluation_run, monkeypatch):
    from app.main import app
    from app.models.user import UserProfile
    from app.services.auth_service import AuthService

    peer = uuid4()
    password = uuid4().hex
    username = f"ws07_{peer.hex}"

    async def seed():
        async with AsyncSessionLocal() as db:
            profile = UserProfile(tenant_id=peer, user_no=username)
            db.add(profile)
            await db.flush()
            await AuthService(db).create_account(tenant_id=peer, user_id=profile.id,
                                                  username=username, password=password, role="admin")

    case_client.portal.call(seed)
    login = case_client.post("/api/v1/auth/login", json={
        "username": username, "password": password, "tenant_id": str(peer)})
    assert login.status_code == 200
    headers = {"Authorization": "Bearer " + login.json()["data"]["access_token"]}
    peer_run = create_run(case_client, str(peer), headers)

    async def verify():
        gateway = ModelGateway(model_test_router(MockProvider(), "mock"), ModelCallLogService())
        both_running = asyncio.Event()
        tenants = set()

        async def evaluate(self, db, *, tenant_id, **kwargs):
            tenants.add(tenant_id)
            if len(tenants) == 2:
                both_running.set()
            await asyncio.wait_for(both_running.wait(), 10)
            await gateway.chat(ChatRequest(
                tenant_id=tenant_id, request_id="ws07-cross-run-shared",
                messages=[LLMMessage(role="user", content="Synthetic concurrent case")]))
            return {"answer": "Synthetic"}, {}, 1, None

        monkeypatch.setattr(RagEvaluator, "run_case", evaluate)

        async def start(seed):
            tenant, auth, base, _, _, run_id = seed
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                response = await client.post(f"{base}/runs/{run_id}/start",
                                             params={"tenant_id": tenant}, headers=auth)
                assert response.status_code == 200, response.text

        await asyncio.gather(start(evaluation_run), start(peer_run))
        async with AsyncSessionLocal() as reader:
            ids = {UUID(evaluation_run[-1]): UUID(evaluation_run[0]), UUID(peer_run[-1]): peer}
            rows = (await reader.execute(select(EvaluationCaseExecution, ModelCallLog).join(
                ModelCallLog, ModelCallLog.case_execution_id == EvaluationCaseExecution.id
            ).where(EvaluationCaseExecution.run_id.in_(ids)))).all()
            assert len(rows) == 2
            assert {execution.run_id for execution, _ in rows} == set(ids)
            assert all(execution.tenant_id == log.tenant_id == ids[execution.run_id]
                       and log.request_id == "ws07-cross-run-shared" for execution, log in rows)

    case_client.portal.call(verify)
