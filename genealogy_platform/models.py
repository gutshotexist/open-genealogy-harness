from __future__ import annotations

import enum
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OrganizationRole(str, enum.Enum):
    OWNER = "owner"
    ADMIN = "admin"
    RESEARCHER = "researcher"
    REVIEWER = "reviewer"
    CLIENT = "client"


class CaseStatus(str, enum.Enum):
    ACTIVE = "active"
    NEEDS_INPUT = "needs_input"
    COMPLETE = "complete"
    EXHAUSTED = "exhausted"
    ARCHIVED = "archived"


class WorkflowState(str, enum.Enum):
    INTAKE = "intake"
    NORMALIZE = "normalize"
    PLAN = "plan"
    ACQUIRE = "acquire"
    INGEST = "ingest"
    KRAKEN = "kraken"
    EXTRACT = "extract"
    REVIEW = "review"
    EVIDENCE = "evidence"
    REPLAN = "replan"
    NEEDS_INPUT = "needs_input"
    SOURCE_GAP = "source_gap"
    COMPLETE = "complete"
    EXHAUSTED = "exhausted"


class ClaimStatus(str, enum.Enum):
    CANDIDATE = "candidate"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CONTESTED = "contested"
    SOURCE_GAP = "source_gap"


class RelationshipStatus(str, enum.Enum):
    CANDIDATE = "candidate"
    RECONSTRUCTION = "reconstruction"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CONTESTED = "contested"


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(512))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class OrganizationMembership(Base):
    __tablename__ = "organization_memberships"
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[OrganizationRole] = mapped_column(
        Enum(OrganizationRole, native_enum=False), default=OrganizationRole.RESEARCHER
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    organization: Mapped[Organization] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class ResearchCase(Base):
    __tablename__ = "research_cases"
    __table_args__ = (
        UniqueConstraint("organization_id", "code"),
        Index("ix_cases_org_status", "organization_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(240))
    client_name: Mapped[str | None] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[CaseStatus] = mapped_column(
        Enum(CaseStatus, native_enum=False), default=CaseStatus.ACTIVE
    )
    stage: Mapped[WorkflowState] = mapped_column(
        Enum(WorkflowState, native_enum=False), default=WorkflowState.INTAKE
    )
    next_action: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    intake: Mapped[CaseIntake | None] = relationship(
        back_populates="case", cascade="all, delete-orphan", uselist=False
    )
    plans: Mapped[list[ResearchPlan]] = relationship(
        back_populates="case", cascade="all, delete-orphan"
    )


class CaseIntake(Base):
    __tablename__ = "case_intakes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_cases.id", ondelete="CASCADE"), unique=True, index=True
    )
    subject_name: Mapped[str] = mapped_column(String(240))
    name_variants: Mapped[list[str]] = mapped_column(JSON, default=list)
    birth_from: Mapped[int | None] = mapped_column(Integer)
    birth_to: Mapped[int | None] = mapped_column(Integer)
    places: Mapped[list[str]] = mapped_column(JSON, default=list)
    religion: Mapped[str | None] = mapped_column(String(120))
    migrations: Mapped[list[str]] = mapped_column(JSON, default=list)
    known_facts: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    available_documents: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    consent_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    living_people_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    case: Mapped[ResearchCase] = relationship(back_populates="intake")


class ResearchPlan(Base):
    __tablename__ = "research_plans"
    __table_args__ = (Index("ix_plans_org_case", "organization_id", "case_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_cases.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(40), default="candidate")
    plan_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    provider: Mapped[str] = mapped_column(String(80), default="deepseek")
    model: Mapped[str] = mapped_column(String(120))
    prompt_version: Mapped[str] = mapped_column(String(40))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    case: Mapped[ResearchCase] = relationship(back_populates="plans")


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_cases.id", ondelete="CASCADE"), index=True
    )
    state: Mapped[WorkflowState] = mapped_column(
        Enum(WorkflowState, native_enum=False), default=WorkflowState.INTAKE
    )
    status: Mapped[str] = mapped_column(String(40), default="running")
    budget_rubles: Mapped[float | None] = mapped_column(Float)
    budget_pages: Mapped[int | None] = mapped_column(Integer)
    budget_researcher_minutes: Mapped[int | None] = mapped_column(Integer)
    spent_rubles: Mapped[float] = mapped_column(Float, default=0)
    processed_pages: Mapped[int] = mapped_column(Integer, default=0)
    researcher_minutes: Mapped[int] = mapped_column(Integer, default=0)
    needs_input: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class EvidenceDocument(Base):
    __tablename__ = "evidence_documents"
    __table_args__ = (
        UniqueConstraint("organization_id", "case_id", "sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_cases.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(300))
    source_locator: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str | None] = mapped_column(Text)
    can_store_original: Mapped[bool] = mapped_column(Boolean, default=False)
    rights_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MachineReading(Base):
    __tablename__ = "machine_readings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_documents.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int] = mapped_column(Integer)
    region: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    text: Mapped[str] = mapped_column(Text)
    engine: Mapped[str] = mapped_column(String(40), default="kraken")
    model_sha256: Mapped[str] = mapped_column(String(64))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    legacy_engine: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class HumanReading(Base):
    __tablename__ = "human_readings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(index=True)
    machine_reading_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("machine_readings.id", ondelete="CASCADE"), index=True
    )
    literal_text: Mapped[str] = mapped_column(Text)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Claim(Base):
    __tablename__ = "evidence_claims"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_cases.id", ondelete="CASCADE"), index=True
    )
    subject: Mapped[str] = mapped_column(String(300))
    predicate: Mapped[str] = mapped_column(String(160))
    value: Mapped[str] = mapped_column(Text)
    status: Mapped[ClaimStatus] = mapped_column(
        Enum(ClaimStatus, native_enum=False), default=ClaimStatus.CANDIDATE
    )
    source_locator: Mapped[str | None] = mapped_column(Text)
    human_reading_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("human_readings.id"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RelationshipAssertion(Base):
    __tablename__ = "relationship_assertions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_cases.id", ondelete="CASCADE"), index=True
    )
    subject_person: Mapped[str] = mapped_column(String(300))
    relationship: Mapped[str] = mapped_column(String(120))
    object_person: Mapped[str] = mapped_column(String(300))
    status: Mapped[RelationshipStatus] = mapped_column(
        Enum(RelationshipStatus, native_enum=False),
        default=RelationshipStatus.CANDIDATE,
    )
    supporting_claim_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    contradictions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_org_created", "organization_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    case_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(120))
    entity_type: Mapped[str] = mapped_column(String(120))
    entity_id: Mapped[str] = mapped_column(String(120))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
