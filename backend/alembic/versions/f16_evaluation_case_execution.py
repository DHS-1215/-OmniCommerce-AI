"""Associate Evaluation case executions with model audit logs."""

from alembic import op
import sqlalchemy as sa

revision = "f16_evaluation_case_execution"
down_revision = "f15_evaluation_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "evaluation_case_execution",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_case_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "run_id"], ["evaluation_run.tenant_id", "evaluation_run.id"],
                                name="fk_eval_execution_run"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_eval_execution_tenant_id"),
        sa.UniqueConstraint("tenant_id", "run_id", "snapshot_case_id", "id", name="uq_eval_execution_scope"),
        sa.CheckConstraint("status IN ('RUNNING','SUCCEEDED','FAILED','UNKNOWN')", name="ck_eval_execution_status"),
    )
    op.create_index("ix_evaluation_case_execution_tenant_id", "evaluation_case_execution", ["tenant_id"])
    # Reuse the existing immutable version membership predicate.
    op.execute("""
        CREATE TRIGGER evaluation_execution_snapshot_membership
        BEFORE INSERT OR UPDATE OF run_id, snapshot_case_id, tenant_id ON evaluation_case_execution
        FOR EACH ROW EXECUTE FUNCTION validate_eval_result_snapshot()
    """)
    op.add_column("evaluation_result", sa.Column("case_execution_id", sa.Uuid()))
    op.create_check_constraint("ck_eval_result_execution_scope", "evaluation_result",
                               "case_execution_id IS NULL OR (run_id IS NOT NULL AND snapshot_case_id IS NOT NULL)")
    op.create_foreign_key(
        "fk_eval_result_execution", "evaluation_result", "evaluation_case_execution",
        ["tenant_id", "run_id", "snapshot_case_id", "case_execution_id"],
        ["tenant_id", "run_id", "snapshot_case_id", "id"],
    )
    op.add_column("model_call_log", sa.Column("case_execution_id", sa.Uuid()))
    op.add_column("model_call_log", sa.Column("logical_call_id", sa.Uuid()))
    op.create_foreign_key("fk_model_log_case_execution", "model_call_log", "evaluation_case_execution",
                          ["tenant_id", "case_execution_id"], ["tenant_id", "id"])
    op.create_unique_constraint("uq_model_log_logical_call", "model_call_log", ["logical_call_id"])
    op.create_check_constraint("ck_model_log_execution_call", "model_call_log",
                               "case_execution_id IS NULL OR logical_call_id IS NOT NULL")
    op.create_index("ix_model_log_case_execution", "model_call_log", ["tenant_id", "case_execution_id"])


def downgrade():
    op.drop_index("ix_model_log_case_execution", table_name="model_call_log")
    op.drop_constraint("ck_model_log_execution_call", "model_call_log", type_="check")
    op.drop_constraint("uq_model_log_logical_call", "model_call_log", type_="unique")
    op.drop_constraint("fk_model_log_case_execution", "model_call_log", type_="foreignkey")
    op.drop_column("model_call_log", "logical_call_id")
    op.drop_column("model_call_log", "case_execution_id")
    op.drop_constraint("fk_eval_result_execution", "evaluation_result", type_="foreignkey")
    op.drop_constraint("ck_eval_result_execution_scope", "evaluation_result", type_="check")
    op.drop_column("evaluation_result", "case_execution_id")
    op.drop_table("evaluation_case_execution")
