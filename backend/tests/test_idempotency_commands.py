"""Domain command normalization without a database or service dependencies."""
from decimal import Decimal
from uuid import uuid4

from app.core.idempotency_command import aftersale_command, ticket_command
from app.core.idempotency_contract import fingerprint
from app.schemas.aftersale import AfterSaleCreateRequest
from app.schemas.ticket import CustomerServiceTicketCreateRequest


def test_ticket_schema_defaults_and_business_metadata_are_fingerprinted():
    tenant = uuid4()
    one = CustomerServiceTicketCreateRequest(tenant_id=tenant, category="other", title="t", metadata_json={"session_id": "user-value"})
    two = CustomerServiceTicketCreateRequest(tenant_id=tenant, category="other", title="t", source="api", priority="normal", metadata_json={"session_id": "different"})
    first, second = ticket_command(one), ticket_command(two)
    assert first.fields["source"] == second.fields["source"] == "api"
    assert first.fields["metadata_json"]["session_id"] == "user-value"
    assert fingerprint(first.operation, first.fields, key_version="1", keys={"1": b"k"}) != fingerprint(second.operation, second.fields, key_version="1", keys={"1": b"k"})


def test_aftersale_decimal_equivalence_and_none_distinct_from_empty():
    tenant = uuid4()
    values = dict(tenant_id=tenant, user_no="u", order_no="o", after_sale_type="refund", reason="r")
    one = aftersale_command(AfterSaleCreateRequest(**values, refund_amount=Decimal("1.00")))
    two = aftersale_command(AfterSaleCreateRequest(**values, refund_amount=Decimal("1.0")))
    three = aftersale_command(AfterSaleCreateRequest(**values, refund_amount=Decimal("1"), evidence_json=[]))
    assert one.fields == two.fields
    assert one.fields != three.fields


def test_record_schema_has_tenant_principal_operation_key_uniqueness():
    from sqlalchemy import UniqueConstraint
    from app.models.idempotency import IdempotencyRecord
    constraints = [item for item in IdempotencyRecord.__table__.constraints if isinstance(item, UniqueConstraint)]
    assert any([column.name for column in item.columns] == ["tenant_id", "principal_id", "operation", "key_hash"] for item in constraints)
