"""Domain constants and enums for LedgerFlow API."""

from enum import StrEnum


class TenantPlan(StrEnum):
    FREE = "free"
    PRO = "pro"
    ENTERPRISE = "enterprise"


class UserRole(StrEnum):
    ADMIN = "admin"
    MEMBER = "member"
    AUDITOR = "auditor"


class InvoiceStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    PAID = "paid"
    VOID = "void"


class LedgerEntryType(StrEnum):
    DEPOSIT = "deposit"
    WITHDRAWAL = "withdrawal"
    INVOICE_PAYOUT = "invoice_payout"
    REFUND = "refund"
    FEE = "fee"
    ADJUSTMENT = "adjustment"


# Invoices at or above this amount ($1,000.00) are flagged for executive review in audit logs.
APPROVAL_THRESHOLD_CENTS: int = 100_000

# Processing fee rates in basis points (100 bps = 1.00%).
DEFAULT_PROCESSING_FEE_BPS: int = 250
PLAN_FEE_BPS: dict[str, int] = {
    TenantPlan.FREE.value: 250,
    TenantPlan.PRO.value: 150,
    TenantPlan.ENTERPRISE.value: 75,
}

SUPPORTED_CURRENCIES: frozenset[str] = frozenset({"USD", "EUR", "GBP", "CAD"})
DEFAULT_CURRENCY: str = "USD"

# Valid invoice state transitions (refunds are recorded via ledger entry on paid invoices).
VALID_INVOICE_TRANSITIONS: dict[InvoiceStatus, frozenset[InvoiceStatus]] = {
    InvoiceStatus.DRAFT: frozenset({InvoiceStatus.SUBMITTED, InvoiceStatus.VOID}),
    InvoiceStatus.SUBMITTED: frozenset({InvoiceStatus.APPROVED, InvoiceStatus.VOID}),
    InvoiceStatus.APPROVED: frozenset({InvoiceStatus.PAID, InvoiceStatus.VOID}),
    InvoiceStatus.PAID: frozenset(),
    InvoiceStatus.VOID: frozenset(),
}

# Explicit allowlist for sorting invoice list queries.
INVOICE_SORT_FIELDS: tuple[str, ...] = (
    "created_at",
    "updated_at",
    "amount_cents",
    "status",
    "vendor_name",
)

# Row-Level Security transaction setting name.
RLS_TENANT_SETTING: str = "app.current_tenant_id"
