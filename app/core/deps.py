"""FastAPI dependencies for authentication, tenant context, and role enforcement."""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import UserRole
from app.core.exceptions import AuthenticationError, ForbiddenError
from app.core.security import decode_access_token
from app.db.models import User
from app.db.session import get_db, set_tenant_context

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Authenticate Bearer JWT, set RLS tenant context, and load active user."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthenticationError("Missing authentication credentials")

    payload = decode_access_token(credentials.credentials)
    user_id = UUID(str(payload["sub"]))
    tenant_id = UUID(str(payload["tenant_id"]))

    # Scope the current database transaction to the authenticated tenant before querying.
    await set_tenant_context(db, tenant_id)

    result = await db.execute(
        select(User).where(
            User.id == user_id,
            User.tenant_id == tenant_id,
        )
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise AuthenticationError("User account not found")
    if not user.is_active:
        raise ForbiddenError("User account is inactive")

    return user


def require_roles(*allowed_roles: UserRole | str) -> Callable[[User], User]:
    """Build a FastAPI dependency enforcing that the caller holds one of the allowed roles."""
    allowed = frozenset(
        role.value if isinstance(role, UserRole) else role for role in allowed_roles
    )

    def _checker(current_user: Annotated[User, Depends(get_current_user)]) -> User:
        if current_user.role not in allowed:
            raise ForbiddenError("You do not have permission to perform this action")
        return current_user

    return _checker


CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db)]
AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
AdminOrAuditor = Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))]
AdminOrMember = Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.MEMBER))]
