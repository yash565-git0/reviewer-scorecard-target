"""Tenant invoice and wallet summary reporting service."""

from datetime import UTC, date, datetime, time
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_CURRENCY, SUPPORTED_CURRENCIES, LedgerEntryType
from app.core.exceptions import BadRequestError
from app.db.models import Invoice, LedgerEntry, Wallet
from app.schemas.report import LedgerSummary, ReportSummaryResponse, StatusBreakdown

_CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "CAD": "CA$",
}


def format_summary_currency_cents(amount_cents: int, currency: str = DEFAULT_CURRENCY) -> str:
    """Format integer minor currency units into a display string without floats."""
    curr = currency.upper()
    if curr not in SUPPORTED_CURRENCIES:
        raise BadRequestError(f"Unsupported currency: {curr}")
    sign = "-" if amount_cents < 0 else ""
    major, minor = divmod(abs(amount_cents), 100)
    symbol = _CURRENCY_SYMBOLS[curr]
    return f"{sign}{symbol}{major:,}.{minor:02d}"


async def get_summary_report(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    currency: str = DEFAULT_CURRENCY,
    start_date: date | None = None,
    end_date: date | None = None,
) -> ReportSummaryResponse:
    """Aggregate invoice and ledger totals for a tenant over an optional date range."""
    curr = currency.upper()
    start_dt = datetime.combine(start_date, time.min, tzinfo=UTC) if start_date else None
    end_dt = datetime.combine(end_date, time.max, tzinfo=UTC) if end_date else None

    wallet_balance = (
        await db.execute(
            select(Wallet.balance_cents).where(
                Wallet.tenant_id == tenant_id,
                Wallet.currency == curr,
            )
        )
    ).scalar_one_or_none()

    inv_conditions = [
        Invoice.tenant_id == tenant_id,
        Invoice.currency == curr,
        Invoice.is_deleted.is_(False),
    ]
    if start_dt is not None:
        inv_conditions.append(Invoice.created_at >= start_dt)
    if end_dt is not None:
        inv_conditions.append(Invoice.created_at <= end_dt)

    inv_rows = (
        await db.execute(
            select(
                Invoice.status,
                func.count(Invoice.id),
                func.coalesce(func.sum(Invoice.amount_cents), 0),
                func.coalesce(func.sum(Invoice.fee_cents), 0),
            )
            .where(*inv_conditions)
            .group_by(Invoice.status)
            .order_by(Invoice.status.asc())
        )
    ).all()

    breakdown = [
        StatusBreakdown(
            status=str(row[0]),
            count=int(row[1]),
            total_amount_cents=int(row[2]),
            total_fee_cents=int(row[3]),
        )
        for row in inv_rows
    ]
    total_invoices = sum(item.count for item in breakdown)

    ledger_conditions = [
        LedgerEntry.tenant_id == tenant_id,
        Wallet.currency == curr,
    ]
    if start_dt is not None:
        ledger_conditions.append(LedgerEntry.created_at >= start_dt)
    if end_dt is not None:
        ledger_conditions.append(LedgerEntry.created_at <= end_dt)

    ledger_rows = (
        await db.execute(
            select(
                LedgerEntry.entry_type,
                func.coalesce(func.sum(LedgerEntry.delta_cents), 0),
            )
            .join(Wallet, LedgerEntry.wallet_id == Wallet.id)
            .where(*ledger_conditions)
            .group_by(LedgerEntry.entry_type)
        )
    ).all()

    totals_by_type = {str(row[0]): int(row[1]) for row in ledger_rows}

    return ReportSummaryResponse(
        currency=curr,
        start_date=start_date,
        end_date=end_date,
        current_wallet_balance_cents=int(wallet_balance or 0),
        total_invoices=total_invoices,
        invoice_breakdown=breakdown,
        ledger_summary=LedgerSummary(
            total_deposits_cents=totals_by_type.get(LedgerEntryType.DEPOSIT.value, 0),
            total_withdrawals_cents=totals_by_type.get(LedgerEntryType.WITHDRAWAL.value, 0),
            total_invoice_payouts_cents=totals_by_type.get(LedgerEntryType.INVOICE_PAYOUT.value, 0),
            total_refunds_cents=totals_by_type.get(LedgerEntryType.REFUND.value, 0),
            total_fees_cents=totals_by_type.get(LedgerEntryType.FEE.value, 0),
            total_adjustments_cents=totals_by_type.get(LedgerEntryType.ADJUSTMENT.value, 0),
        ),
    )
