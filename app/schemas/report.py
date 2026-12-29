"""Reporting summary schemas."""

from datetime import date

from pydantic import BaseModel


class StatusBreakdown(BaseModel):
    status: str
    count: int
    total_amount_cents: int
    total_fee_cents: int


class LedgerSummary(BaseModel):
    total_deposits_cents: int
    total_withdrawals_cents: int
    total_invoice_payouts_cents: int
    total_refunds_cents: int
    total_fees_cents: int
    total_adjustments_cents: int


class ReportSummaryResponse(BaseModel):
    currency: str
    start_date: date | None
    end_date: date | None
    current_wallet_balance_cents: int
    total_invoices: int
    invoice_breakdown: list[StatusBreakdown]
    ledger_summary: LedgerSummary
