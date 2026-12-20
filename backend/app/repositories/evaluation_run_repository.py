from sqlalchemy import and_, select, update

from app.models.evaluation import EvaluationCaseExecution, EvaluationDataset, EvaluationResult, EvaluationRun
from app.models.llm import ModelCallLog


class EvaluationRunRepository:
    @staticmethod
    async def statistics_rows(db, tenant_id, run_id):
        execution, log = EvaluationCaseExecution, ModelCallLog
        # One read captures executions with and without logs. Each log joins to
        # one execution, independently of how many Results exist.
        statement = (
            select(execution, log.id.label("model_call_log_id"), log.logical_call_id, log.call_type, log.status,
                   log.input_tokens, log.output_tokens, log.total_tokens, log.latency_ms)
            .outerjoin(log, and_(log.tenant_id == execution.tenant_id,
                                 log.case_execution_id == execution.id))
            .where(execution.tenant_id == tenant_id, execution.run_id == run_id)
            .order_by(execution.started_at, execution.id, log.created_at, log.id)
        )
        return (await db.execute(statement)).all()

    @staticmethod
    async def get(db, model, tenant_id, identifier):
        return await db.scalar(select(model).where(model.tenant_id == tenant_id, model.id == identifier))

    @staticmethod
    async def next_version(db, tenant_id, dataset_id):
        return await db.scalar(
            update(EvaluationDataset)
            .where(EvaluationDataset.tenant_id == tenant_id, EvaluationDataset.id == dataset_id)
            .values(latest_version=EvaluationDataset.latest_version + 1)
            .returning(EvaluationDataset.latest_version)
        )

    @staticmethod
    async def by_key(db, tenant_id, user_id, key):
        return await db.scalar(select(EvaluationRun).where(
            EvaluationRun.tenant_id == tenant_id, EvaluationRun.created_by == user_id,
            EvaluationRun.idempotency_key == key,
        ))

    @staticmethod
    async def transition(db, tenant_id, run_id, previous, **values):
        return await db.scalar(update(EvaluationRun).where(
            EvaluationRun.tenant_id == tenant_id, EvaluationRun.id == run_id,
            EvaluationRun.status == previous,
        ).values(**values).returning(EvaluationRun.id))

    @staticmethod
    async def increment(db, tenant_id, run_id, column):
        return await db.scalar(update(EvaluationRun).where(
            EvaluationRun.tenant_id == tenant_id, EvaluationRun.id == run_id,
            EvaluationRun.status == "RUNNING",
        ).values({column: column + 1}).returning(EvaluationRun.id))

    @staticmethod
    async def results(db, tenant_id, run_id):
        return (await db.scalars(select(EvaluationResult).where(
            EvaluationResult.tenant_id == tenant_id, EvaluationResult.run_id == run_id,
        ).order_by(EvaluationResult.created_at, EvaluationResult.id))).all()
