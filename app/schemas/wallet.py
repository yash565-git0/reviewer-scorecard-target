"""Wallet operation schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.constants import DEFAULT_CURRENCY, SUPPORTED_CURRENCIES


class WalletResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    balance_cents: int
    currency: str
    updated_at: datetime


class WalletTransferRequest(BaseModel):
    amount_cents: int = Field(gt=0, le=100_000_000_000)
    currency: str = Field(default=DEFAULT_CURRENCY, min_length=3, max_length=3)
    description: str = Field(default="", max_length=500)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        upper = value.upper()
        if upper not in SUPPORTED_CURRENCIES:
            raise ValueError(f"Unsupported currency: {upper}")
        return upper


class WalletAdjustRequest(BaseModel):
    delta_cents: int = Field(ne=0, ge=-100_000_000_000, le=100_000_000_000)
    currency: str = Field(default=DEFAULT_CURRENCY, min_length=3, max_length=3)
    reason: str = Field(min_length=3, max_length=500)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        upper = value.upper()
        if upper not in SUPPORTED_CURRENCIES:
            raise ValueError(f"Unsupported currency: {upper}")
        return upper


class WalletOperationResponse(BaseModel):
    wallet: WalletResponse
    ledger_entry_id: UUID
    idempotent_replay: bool = False
