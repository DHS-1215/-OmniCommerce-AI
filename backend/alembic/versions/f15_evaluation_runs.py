"""Add immutable evaluation dataset versions and persisted runs."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "f15_evaluation_runs"
down_revision = "f14_idempotency_records"
branch_labels = None
depends_on = None


def _identity_columns():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def upgrade():
    op.create_table(
        "evaluation_dataset", *_identity_columns(),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_eval_dataset_tenant_id"),
    )
    op.create_table(
        "evaluation_dataset_version", *_identity_columns(),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("cases", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "dataset_id"], ["evaluation_dataset.tenant_id", "evaluation_dataset.id"], name="fk_eval_version_dataset"),
        sa.UniqueConstraint("tenant_id", "dataset_id", "number", name="uq_eval_dataset_version_number"),
        sa.UniqueConstraint("tenant_id", "dataset_id", "id", name="uq_eval_version_tenant_dataset_id"),
    )
    op.create_table(
        "evaluation_run", *_identity_columns(),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("run_no", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("success_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("unknown_count", sa.Integer(), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("metric_manifest", JSONB(), nullable=False),
        sa.Column("error_summary", sa.String(128)),
        sa.ForeignKeyConstraint(
            ["tenant_id", "dataset_id", "dataset_version_id"],
            ["evaluation_dataset_version.tenant_id", "evaluation_dataset_version.dataset_id", "evaluation_dataset_version.id"],
            name="fk_eval_run_version",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_eval_run_tenant_id"),
        sa.UniqueConstraint("tenant_id", "created_by", "idempotency_key", name="uq_eval_run_idempotency"),
        sa.CheckConstraint("status IN ('PENDING','RUNNING','COMPLETED','PARTIAL_FAILED','FAILED','UNKNOWN')", name="ck_eval_run_status"),
    )
    for table in ("evaluation_dataset", "evaluation_dataset_version", "evaluation_run"):
        for column in ("tenant_id", "request_id", "created_at"):
            op.create_index(f"ix_{table}_{column}", table, [column])

    op.add_column("evaluation_result", sa.Column("run_id", sa.Uuid()))
    op.add_column("evaluation_result", sa.Column("snapshot_case_id", sa.Uuid()))
    op.add_column("evaluation_result", sa.Column("execution_status", sa.String(16)))
    op.add_column("evaluation_result", sa.Column("result_payload", JSONB()))
    op.add_column("evaluation_result", sa.Column("metric_results", JSONB()))
    op.create_foreign_key("fk_eval_result_run", "evaluation_result", "evaluation_run",
                          ["tenant_id", "run_id"], ["tenant_id", "id"])
    op.create_unique_constraint("uq_eval_result_run_snapshot", "evaluation_result", ["run_id", "snapshot_case_id"])
    op.create_check_constraint(
        "ck_eval_result_snapshot", "evaluation_result",
        "(run_id IS NULL AND snapshot_case_id IS NULL) OR "
        "(run_id IS NOT NULL AND snapshot_case_id IS NOT NULL AND snapshot_case_id = case_id)",
    )
    op.execute("""
        CREATE FUNCTION reject_eval_dataset_version_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Published evaluation dataset versions are immutable'
                USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER evaluation_dataset_version_immutable
        BEFORE UPDATE OR DELETE ON evaluation_dataset_version
        FOR EACH ROW EXECUTE FUNCTION reject_eval_dataset_version_mutation()
    """)
    op.execute("""
        CREATE FUNCTION validate_eval_result_snapshot() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.run_id IS NOT NULL AND NOT EXISTS (
                SELECT 1
                FROM evaluation_run r
                JOIN evaluation_dataset_version v
                  ON v.tenant_id = r.tenant_id AND v.dataset_id = r.dataset_id
                 AND v.id = r.dataset_version_id
                WHERE r.id = NEW.run_id AND r.tenant_id = NEW.tenant_id
                  AND v.cases @> jsonb_build_array(jsonb_build_object('id', NEW.snapshot_case_id::text))
            ) THEN
                RAISE EXCEPTION 'Evaluation result must reference a case in its run version'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER evaluation_result_snapshot_membership
        BEFORE INSERT OR UPDATE OF run_id, snapshot_case_id, tenant_id ON evaluation_result
        FOR EACH ROW EXECUTE FUNCTION validate_eval_result_snapshot()
    """)


def downgrade():
    # Refuse to erase reproducibility evidence. Use a reviewed archive/restore plan after use.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM evaluation_dataset) THEN
                RAISE EXCEPTION 'Evaluation datasets exist; archive or restore before downgrading';
            END IF;
        END;
        $$
    """)
    op.execute("DROP TRIGGER evaluation_result_snapshot_membership ON evaluation_result")
    op.execute("DROP FUNCTION validate_eval_result_snapshot()")
    op.drop_constraint("ck_eval_result_snapshot", "evaluation_result", type_="check")
    op.drop_constraint("uq_eval_result_run_snapshot", "evaluation_result", type_="unique")
    op.drop_constraint("fk_eval_result_run", "evaluation_result", type_="foreignkey")
    for column in ("metric_results", "result_payload", "execution_status", "snapshot_case_id", "run_id"):
        op.drop_column("evaluation_result", column)
    op.drop_table("evaluation_run")
    op.drop_table("evaluation_dataset_version")
    op.execute("DROP FUNCTION reject_eval_dataset_version_mutation()")
    op.drop_table("evaluation_dataset")
