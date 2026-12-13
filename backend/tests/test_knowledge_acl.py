from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.resource_authorization import AuthorizationContext, AuthorizationService, creation_acl


def restricted(kind="role", subject="operator", action="read"):
    return {"schema_version": 1, "visibility": "restricted", "grants": [
        {"subject_type": kind, "subject_id": subject, "actions": [action]},
    ]}


def resource(actor, acl):
    return SimpleNamespace(tenant_id=actor.tenant_id, deleted_at=None, status="indexed", acl_json=acl)


@pytest.mark.parametrize("legacy", [None, {}])
def test_legacy(legacy):
    actor = AuthorizationContext(uuid4(), uuid4(), "viewer")
    doc = resource(actor, legacy)
    assert AuthorizationService.allows(actor, doc, "read")
    assert doc.acl_json == legacy
    assert creation_acl(legacy) == {"schema_version": 1, "visibility": "tenant", "grants": []}
    for invalid in (None, replace(actor, role="unknown"), replace(actor, tenant_id=uuid4()),
                    replace(actor, principal_type="service")):
        assert not AuthorizationService.allows(invalid, doc, "read")


@pytest.mark.parametrize("acl", [
    [], False, "", {"roles": ["operator"]}, {"schema_version": 1},
    dict(restricted(), schema_version=2), dict(restricted(), schema_version=True),
    dict(restricted(), schema_version=1.0), dict(restricted(), visibility="public"),
    dict(restricted(), extra=True), dict(restricted(), grants=None),
    dict(restricted(), grants=[{}]), restricted("group"), restricted("role", "unknown"),
    restricted("user", " "), restricted(action="write"),
    dict(restricted(), grants=restricted()["grants"] + [{}]),
])
def test_fail_closed(acl):
    actor = AuthorizationContext(uuid4(), uuid4(), "operator")
    assert not AuthorizationService.allows(actor, resource(actor, acl), "read")
    with pytest.raises(ValidationError):
        creation_acl(acl)


@pytest.mark.parametrize("kind", ["user", "role"])
def test_restricted(kind):
    actor = AuthorizationContext(uuid4(), uuid4(), "operator")
    doc = resource(actor, restricted(kind, str(actor.user_id) if kind == "user" else "operator"))
    allows = AuthorizationService.allows
    assert allows(actor, doc, "read", retrieval=True)
    assert not allows(actor, doc, "write")
    assert not allows(replace(actor, tenant_id=uuid4()), doc, "read")
    assert not allows(replace(actor, role="unknown"), doc, "read")
    for role in ("viewer", "admin"):
        assert not allows(replace(actor, role=role, user_id=uuid4()), doc, "read")
    doc.status = "disabled"
    assert not allows(actor, doc, "read", retrieval=True)
    doc.deleted_at = object()
    assert not allows(actor, doc, "read")


def test_internal_calls_require_identity():
    import asyncio
    from app.core.exceptions import UnauthorizedException
    from app.services.knowledge_service import KnowledgeService
    from app.tools.knowledge_tools import KnowledgeTools

    db = SimpleNamespace(info={})
    service = KnowledgeService()
    args = dict(tenant_id=uuid4(), user_id=uuid4(), query="test")
    with pytest.raises(UnauthorizedException):
        asyncio.run(service.search(db, **args))
    result = asyncio.run(KnowledgeTools(db, service).search_knowledge(**args))
    assert not result.success and result.error_code == "UNAUTHORIZED"
