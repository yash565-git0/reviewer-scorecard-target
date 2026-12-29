"""Authentication endpoints for tenant registration, login, and profile inspection."""

from uuid import uuid4

from fastapi import APIRouter, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.constants import DEFAULT_CURRENCY, UserRole
from app.core.deps import CurrentUser, DbSession
from app.core.exceptions import AuthenticationError, ConflictError, ForbiddenError
from app.core.security import create_access_token, hash_password, verify_password
from app.db.models import Tenant, User, Wallet
from app.db.session import set_tenant_context
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
    TenantSummary,
    TokenResponse,
    UserSummary,
)
from app.services.audit_service import record_audit_log

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, db: DbSession) -> RegisterResponse:
    """Register a new tenant with an initial admin user and default USD wallet."""
    normalized_email = payload.email.strip().lower()
    tenant_id = uuid4()

    # Bind the new tenant ID so PostgreSQL RLS WITH CHECK policies validate inserts.
    await set_tenant_context(db, tenant_id)

    tenant = Tenant(
        id=tenant_id,
        name=payload.tenant_name.strip(),
        plan=payload.plan.value,
    )
    user = User(
        tenant_id=tenant_id,
        email=normalized_email,
        hashed_password=hash_password(payload.password),
        role=UserRole.ADMIN.value,
        is_active=True,
    )
    wallet = Wallet(
        tenant_id=tenant_id,
        balance_cents=0,
        currency=DEFAULT_CURRENCY,
    )

    try:
        db.add(tenant)
        await db.flush()
        db.add(user)
        db.add(wallet)
        await db.flush()
    except IntegrityError as exc:
        raise ConflictError("An account with this email already exists") from exc

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=user.id,
        action="tenant.registered",
        resource_type="tenant",
        resource_id=tenant_id,
        details={"plan": tenant.plan, "admin_email": normalized_email},
    )
    await db.refresh(tenant)
    await db.refresh(user)

    token = create_access_token(
        user_id=user.id,
        tenant_id=tenant.id,
        role=user.role,
    )
    return RegisterResponse(
        access_token=token,
        user=UserSummary.model_validate(user),
        tenant=TenantSummary.model_validate(tenant),
    )


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: DbSession) -> TokenResponse:
    """Authenticate an existing user by email and password and issue an HS256 JWT."""
    normalized_email = payload.email.strip().lower()

    row = (
        (
            await db.execute(
                text(
                    "SELECT id, tenant_id, email, hashed_password, role, is_active, created_at "
                    "FROM auth_lookup_user(:email)"
                ),
                {"email": normalized_email},
            )
        )
        .mappings()
        .one_or_none()
    )

    if row is None or not verify_password(payload.password, row["hashed_password"]):
        raise AuthenticationError("Invalid email or password")

    if not row["is_active"]:
        raise ForbiddenError("User account is inactive")

    user_summary = UserSummary(
        id=row["id"],
        tenant_id=row["tenant_id"],
        email=row["email"],
        role=UserRole(row["role"]),
        is_active=row["is_active"],
        created_at=row["created_at"],
    )
    token = create_access_token(
        user_id=user_summary.id,
        tenant_id=user_summary.tenant_id,
        role=user_summary.role.value,
    )
    return TokenResponse(access_token=token, user=user_summary)


@router.get("/me", response_model=UserSummary)
async def get_me(current_user: CurrentUser) -> UserSummary:
    """Return the authenticated user's profile."""
    return UserSummary.model_validate(current_user)
