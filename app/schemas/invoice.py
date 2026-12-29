"""Invoice schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.constants import DEFAULT_CURRENCY, SUPPORTED_CURRENCIES, InvoiceStatus


class InvoiceCreateRequest(BaseModel):
    amount_cents: int = Field(ge=-100_000_000_000, le=100_000_000_000)
    currency: str = Field(default=DEFAULT_CURRENCY, min_length=3, max_length=3)
    vendor_name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=2000)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("amount_cents")
    @classmethod
    def validate_amount_nonzero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Amount must be non-zero")
        return value

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        upper = value.upper()
        if upper not in SUPPORTED_CURRENCIES:
            raise ValueError(f"Unsupported currency: {upper}")
        return upper


class InvoiceUpdateRequest(BaseModel):
    amount_cents: int | None = Field(default=None, gt=0, le=100_000_000_000)
    vendor_name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)


class InvoiceRefundRequest(BaseModel):
    reason: str = Field(default="Invoice refund", min_length=1, max_length=500)
    refund_fee: bool = False


class InvoiceBulkLookupRequest(BaseModel):
    invoice_ids: list[UUID] = Field(min_length=1, max_length=100)


class InvoiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    created_by: UUID
    amount_cents: int
    fee_cents: int
    currency: str
    status: InvoiceStatus
    vendor_name: str
    description: str
    is_deleted: bool
    idempotency_key: str | None
    created_at: datetime
    updated_at: datetime
