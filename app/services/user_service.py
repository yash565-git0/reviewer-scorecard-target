"""Tenant user listing and role management service."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import UserRole
from app.core.exceptions import ConflictError, NotFoundError
from app.db.models import User
from app.services.audit_service import record_audit_log


async def list_users(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[User], int]:
    """List users belonging to the authenticated tenant."""
    conditions = [User.tenant_id == tenant_id]
    total = int(
        (await db.execute(select(func.count()).select_from(User).where(*conditions))).scalar_one()
    )
    stmt = (
        select(User).where(*conditions).order_by(User.created_at.asc()).limit(limit).offset(offset)
    )
    items = list((await db.execute(stmt)).scalars().all())
    return items, total


async def update_user(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    user_id: UUID,
    role: UserRole | None = None,
    is_active: bool | None = None,
) -> User:
    """Update a tenant user's role or active status while protecting the last active admin."""
    result = await db.execute(
        select(User).where(User.id == user_id, User.tenant_id == tenant_id).with_for_update()
    )
    target = result.scalar_one_or_none()
    if target is None:
        raise NotFoundError("User not found")

    new_role = role.value if role is not None else target.role
    new_active = is_active if is_active is not None else target.is_active

    demoting_or_deactivating_admin = (
        target.role == UserRole.ADMIN.value
        and target.is_active
        and (new_role != UserRole.ADMIN.value or not new_active)
    )
    if demoting_or_deactivating_admin:
        active_admin_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(User)
                    .where(
                        User.tenant_id == tenant_id,
                        User.role == UserRole.ADMIN.value,
                        User.is_active.is_(True),
                    )
                )
            ).scalar_one()
        )
        if active_admin_count <= 1:
            raise ConflictError("Cannot remove or deactivate the last active admin in the tenant")

    previous = {"role": target.role, "is_active": target.is_active}
    target.role = new_role
    target.is_active = new_active
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="user.updated",
        resource_type="user",
        resource_id=target.id,
        details={
            "previous": previous,
            "current": {"role": target.role, "is_active": target.is_active},
        },
    )
    await db.refresh(target)
    return target
