"""Tenant user directory and role management endpoints."""

from uuid import UUID

from fastapi import APIRouter, Query

from app.core.deps import AdminOrAuditor, AdminUser, DbSession
from app.schemas.common import Page
from app.schemas.user import UserResponse, UserUpdateRequest
from app.services import user_service

router = APIRouter(prefix="/api/v1/users", tags=["users"])


@router.get("", response_model=Page[UserResponse])
async def list_users(
    current_user: AdminOrAuditor,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[UserResponse]:
    """List all users belonging to the authenticated tenant."""
    items, total = await user_service.list_users(
        db,
        tenant_id=current_user.tenant_id,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[UserResponse.model_validate(u) for u in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.patch("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: UUID,
    payload: UserUpdateRequest,
    current_user: AdminUser,
    db: DbSession,
) -> UserResponse:
    """Update a user's role or active status within the current tenant."""
    updated = await user_service.update_user(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        user_id=user_id,
        role=payload.role,
        is_active=payload.is_active,
    )
    return UserResponse.model_validate(updated)
