# -*- coding: utf-8 -*-
from __future__ import annotations

"""
创建时间    :2026/04/28 18:13
IDE       :PyCharm
作者      :董宏升
"""
# 每次解决问题，我都在成长，不要着急，不要气馁！
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.db.session import AuditSessionLocal
from app.models.llm import ModelCallLog
from app.models.evaluation import EvaluationCaseExecution
from app.models.prompt import PromptTemplate, PromptVersion


class InvalidModelLogPromptReference(ValueError):
    """An audit reference did not resolve within the authorized tenant."""


async def validate_model_log_prompt_reference(
        session, *, tenant_id: uuid.UUID, prompt_template_id: uuid.UUID | None,
        prompt_version_id: uuid.UUID | None,
) -> None:
    if prompt_version_id is not None:
        statement = (
            select(PromptVersion.id)
            .join(PromptTemplate, PromptTemplate.id == PromptVersion.template_id)
            .where(PromptVersion.id == prompt_version_id, PromptVersion.tenant_id == tenant_id,
                   PromptTemplate.tenant_id == tenant_id)
        )
        if prompt_template_id is not None:
            statement = statement.where(PromptVersion.template_id == prompt_template_id)
    elif prompt_template_id is not None:
        statement = select(PromptTemplate.id).where(
            PromptTemplate.id == prompt_template_id, PromptTemplate.tenant_id == tenant_id,
        )
    else:
        return
    if await session.scalar(statement) is None:
        raise InvalidModelLogPromptReference("Model log prompt reference is not independently visible")


class ModelCallLogService:
    """
    模型调用日志服务。

    仅负责 model_call_log 入库。
    不负责真实模型调用，不负责 Prompt 渲染，不负责 Agent / RAG。
    """

    def __init__(self, *, session_factory=None) -> None:
        self.session_factory = session_factory or AuditSessionLocal

    async def create_log(
            self,
            *,
            tenant_id: uuid.UUID,
            provider: str,
            model_name: str,
            model_type: str,
            call_type: str,
            status: str,
            request_id: str | None = None,
            user_id: uuid.UUID | None = None,
            prompt_template_id: uuid.UUID | None = None,
            prompt_version_id: uuid.UUID | None = None,
            input_tokens: int | None = None,
            output_tokens: int | None = None,
            total_tokens: int | None = None,
            cost_amount: Decimal | None = None,
            currency: str | None = None,
            latency_ms: int | None = None,
            error_code: str | None = None,
            metadata_json: dict[str, Any] | None = None,
            case_execution_id: uuid.UUID | None = None,
            logical_call_id: uuid.UUID | None = None,
    ) -> ModelCallLog:
        if case_execution_id is not None and logical_call_id is None:
            raise ValueError("Evaluation audit requires a logical call ID")
        log = ModelCallLog(
            tenant_id=tenant_id,
            request_id=request_id,
            user_id=user_id,
            provider=provider,
            model_name=model_name,
            model_type=model_type,
            call_type=call_type,
            prompt_template_id=prompt_template_id,
            prompt_version_id=prompt_version_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost_amount=cost_amount,
            currency=currency,
            latency_ms=latency_ms,
            status=status,
            error_code=error_code,
            metadata_json=metadata_json,
            case_execution_id=case_execution_id,
            logical_call_id=logical_call_id if logical_call_id is not None else uuid.uuid4(),
        )

        # This session owns only the model-call record. Prompt foreign keys must
        # already be committed and visible to an independent transaction.
        async with self.session_factory() as session:
            if case_execution_id is not None:
                execution = await session.scalar(select(EvaluationCaseExecution.id).where(
                    EvaluationCaseExecution.id == case_execution_id,
                    EvaluationCaseExecution.tenant_id == tenant_id,
                    EvaluationCaseExecution.status == "RUNNING",
                ))
                if execution is None:
                    raise ValueError("No active Evaluation Case execution for tenant")
            await validate_model_log_prompt_reference(
                session, tenant_id=tenant_id, prompt_template_id=prompt_template_id,
                prompt_version_id=prompt_version_id,
            )
            session.add(log)
            try:
                await session.flush()
                await session.refresh(log)
                await session.commit()
            except Exception:
                await session.rollback()
                raise

        return log
