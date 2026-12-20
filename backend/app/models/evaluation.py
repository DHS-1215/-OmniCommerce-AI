# -*- coding: utf-8 -*-
from __future__ import annotations

"""
创建时间    :2026/04/26 22:36
IDE       :PyCharm
作者      :董宏升

评测用例与评测结果模型。
"""
# 每次解决问题，我都在成长，不要着急，不要气馁！
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.mixins import BusinessBaseMixin, LogBaseMixin, TenantMixin, UUIDPrimaryKeyMixin

EvaluationJSON = JSON().with_variant(JSONB(), "postgresql")


class EvaluationDataset(LogBaseMixin, Base):
    __tablename__ = "evaluation_dataset"
    __table_args__ = (UniqueConstraint("tenant_id", "id", name="uq_eval_dataset_tenant_id"),)

    name: Mapped[str] = mapped_column(String(255))
    latest_version: Mapped[int] = mapped_column(Integer, default=0)


class EvaluationDatasetVersion(LogBaseMixin, Base):
    __tablename__ = "evaluation_dataset_version"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "dataset_id"], ["evaluation_dataset.tenant_id", "evaluation_dataset.id"], name="fk_eval_version_dataset"),
        UniqueConstraint("tenant_id", "dataset_id", "number", name="uq_eval_dataset_version_number"),
        UniqueConstraint("tenant_id", "dataset_id", "id", name="uq_eval_version_tenant_dataset_id"),
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column()
    number: Mapped[int] = mapped_column()
    content_hash: Mapped[str] = mapped_column(String(64))
    cases: Mapped[list[dict]] = mapped_column(EvaluationJSON)


class EvaluationRun(LogBaseMixin, Base):
    __tablename__ = "evaluation_run"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "dataset_id", "dataset_version_id"],
            ["evaluation_dataset_version.tenant_id", "evaluation_dataset_version.dataset_id", "evaluation_dataset_version.id"],
            name="fk_eval_run_version",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_eval_run_tenant_id"),
        UniqueConstraint("tenant_id", "created_by", "idempotency_key", name="uq_eval_run_idempotency"),
        CheckConstraint("status IN ('PENDING','RUNNING','COMPLETED','PARTIAL_FAILED','FAILED','UNKNOWN')", name="ck_eval_run_status"),
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column()
    dataset_version_id: Mapped[uuid.UUID] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column()
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    run_no: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    total: Mapped[int] = mapped_column()
    success_count: Mapped[int] = mapped_column(default=0)
    failed_count: Mapped[int] = mapped_column(default=0)
    unknown_count: Mapped[int] = mapped_column(default=0)
    config: Mapped[dict] = mapped_column(EvaluationJSON)
    metric_manifest: Mapped[list[dict]] = mapped_column(EvaluationJSON)
    error_summary: Mapped[str | None] = mapped_column(String(128))


class EvaluationCaseExecution(UUIDPrimaryKeyMixin, TenantMixin, Base):
    __tablename__ = "evaluation_case_execution"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "run_id"], ["evaluation_run.tenant_id", "evaluation_run.id"], name="fk_eval_execution_run"),
        UniqueConstraint("tenant_id", "id", name="uq_eval_execution_tenant_id"),
        UniqueConstraint("tenant_id", "run_id", "snapshot_case_id", "id", name="uq_eval_execution_scope"),
        CheckConstraint("status IN ('RUNNING','SUCCEEDED','FAILED','UNKNOWN')", name="ck_eval_execution_status"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column()
    snapshot_case_id: Mapped[uuid.UUID] = mapped_column()
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvaluationCase(BusinessBaseMixin, Base):
    """
    评测用例表。

    表名：evaluation_case
    """

    __tablename__ = "evaluation_case"

    case_no: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="评测用例业务编号",
    )

    case_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        comment="用例类型：rag/agent/prompt/tool",
    )

    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="用例名称",
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="用例说明",
    )

    input_json: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        comment="输入 JSON",
    )

    expected_output_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="期望输出 JSON",
    )

    reference_context_json: Mapped[list | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="参考上下文 JSON",
    )

    tags_json: Mapped[list | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="标签 JSON",
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        index=True,
        comment="用例状态：active/inactive/archived",
    )

    metadata_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="扩展元数据 JSON",
    )

    results = relationship(
        "EvaluationResult",
        back_populates="case",
        lazy="selectin",
    )

    __table_args__ = (
        Index(
            "ix_evaluation_case_tenant_type_status",
            "tenant_id",
            "case_type",
            "status",
        ),
        Index(
            "ix_evaluation_case_tenant_case_no",
            "tenant_id",
            "case_no",
        ),
    )


