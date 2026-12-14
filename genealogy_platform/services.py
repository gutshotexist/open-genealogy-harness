from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import (
    AuditEvent,
    Claim,
    ClaimStatus,
    OrganizationMembership,
    OrganizationRole,
    ResearchCase,
    User,
)

WRITE_ROLES = {
    OrganizationRole.OWNER,
    OrganizationRole.ADMIN,
    OrganizationRole.RESEARCHER,
    OrganizationRole.REVIEWER,
}
REVIEW_ROLES = {
    OrganizationRole.OWNER,
    OrganizationRole.ADMIN,
    OrganizationRole.REVIEWER,
}
MANAGE_MEMBER_ROLES = {
    OrganizationRole.OWNER,
    OrganizationRole.ADMIN,
}


def normalize_email(value: str) -> str:
    return value.strip().casefold()


def membership_for(
    session: Session, user_id: uuid.UUID, organization_id: uuid.UUID
) -> OrganizationMembership:
    membership = session.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.organization_id == organization_id,
        )
    )
    if membership is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Organization access denied")
    return membership


def require_role(
    membership: OrganizationMembership, allowed: set[OrganizationRole]
) -> None:
    if membership.role not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")


def case_for_org(
    session: Session, case_id: uuid.UUID, organization_id: uuid.UUID
) -> ResearchCase:
    case = session.scalar(
        select(ResearchCase).where(
            ResearchCase.id == case_id,
            ResearchCase.organization_id == organization_id,
        )
    )
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


def next_case_code(session: Session, organization_id: uuid.UUID) -> str:
    count = session.scalar(
        select(func.count(ResearchCase.id)).where(
            ResearchCase.organization_id == organization_id
        )
    )
    return f"D-{datetime.now().year}-{int(count or 0) + 1:04d}"


def audit(
    session: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | str,
    case_id: uuid.UUID | None = None,
    details: dict[str, object] | None = None,
) -> None:
    session.add(
        AuditEvent(
            organization_id=organization_id,
            case_id=case_id,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details or {},
        )
    )


def review_claim(
    claim: Claim,
    *,
    decision: str,
    source_locator: str | None,
    reviewer: User,
) -> Claim:
    if decision == "accepted":
        locator = (source_locator or claim.source_locator or "").strip()
        if not locator:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Accepted claim requires a source locator",
            )
        if claim.human_reading_id is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Accepted claim requires a human reading",
            )
        claim.source_locator = locator
    claim.status = ClaimStatus(decision)
    claim.reviewed_by = reviewer.id
    claim.reviewed_at = datetime.now(timezone.utc)
    return claim
