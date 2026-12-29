"""Audit log recording, querying, and safe export service."""

import csv
import io
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
AUDIT_CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "tenant_id",
    "actor_id",
    "action",
    "resource_type",
    "resource_id",
    "details",
    "created_at",
)


def _safe_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes in exported CSV text cells."""
    text_val = "" if value is None else str(value)
    if text_val.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{text_val}"
    return text_val


async def record_audit_log(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    action: str,
    resource_type: str,
    resource_id: UUID | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """Append an immutable audit log record inside the active transaction."""
    entry = AuditLog(
        tenant_id=tenant_id,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details or {},
    )
    db.add(entry)
    await db.flush()
    return entry


async def list_audit_logs(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    action: str | None = None,
    resource_type: str | None = None,
    resource_id: UUID | None = None,
    actor_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AuditLog], int]:
    """Query tenant-scoped audit logs with optional filters and pagination."""
    conditions = [AuditLog.tenant_id == tenant_id]
    if action:
        conditions.append(AuditLog.action == action)
    if resource_type:
        conditions.append(AuditLog.resource_type == resource_type)
    if resource_id is not None:
        conditions.append(AuditLog.resource_id == resource_id)
    if actor_id is not None:
        conditions.append(AuditLog.actor_id == actor_id)

    count_stmt = select(func.count()).select_from(AuditLog).where(*conditions)
    total = int((await db.execute(count_stmt)).scalar_one())

    stmt = (
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = list((await db.execute(stmt)).scalars().all())
    return items, total


def _format_audit_csv_row(entry: AuditLog) -> list[str]:
    """Format a single audit log record into formula-safe CSV cells."""
    return [
        _safe_csv_cell(entry.id),
        _safe_csv_cell(entry.tenant_id),
        _safe_csv_cell(entry.actor_id),
        _safe_csv_cell(entry.action),
        _safe_csv_cell(entry.resource_type),
        _safe_csv_cell(entry.resource_id or ""),
        _safe_csv_cell(entry.details),
        _safe_csv_cell(entry.created_at.isoformat()),
    ]


def render_audit_logs_csv(entries: list[AuditLog]) -> str:
    """Serialize audit log records into a formula-safe CSV string."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(AUDIT_CSV_COLUMNS)
    for entry in entries:
        writer.writerow(_format_audit_csv_row(entry))
    return output.getvalue()
