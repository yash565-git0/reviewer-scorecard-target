"""Ledger entry schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.constants import LedgerEntryType


class LedgerEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    wallet_id: UUID
    invoice_id: UUID | None
    delta_cents: int
    entry_type: LedgerEntryType
    description: str
    idempotency_key: str | None
    created_at: datetime
