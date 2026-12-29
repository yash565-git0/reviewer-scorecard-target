"""Shared async pytest fixtures backed by PostgreSQL 16 with RLS enabled."""

from collections.abc import AsyncGenerator
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app


@pytest.fixture(autouse=True)
async def clean_database() -> AsyncGenerator[None, None]:
    """Reset all tables between tests using the database owner connection."""
    settings = get_settings()
    admin_engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    async with admin_engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE audit_logs, ledger_entries, invoices, wallets, users, tenants "
                "RESTART IDENTITY CASCADE;"
            )
        )
    await admin_engine.dispose()
    yield
    await dispose_engine()


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Yield an async HTTPX client wired directly to the FastAPI ASGI app."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client


@pytest.fixture
async def admin_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide an owner-level session for test fixture setup and DB assertions."""
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def create_tenant_with_users(
    session: AsyncSession,
    *,
    name: str,
    plan: str = "pro",
    wallet_balance_cents: int = 500_000,
    password: str = "Password123!",
    email_domain: str = "example.com",
) -> dict:
    """Insert a tenant, USD wallet, and admin/member/auditor users with JWT headers."""
    tenant = Tenant(name=name, plan=plan)
    session.add(tenant)
    await session.flush()

    wallet = Wallet(tenant_id=tenant.id, balance_cents=wallet_balance_cents, currency="USD")
    session.add(wallet)

    hashed = hash_password(password)
    users: dict[str, User] = {}
    headers: dict[str, dict[str, str]] = {}

    for role in (UserRole.ADMIN, UserRole.MEMBER, UserRole.AUDITOR):
        user = User(
            tenant_id=tenant.id,
            email=f"{role.value}@{email_domain}",
            hashed_password=hashed,
            role=role.value,
            is_active=True,
        )
        session.add(user)
        await session.flush()
        token = create_access_token(
            user_id=user.id,
            tenant_id=tenant.id,
            role=user.role,
        )
        users[role.value] = user
        headers[role.value] = {"Authorization": f"Bearer {token}"}

    await session.commit()
    return {
        "tenant": tenant,
        "wallet": wallet,
        "users": users,
        "headers": headers,
        "password": password,
    }


def make_expired_token(user_id: UUID, tenant_id: UUID, role: str = "admin") -> str:
    """Build an already-expired HS256 JWT for authentication negative tests."""
    from datetime import timedelta

    return create_access_token(
        user_id=user_id,
        tenant_id=tenant_id,
        role=role,
        expires_delta=timedelta(minutes=-5),
    )


@pytest.fixture
async def tenant_a(admin_session: AsyncSession) -> dict:
    return await create_tenant_with_users(
        admin_session,
        name="Alpha Corp",
        plan="pro",
        wallet_balance_cents=500_000,
        email_domain="alpha.example",
    )


@pytest.fixture
async def tenant_b(admin_session: AsyncSession) -> dict:
    return await create_tenant_with_users(
        admin_session,
        name="Beta LLC",
        plan="enterprise",
        wallet_balance_cents=300_000,
        email_domain="beta.example",
    )
