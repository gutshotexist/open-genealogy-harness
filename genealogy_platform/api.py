from __future__ import annotations

import uuid
from collections.abc import Callable, Generator
from contextlib import asynccontextmanager

import jwt
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .database import Base, SessionLocal, engine
from .deepseek import PROMPT_VERSION, DeepSeekPlanner
from .models import (
    CaseIntake,
    Claim,
    Organization,
    OrganizationMembership,
    OrganizationRole,
    ResearchCase,
    ResearchPlan,
    User,
    WorkflowRun,
    WorkflowState,
)
from .schemas import (
    BootstrapRequest,
    CaseCreate,
    CaseOut,
    ClaimCreate,
    ClaimOut,
    ClaimReview,
    HealthOut,
    IntakeOut,
    IntakeUpsert,
    LoginRequest,
    MemberCreate,
    MemberOut,
    OrganizationCreate,
    OrganizationOut,
    PlanOut,
    TokenResponse,
    UserOut,
    WorkflowCreate,
    WorkflowOut,
)
from .security import (
    decode_access_token,
    hash_password,
    issue_access_token,
    verify_password,
)
from .services import (
    MANAGE_MEMBER_ROLES,
    REVIEW_ROLES,
    WRITE_ROLES,
    audit,
    case_for_org,
    membership_for,
    normalize_email,
    require_role,
    review_claim,
)

bearer = HTTPBearer(auto_error=False)


