"""Ledger entry query endpoints."""

from uuid import UUID

from fastapi import APIRouter, Query

from app.core.constants import LedgerEntryType
from app.core.deps import CurrentUser, DbSession
from app.schemas.common import Page
from app.schemas.ledger import LedgerEntryResponse
from app.services import wallet_service

router = APIRouter(prefix="/api/v1/ledger", tags=["ledger"])


@router.get("", response_model=Page[LedgerEntryResponse])
async def list_ledger_entries(
    current_user: CurrentUser,
    db: DbSession,
    wallet_id: UUID | None = Query(default=None),
    entry_type: LedgerEntryType | None = Query(default=None),
    invoice_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[LedgerEntryResponse]:
    """List immutable ledger entries for the authenticated tenant."""
    items, total = await wallet_service.list_ledger_entries(
        db,
        tenant_id=current_user.tenant_id,
        wallet_id=wallet_id,
        entry_type=entry_type.value if entry_type else None,
        invoice_id=invoice_id,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[LedgerEntryResponse.model_validate(entry) for entry in items],
        total=total,
        limit=limit,
        offset=offset,
    )
