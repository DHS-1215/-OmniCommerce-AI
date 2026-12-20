from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMBaseModel


class DatasetCreate(BaseModel):
    tenant_id: UUID
    name: str = Field(min_length=1, max_length=255)


class DatasetVersionCreate(BaseModel):
    tenant_id: UUID
    case_ids: list[UUID] = Field(min_length=1)


class DatasetView(ORMBaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    latest_version: int


class DatasetVersionView(ORMBaseModel):
    id: UUID
    dataset_id: UUID
    number: int
    content_hash: str
    cases: list[dict[str, Any]]


class RunCreate(BaseModel):
    tenant_id: UUID
    dataset_version_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^[!-~]+$")
    kind: Literal["rag", "agent"]
    agent_type: Literal["customer_service", "shopping_guide", "operation_copilot"] | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    target_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_kind(self):
        if self.kind == "rag" and self.agent_type is not None:
            raise ValueError("agent_type is only permitted for Agent runs")
        if self.kind == "agent" and (self.agent_type is None or self.top_k is not None):
            raise ValueError("Agent runs require agent_type and do not accept top_k")
        return self


class RunView(ORMBaseModel):
    id: UUID
    tenant_id: UUID
    dataset_id: UUID
    dataset_version_id: UUID
    run_no: str
    status: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    total: int
    success_count: int
    failed_count: int
    unknown_count: int
    config: dict[str, Any]
    metric_manifest: list[dict[str, Any]]
    error_summary: str | None


class UsageSubtotal(BaseModel):
    known_subtotal: int | None = Field(description="Subtotal for recorded calls with a known value")
    known_call_count: int
    unknown_call_count: int = Field(description="Recorded calls without a known value")
    status: Literal["COMPLETE", "PARTIAL", "UNKNOWN"]
    reason: Literal["NO_EXPECTED_CALL_REGISTRY", "NO_KNOWN_RECORDED_USAGE"] | None


class RecordedModelCall(BaseModel):
    model_call_log_id: UUID
    logical_call_id: UUID | None
    call_type: str
    status: str
    latency_ms: int | None


class ModelCallStatistics(BaseModel):
    input_tokens: UsageSubtotal
    output_tokens: UsageSubtotal
    total_tokens: UsageSubtotal
    cost_status: Literal["UNKNOWN"] = "UNKNOWN"
    cost_reason: Literal["NO_TRUSTED_COST_SOURCE"] = "NO_TRUSTED_COST_SOURCE"
    cost_amount: Decimal | None = None
    currency: str | None = None
    trace_status: Literal["UNKNOWN"] = "UNKNOWN"
    trace_reason: Literal["NO_EXPECTED_CALL_REGISTRY"] = "NO_EXPECTED_CALL_REGISTRY"
    recorded_call_count: int
    recorded_success_count: int
    recorded_failure_count: int
    recorded_unknown_count: int


class CaseStatistics(ModelCallStatistics):
    snapshot_case_id: UUID
    case_execution_id: UUID | None
    execution_status: str | None
    case_wall_latency_ms: int | None
    case_wall_latency_reason: Literal[
        "NO_EXECUTION", "EXECUTION_RUNNING", "MISSING_FINISH_TIME", "CLOCK_ANOMALY"
    ] | None
    recorded_calls: list[RecordedModelCall]


class RunStatistics(ModelCallStatistics):
    execution_count: int
    missing_execution_count: int
    running_execution_count: int
    case_wall_latency_sample_count: int
    avg_case_wall_latency_ms: float | None
    case_wall_latency_reason: Literal["NO_VALID_CASE_WALL_LATENCY_SAMPLES"] | None
    cases: list[CaseStatistics]


class RunWithStatisticsView(RunView):
    statistics: RunStatistics