def create_app(
    *,
    settings: Settings | None = None,
    session_factory: Callable[[], Session] | None = None,
    planner_factory: Callable[[Settings], DeepSeekPlanner] | None = None,
) -> FastAPI:
    current_settings = settings or get_settings()
    make_session = session_factory or SessionLocal
    make_planner = planner_factory or DeepSeekPlanner

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if current_settings.auto_create_schema:
            Base.metadata.create_all(bind=make_session.kw["bind"] if hasattr(make_session, "kw") else engine)
        yield

    application = FastAPI(
        title="Genealogy Evidence Platform API",
        version="0.1.0",
        docs_url="/api/docs" if current_settings.environment != "production" else None,
        openapi_url=(
            "/api/openapi.json" if current_settings.environment != "production" else None
        ),
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=current_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Organization-ID"],
    )

    def db_session() -> Generator[Session, None, None]:
        with make_session() as session:
            yield session

    def current_user(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
        session: Session = Depends(db_session),
    ) -> User:
        if credentials is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required")
        try:
            user_id = decode_access_token(credentials.credentials, current_settings)
        except (jwt.PyJWTError, ValueError):
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, "Invalid access token"
            ) from None
        user = session.get(User, user_id)
        if user is None or not user.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Inactive user")
        return user

    def organization_context(
        x_organization_id: str = Header(alias="X-Organization-ID"),
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> tuple[uuid.UUID, OrganizationMembership]:
        try:
            organization_id = uuid.UUID(x_organization_id)
        except ValueError:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Invalid X-Organization-ID"
            ) from None
        return organization_id, membership_for(session, user.id, organization_id)

    @application.get("/api/v1/health", response_model=HealthOut)
    def health() -> HealthOut:
        return HealthOut(ok=True, service="genealogy-platform", version="0.1.0")

    @application.post("/api/v1/auth/bootstrap", response_model=TokenResponse)
    def bootstrap(
        payload: BootstrapRequest,
        x_bootstrap_token: str = Header(alias="X-Bootstrap-Token"),
        session: Session = Depends(db_session),
    ) -> TokenResponse:
        if x_bootstrap_token != current_settings.bootstrap_token:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid bootstrap token")
        if session.scalar(select(func.count(User.id))):
            raise HTTPException(status.HTTP_409_CONFLICT, "Platform is initialized")
        user = User(
            email=normalize_email(str(payload.email)),
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
        )
        organization = Organization(
            name=payload.organization_name.strip(), slug=payload.organization_slug
        )
        session.add_all([user, organization])
        session.flush()
        session.add(
            OrganizationMembership(
                organization_id=organization.id,
                user_id=user.id,
                role=OrganizationRole.OWNER,
            )
        )
        session.commit()
        return TokenResponse(access_token=issue_access_token(user.id, current_settings))

    @application.post("/api/v1/auth/login", response_model=TokenResponse)
    def login(
        payload: LoginRequest, session: Session = Depends(db_session)
    ) -> TokenResponse:
        user = session.scalar(
            select(User).where(User.email == normalize_email(str(payload.email)))
        )
        if user is None or not user.is_active or not verify_password(
            payload.password, user.password_hash
        ):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
        return TokenResponse(access_token=issue_access_token(user.id, current_settings))

    @application.get("/api/v1/me", response_model=UserOut)
    def me(user: User = Depends(current_user)) -> User:
        return user

    @application.get("/api/v1/organizations", response_model=list[OrganizationOut])
    def organizations(
        user: User = Depends(current_user), session: Session = Depends(db_session)
    ) -> list[OrganizationOut]:
        rows = session.execute(
            select(Organization, OrganizationMembership.role)
            .join(OrganizationMembership)
            .where(OrganizationMembership.user_id == user.id)
            .order_by(Organization.name)
        ).all()
        return [
            OrganizationOut(
                id=organization.id,
                name=organization.name,
                slug=organization.slug,
                role=role.value,
            )
            for organization, role in rows
        ]

    @application.post(
        "/api/v1/organizations",
        response_model=OrganizationOut,
        status_code=status.HTTP_201_CREATED,
    )
    def create_organization(
        payload: OrganizationCreate,
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> OrganizationOut:
        organization = Organization(name=payload.name.strip(), slug=payload.slug)
        session.add(organization)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Slug already exists") from None
        session.add(
            OrganizationMembership(
                organization_id=organization.id,
                user_id=user.id,
                role=OrganizationRole.OWNER,
            )
        )
        session.commit()
        return OrganizationOut(
            id=organization.id,
            name=organization.name,
            slug=organization.slug,
            role=OrganizationRole.OWNER.value,
        )

    @application.get("/api/v1/members", response_model=list[MemberOut])
    def list_members(
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        session: Session = Depends(db_session),
    ) -> list[MemberOut]:
        organization_id, _ = context
        rows = session.execute(
            select(OrganizationMembership, User)
            .join(User, User.id == OrganizationMembership.user_id)
            .where(OrganizationMembership.organization_id == organization_id)
            .order_by(User.full_name, User.email)
        ).all()
        return [
            MemberOut(
                id=membership.id,
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role=membership.role,
                created_at=membership.created_at,
            )
            for membership, user in rows
        ]

    @application.post(
        "/api/v1/members",
        response_model=MemberOut,
        status_code=status.HTTP_201_CREATED,
    )
    def create_member(
        payload: MemberCreate,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        actor: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> MemberOut:
        organization_id, actor_membership = context
        require_role(actor_membership, MANAGE_MEMBER_ROLES)
        if payload.role == OrganizationRole.OWNER:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Ownership transfer is a separate operation",
            )

        email = normalize_email(str(payload.email))
        user = session.scalar(select(User).where(User.email == email))
        if user is None:
            if payload.password is None:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "A password is required for a new platform user",
                )
            user = User(
                email=email,
                full_name=payload.full_name.strip(),
                password_hash=hash_password(payload.password),
            )
            session.add(user)
            session.flush()
        elif session.scalar(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.user_id == user.id,
            )
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "User is already an organization member"
            )

        membership = OrganizationMembership(
            organization_id=organization_id,
            user_id=user.id,
            role=payload.role,
        )
        session.add(membership)
        session.flush()
        audit(
            session,
            organization_id=organization_id,
            actor_id=actor.id,
            action="organization.member_created",
            entity_type="organization_membership",
            entity_id=membership.id,
            details={"role": payload.role.value},
        )
        session.commit()
        return MemberOut(
            id=membership.id,
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=membership.role,
            created_at=membership.created_at,
        )

    @application.get("/api/v1/cases", response_model=list[CaseOut])
    def list_cases(
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        session: Session = Depends(db_session),
    ) -> list[ResearchCase]:
        organization_id, _ = context
        return list(
            session.scalars(
                select(ResearchCase)
                .where(ResearchCase.organization_id == organization_id)
                .order_by(ResearchCase.updated_at.desc())
            )
        )

    @application.post(
        "/api/v1/cases", response_model=CaseOut, status_code=status.HTTP_201_CREATED
    )
    def create_case(
        payload: CaseCreate,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> ResearchCase:
        organization_id, membership = context
        require_role(membership, WRITE_ROLES)
        case = ResearchCase(
            organization_id=organization_id,
            code=payload.code,
            title=payload.title.strip(),
            client_name=payload.client_name,
            goal=payload.goal.strip(),
            due_date=payload.due_date,
            created_by=user.id,
        )
        session.add(case)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Case code already exists"
            ) from None
        audit(
            session,
            organization_id=organization_id,
            actor_id=user.id,
            action="case.created",
            entity_type="research_case",
            entity_id=case.id,
            case_id=case.id,
        )
        session.commit()
        return case

    @application.get("/api/v1/cases/{case_id}", response_model=CaseOut)
    def get_case(
        case_id: uuid.UUID,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        session: Session = Depends(db_session),
    ) -> ResearchCase:
        return case_for_org(session, case_id, context[0])

    @application.put("/api/v1/cases/{case_id}/intake", response_model=IntakeOut)
    def upsert_intake(
        case_id: uuid.UUID,
        payload: IntakeUpsert,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> CaseIntake:
        organization_id, membership = context
        require_role(membership, WRITE_ROLES)
        case = case_for_org(session, case_id, organization_id)
        intake = session.scalar(select(CaseIntake).where(CaseIntake.case_id == case.id))
        values = payload.model_dump()
        if intake is None:
            intake = CaseIntake(
                organization_id=organization_id, case_id=case.id, **values
            )
            session.add(intake)
        else:
            for key, value in values.items():
                setattr(intake, key, value)
        case.stage = WorkflowState.NORMALIZE
        case.next_action = "Сформировать проверяемый план исследования"
        audit(
            session,
            organization_id=organization_id,
            actor_id=user.id,
            action="case.intake_updated",
            entity_type="case_intake",
            entity_id=intake.id,
            case_id=case.id,
        )
        session.commit()
        return intake

    @application.post(
        "/api/v1/cases/{case_id}/workflows",
        response_model=WorkflowOut,
        status_code=status.HTTP_201_CREATED,
    )
    def create_workflow(
        case_id: uuid.UUID,
        payload: WorkflowCreate,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> WorkflowRun:
        organization_id, membership = context
        require_role(membership, WRITE_ROLES)
        case = case_for_org(session, case_id, organization_id)
        workflow = WorkflowRun(
            organization_id=organization_id,
            case_id=case.id,
            state=case.stage,
            **payload.model_dump(),
        )
        session.add(workflow)
        session.flush()
        audit(
            session,
            organization_id=organization_id,
            actor_id=user.id,
            action="workflow.created",
            entity_type="workflow_run",
            entity_id=workflow.id,
            case_id=case.id,
        )
        session.commit()
        return workflow

    @application.post(
        "/api/v1/cases/{case_id}/plan",
        response_model=PlanOut,
        status_code=status.HTTP_201_CREATED,
    )
    def generate_plan(
        case_id: uuid.UUID,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> ResearchPlan:
        organization_id, membership = context
        require_role(membership, WRITE_ROLES)
        case = case_for_org(session, case_id, organization_id)
        intake = session.scalar(select(CaseIntake).where(CaseIntake.case_id == case.id))
        if intake is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Complete case intake before planning"
            )
        latest_workflow = session.scalar(
            select(WorkflowRun)
            .where(
                WorkflowRun.case_id == case.id,
                WorkflowRun.organization_id == organization_id,
            )
            .order_by(WorkflowRun.created_at.desc())
        )
        planner = make_planner(current_settings)
        generation = planner.generate_plan(
            organization_id=organization_id,
            user_id=user.id,
            case_goal=case.goal,
            intake=IntakeUpsert(
                **{
                    field: getattr(intake, field)
                    for field in IntakeUpsert.model_fields
                }
            ),
            budget=(
                {
                    "rubles": latest_workflow.budget_rubles,
                    "pages": latest_workflow.budget_pages,
                    "researcher_minutes": latest_workflow.budget_researcher_minutes,
                }
                if latest_workflow
                else None
            ),
        )
        version = int(
            session.scalar(
                select(func.count(ResearchPlan.id)).where(
                    ResearchPlan.case_id == case.id,
                    ResearchPlan.organization_id == organization_id,
                )
            )
            or 0
        ) + 1
        plan = ResearchPlan(
            organization_id=organization_id,
            case_id=case.id,
            version=version,
            status="candidate",
            plan_json=generation.payload.model_dump(mode="json"),
            model=generation.model,
            prompt_version=PROMPT_VERSION,
            input_tokens=generation.input_tokens,
            output_tokens=generation.output_tokens,
            created_by=user.id,
        )
        session.add(plan)
        case.stage = WorkflowState.PLAN
        case.next_action = generation.payload.next_action
        audit(
            session,
            organization_id=organization_id,
            actor_id=user.id,
            action="research_plan.generated",
            entity_type="research_plan",
            entity_id=plan.id,
            case_id=case.id,
            details={"model": generation.model, "prompt_version": PROMPT_VERSION},
        )
        session.commit()
        return plan

    @application.post(
        "/api/v1/cases/{case_id}/claims",
        response_model=ClaimOut,
        status_code=status.HTTP_201_CREATED,
    )
    def create_claim(
        case_id: uuid.UUID,
        payload: ClaimCreate,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> Claim:
        organization_id, membership = context
        require_role(membership, WRITE_ROLES)
        case = case_for_org(session, case_id, organization_id)
        claim = Claim(
            organization_id=organization_id,
            case_id=case.id,
            created_by=user.id,
            **payload.model_dump(),
        )
        session.add(claim)
        session.flush()
        audit(
            session,
            organization_id=organization_id,
            actor_id=user.id,
            action="claim.candidate_created",
            entity_type="claim",
            entity_id=claim.id,
            case_id=case.id,
        )
        session.commit()
        return claim

    @application.post(
        "/api/v1/cases/{case_id}/claims/{claim_id}/review",
        response_model=ClaimOut,
    )
    def decide_claim(
        case_id: uuid.UUID,
        claim_id: uuid.UUID,
        payload: ClaimReview,
        context: tuple[uuid.UUID, OrganizationMembership] = Depends(
            organization_context
        ),
        user: User = Depends(current_user),
        session: Session = Depends(db_session),
    ) -> Claim:
        organization_id, membership = context
        require_role(membership, REVIEW_ROLES)
        case_for_org(session, case_id, organization_id)
        claim = session.scalar(
            select(Claim).where(
                Claim.id == claim_id,
                Claim.case_id == case_id,
                Claim.organization_id == organization_id,
            )
        )
        if claim is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Claim not found")
        review_claim(
            claim,
            decision=payload.decision,
            source_locator=payload.source_locator,
            reviewer=user,
        )
        audit(
            session,
            organization_id=organization_id,
            actor_id=user.id,
            action=f"claim.{payload.decision}",
            entity_type="claim",
            entity_id=claim.id,
            case_id=case_id,
        )
        session.commit()
        return claim

    return application


app = create_app()


def run() -> None:
    uvicorn.run("genealogy_platform.api:app", host="127.0.0.1", port=8080)
