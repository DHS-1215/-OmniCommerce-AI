"""Add scoped idempotency records for customer-service writes.

Revision ID: f14_idempotency_records
Revises: e13_create_auth_account
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "f14_idempotency_records"
down_revision = "e13_create_auth_account"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("principal_id", sa.UUID(), nullable=False),
        sa.Column("operation", sa.String(40), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("fingerprint_version", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("resource_type", sa.String(32)),
        sa.Column("resource_id", sa.UUID()),
        sa.Column("result_json", JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("tenant_id", "principal_id", "operation", "key_hash", name="uq_idempotency_scope"),
    )


def downgrade():
    # Destructive to replay protection; execute only with an approved rollback plan.
    op.drop_table("idempotency_records")
