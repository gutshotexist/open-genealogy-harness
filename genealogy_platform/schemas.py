from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from .models import CaseStatus, ClaimStatus, OrganizationRole, WorkflowState


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class BootstrapRequest(BaseModel):
    organization_name: str = Field(min_length=2, max_length=200)
    organization_slug: str = Field(pattern=r"^[a-z][a-z0-9-]{2,79}$")
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=12, max_length=200)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(pattern=r"^[a-z][a-z0-9-]{2,79}$")


class OrganizationOut(APIModel):
    id: uuid.UUID
    name: str
    slug: str
    role: str | None = None


class UserOut(APIModel):
    id: uuid.UUID
    email: EmailStr
    full_name: str


class MemberCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    role: OrganizationRole
    password: str | None = Field(default=None, min_length=12, max_length=200)


class MemberOut(APIModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: OrganizationRole
    created_at: datetime


class CaseCreate(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9-]{2,50}$")
    title: str = Field(min_length=2, max_length=240)
    client_name: str | None = Field(default=None, max_length=200)
    goal: str = Field(min_length=10, max_length=5000)
    due_date: date | None = None


class CaseOut(APIModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    code: str
    title: str
    client_name: str | None
    goal: str
    status: CaseStatus
    stage: WorkflowState
    next_action: str | None
    due_date: date | None
    created_at: datetime
    updated_at: datetime


class IntakeUpsert(BaseModel):
    subject_name: str = Field(min_length=2, max_length=240)
    name_variants: list[str] = Field(default_factory=list, max_length=50)
    birth_from: int | None = Field(default=None, ge=1000, le=2100)
    birth_to: int | None = Field(default=None, ge=1000, le=2100)
    places: list[str] = Field(default_factory=list, max_length=100)
    religion: str | None = Field(default=None, max_length=120)
    migrations: list[str] = Field(default_factory=list, max_length=100)
    known_facts: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    available_documents: list[dict[str, Any]] = Field(
        default_factory=list, max_length=200
    )
    consent_confirmed: bool = False
    living_people_mode: bool = False

    @model_validator(mode="after")
    def validate_years(self) -> "IntakeUpsert":
        if self.birth_from and self.birth_to and self.birth_from > self.birth_to:
            raise ValueError("birth_from must be less than or equal to birth_to")
        return self


class IntakeOut(IntakeUpsert):
    id: uuid.UUID
    case_id: uuid.UUID
    updated_at: datetime


class PlanHypothesis(BaseModel):
    statement: str = Field(min_length=5, max_length=1000)
    rationale: str = Field(min_length=5, max_length=2000)
    test: str = Field(min_length=5, max_length=2000)


class PlanSourceQuery(BaseModel):
    source_type: str = Field(min_length=2, max_length=200)
    jurisdiction: str = Field(min_length=2, max_length=300)
    period: str = Field(min_length=2, max_length=120)
    query_variants: list[str] = Field(min_length=1, max_length=50)
    expected_evidence: str = Field(min_length=3, max_length=1000)


class ResearchPlanPayload(BaseModel):
    goal: str = Field(min_length=5, max_length=2000)
    hypotheses: list[PlanHypothesis] = Field(min_length=1, max_length=20)
    source_queries: list[PlanSourceQuery] = Field(min_length=1, max_length=30)
    stopping_rules: list[str] = Field(min_length=1, max_length=20)
    needs_input: list[str] = Field(default_factory=list, max_length=20)
    next_action: str = Field(min_length=5, max_length=2000)
    confidence_note: str = Field(min_length=5, max_length=2000)
    output_status: Literal["candidate"] = "candidate"


class PlanOut(APIModel):
    id: uuid.UUID
    case_id: uuid.UUID
    version: int
    status: str
    plan_json: dict[str, Any]
    provider: str
    model: str
    prompt_version: str
    input_tokens: int | None
    output_tokens: int | None
    created_at: datetime


class WorkflowCreate(BaseModel):
    budget_rubles: float | None = Field(default=None, ge=0)
    budget_pages: int | None = Field(default=None, ge=1)
    budget_researcher_minutes: int | None = Field(default=None, ge=1)


class WorkflowOut(APIModel):
    id: uuid.UUID
    case_id: uuid.UUID
    state: WorkflowState
    status: str
    budget_rubles: float | None
    budget_pages: int | None
    budget_researcher_minutes: int | None
    spent_rubles: float
    processed_pages: int
    researcher_minutes: int
    needs_input: list[dict[str, Any]]


class ClaimCreate(BaseModel):
    subject: str = Field(min_length=2, max_length=300)
    predicate: str = Field(min_length=2, max_length=160)
    value: str = Field(min_length=1, max_length=5000)
    source_locator: str | None = Field(default=None, max_length=3000)
    human_reading_id: uuid.UUID | None = None


class ClaimReview(BaseModel):
    decision: Literal["accepted", "rejected", "contested"]
    source_locator: str | None = Field(default=None, max_length=3000)


class ClaimOut(APIModel):
    id: uuid.UUID
    case_id: uuid.UUID
    subject: str
    predicate: str
    value: str
    status: ClaimStatus
    source_locator: str | None
    human_reading_id: uuid.UUID | None
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime


class HealthOut(BaseModel):
    ok: bool
    service: str
    version: str