class EvaluationResult(LogBaseMixin, Base):
    """
    评测结果表。

    表名：evaluation_result
    """

    __tablename__ = "evaluation_result"

    run_id: Mapped[uuid.UUID | None] = mapped_column()
    snapshot_case_id: Mapped[uuid.UUID | None] = mapped_column()
    case_execution_id: Mapped[uuid.UUID | None] = mapped_column()
    execution_status: Mapped[str | None] = mapped_column(String(16))
    result_payload: Mapped[dict | None] = mapped_column(EvaluationJSON)
    metric_results: Mapped[list[dict] | None] = mapped_column(EvaluationJSON)

    case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("evaluation_case.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="评测用例 ID",
    )

    run_no: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        index=True,
        comment="评测运行批次编号",
    )

    target_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        comment="评测目标类型：rag/agent/prompt/tool",
    )

    target_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        index=True,
        comment="评测目标 ID，例如 prompt_version_id 或检索策略 ID",
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="success",
        index=True,
        comment="评测状态：success/failed/skipped",
    )

    score: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4),
        nullable=True,
        comment="综合得分",
    )

    answer_relevance: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4),
        nullable=True,
        comment="答案相关性",
    )

    faithfulness: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4),
        nullable=True,
        comment="忠实度",
    )

    context_recall: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4),
        nullable=True,
        comment="上下文召回",
    )

    context_precision: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4),
        nullable=True,
        comment="上下文精确率",
    )

    tool_call_success_rate: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4),
        nullable=True,
        comment="工具调用成功率",
    )

    agent_task_success_rate: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4),
        nullable=True,
        comment="Agent 任务成功率",
    )

    latency_ms: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="耗时毫秒",
    )

    token_cost: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6),
        nullable=True,
        comment="Token 成本",
    )

    input_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="评测输入摘要",
    )

    output_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="评测输出摘要",
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="错误信息摘要",
    )

    metrics_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="完整指标 JSON",
    )

    metadata_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="扩展元数据 JSON",
    )

    case = relationship(
        "EvaluationCase",
        back_populates="results",
        lazy="selectin",
    )

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "run_id"], ["evaluation_run.tenant_id", "evaluation_run.id"], name="fk_eval_result_run"),
        ForeignKeyConstraint(
            ["tenant_id", "run_id", "snapshot_case_id", "case_execution_id"],
            ["evaluation_case_execution.tenant_id", "evaluation_case_execution.run_id",
             "evaluation_case_execution.snapshot_case_id", "evaluation_case_execution.id"],
            name="fk_eval_result_execution",
        ),
        CheckConstraint("case_execution_id IS NULL OR (run_id IS NOT NULL AND snapshot_case_id IS NOT NULL)",
                        name="ck_eval_result_execution_scope"),
        UniqueConstraint("run_id", "snapshot_case_id", name="uq_eval_result_run_snapshot"),
        CheckConstraint(
            "(run_id IS NULL AND snapshot_case_id IS NULL) OR "
            "(run_id IS NOT NULL AND snapshot_case_id IS NOT NULL AND snapshot_case_id = case_id)",
            name="ck_eval_result_snapshot",
        ),
        Index(
            "ix_evaluation_result_tenant_run",
            "tenant_id",
            "run_no",
        ),
        Index(
            "ix_evaluation_result_tenant_target",
            "tenant_id",
            "target_type",
            "target_id",
        ),
        Index(
            "ix_evaluation_result_tenant_case_created",
            "tenant_id",
            "case_id",
            "created_at",
        ),
    )
