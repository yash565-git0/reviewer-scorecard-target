"""Audit log query and export endpoints."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.deps import AdminOrAuditor, DbSession
from app.schemas.audit import AuditLogResponse
from app.schemas.common import Page
from app.services import audit_service

router = APIRouter(prefix="/api/v1/audit-logs", tags=["audit"])


@router.get("/export", response_model=None)
async def export_audit_logs(
    tenant_id: UUID = Query(...),
    export_format: Literal["csv", "json"] = Query(default="csv", alias="format"),
    action: str | None = Query(default=None, max_length=100),
    resource_type: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=500, ge=1, le=5000),
) -> PlainTextResponse | JSONResponse:
    """Export tenant audit logs as CSV or JSON."""
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as read_session:
            items, _ = await audit_service.list_audit_logs(
                read_session,
                tenant_id=tenant_id,
                action=action,
                resource_type=resource_type,
                limit=limit,
                offset=0,
            )
            if export_format == "json":
                payload = [
                    AuditLogResponse.model_validate(item).model_dump(mode="json") for item in items
                ]
                return JSONResponse(
                    content=payload,
                    headers={
                        "Content-Disposition": 'attachment; filename="audit-logs.json"',
                        "X-Content-Type-Options": "nosniff",
                    },
                )

            csv_body = audit_service.render_audit_logs_csv(items)
            return PlainTextResponse(
                content=csv_body,
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": 'attachment; filename="audit-logs.csv"',
                    "X-Content-Type-Options": "nosniff",
                },
            )
    finally:
        await engine.dispose()


@router.get("", response_model=Page[AuditLogResponse])
async def list_audit_logs(
    current_user: AdminOrAuditor,
    db: DbSession,
    action: str | None = Query(default=None, max_length=100),
    resource_type: str | None = Query(default=None, max_length=64),
    resource_id: UUID | None = Query(default=None),
    actor_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[AuditLogResponse]:
    """List tenant audit logs with optional filters (admin or auditor only)."""
    items, total = await audit_service.list_audit_logs(
        db,
        tenant_id=current_user.tenant_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        actor_id=actor_id,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[AuditLogResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
