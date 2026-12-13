"""Knowledge ACL v1. Only authenticated, request-scoped user principals are supported."""
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.exceptions import ForbiddenException, UnauthorizedException

READ_ROLES = frozenset({"admin", "operator", "viewer"})
_CONTEXT = object()


@dataclass(frozen=True, slots=True)
class AuthorizationContext:
    user_id: UUID
    tenant_id: UUID
    role: str
    principal_type: Literal["user"] = "user"


def principal_for(db, tenant_id: UUID, *, write: bool = False) -> AuthorizationContext:
    principal = db.info.get(_CONTEXT)
    if not AuthorizationService.valid(principal):
        raise UnauthorizedException("Missing authenticated principal")
    if (principal.tenant_id != tenant_id or principal.role not in READ_ROLES
            or (write and principal.role != "admin")):
        raise ForbiddenException("Knowledge permission denied")
    return principal


class Grant(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    subject_type: Literal["user", "role"]
    subject_id: str = Field(min_length=1)
    actions: list[Literal["read"]] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_subject(self):
        if self.subject_id.strip() != self.subject_id:
            raise ValueError("Invalid subject")
        if self.subject_type == "role" and self.subject_id not in READ_ROLES:
            raise ValueError("Unknown role")
        return self


class DocumentACL(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    schema_version: int = Field(ge=1, le=1)
    visibility: Literal["tenant", "restricted"]
    grants: list[Grant]

    @classmethod
    def parse_stored(cls, value):
        if value is None or (type(value) is dict and not value):
            return cls(schema_version=1, visibility="tenant", grants=[])
        return cls.model_validate(value)


def creation_acl(value=None) -> dict:
    return DocumentACL.parse_stored(value).model_dump()


class AuthorizationService:
    @staticmethod
    def valid(principal) -> bool:
        return (isinstance(principal, AuthorizationContext) and principal.principal_type == "user"
                and isinstance(principal.user_id, UUID) and isinstance(principal.tenant_id, UUID)
                and isinstance(principal.role, str))

    @classmethod
    def allows(cls, principal, resource, action: str, *, retrieval=False) -> bool:
        if not cls.valid(principal) or principal.tenant_id != resource.tenant_id:
            return False
        if action != "read" or principal.role not in READ_ROLES:
            return False
        try:
            acl = DocumentACL.parse_stored(resource.acl_json)
        except ValidationError:
            return False
        subjects = {"user": str(principal.user_id), "role": principal.role}
        if acl.visibility == "restricted" and not any(
            grant.subject_id == subjects[grant.subject_type] and action in grant.actions
            for grant in acl.grants
        ):
            return False
        return resource.deleted_at is None and (
            not retrieval or resource.status in {"indexed", "active"}
        )
