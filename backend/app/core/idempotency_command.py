"""Validated business commands and separately supplied trusted audit context."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping

from app.schemas.ticket import CustomerServiceTicketCreateRequest
from app.schemas.aftersale import AfterSaleCreateRequest


@dataclass(frozen=True, slots=True)
class AuditContext:
    """Trusted metadata is never extracted from user-supplied metadata keys."""
    fields: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class DomainCommand:
    operation: str
    fields: dict[str, Any]


def _decimal_value(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if not value.is_finite():
        raise ValueError("Non-finite amount")
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def ticket_command(payload: CustomerServiceTicketCreateRequest) -> DomainCommand:
    fields = payload.model_dump(mode="json")
    fields.pop("tenant_id")  # bound separately by authenticated principal
    return DomainCommand("ticket.create", fields)


def aftersale_command(payload: AfterSaleCreateRequest) -> DomainCommand:
    fields = payload.model_dump(mode="json")
    fields.pop("tenant_id")
    fields["refund_amount"] = _decimal_value(payload.refund_amount)
    return DomainCommand("aftersale.create", fields)
