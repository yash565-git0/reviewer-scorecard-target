"""Invoice lifecycle, safe search/sort, payout, and refund service."""

from uuid import UUID

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.constants import (
    APPROVAL_THRESHOLD_CENTS,
    VALID_INVOICE_TRANSITIONS,
    InvoiceStatus,
    LedgerEntryType,
)
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    InsufficientFundsError,
    NotFoundError,
)
from app.db.models import Invoice, LedgerEntry, Tenant
from app.services.audit_service import record_audit_log
from app.services.fee_service import calculate_fee_for_plan
from app.services.wallet_service import lock_wallet

# Explicit allowlist mapping API sort names to SQLAlchemy column objects.
_SORT_COLUMNS = {
    "created_at": Invoice.created_at,
    "updated_at": Invoice.updated_at,
    "amount_cents": Invoice.amount_cents,
    "status": Invoice.status,
    "vendor_name": Invoice.vendor_name,
}


def _escape_like_pattern(raw: str) -> str:
    """Escape LIKE/ILIKE wildcard characters so searches match literal substrings."""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _assert_transition_allowed(current_status: str, target_status: InvoiceStatus) -> None:
    current_enum = InvoiceStatus(current_status)
    if target_status not in VALID_INVOICE_TRANSITIONS[current_enum]:
        raise ConflictError(
            f"Invalid invoice status transition: {current_enum.value} -> {target_status.value}"
        )


async def _get_tenant_plan(db: AsyncSession, tenant_id: UUID) -> str:
    result = await db.execute(select(Tenant.plan).where(Tenant.id == tenant_id))
    plan = result.scalar_one_or_none()
    if plan is None:
        raise NotFoundError("Tenant not found")
    return plan


async def _fetch_invoice_by_id(invoice_id: UUID) -> Invoice | None:
    """Open a shared read session to fetch a non-deleted invoice by primary key."""
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as read_session:
            stmt = select(Invoice).where(
                Invoice.id == invoice_id,
                Invoice.is_deleted.is_(False),
            )
            return (await read_session.execute(stmt)).scalar_one_or_none()
    finally:
        await engine.dispose()


async def get_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    invoice_id: UUID,
    for_update: bool = False,
) -> Invoice:
    """Retrieve a non-deleted invoice by ID."""
    if not for_update:
        invoice = await _fetch_invoice_by_id(invoice_id)
        if invoice is None:
            raise NotFoundError("Invoice not found")
        return invoice

    stmt = (
        select(Invoice)
        .where(
            Invoice.id == invoice_id,
            Invoice.tenant_id == tenant_id,
            Invoice.is_deleted.is_(False),
        )
        .with_for_update()
    )
    invoice = (await db.execute(stmt)).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")
    return invoice


async def list_invoices(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    status: str | None = None,
    vendor_name: str | None = None,
    q: str | None = None,
    min_amount_cents: int | None = None,
    max_amount_cents: int | None = None,
    currency: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Invoice], int]:
    """List tenant invoices using parameterized filters and allowlisted sorting."""
    if sort_by not in _SORT_COLUMNS:
        raise BadRequestError(f"Unsupported sort_by field: {sort_by}")
    if sort_order not in ("asc", "desc"):
        raise BadRequestError("sort_order must be 'asc' or 'desc'")

    conditions = [
        Invoice.tenant_id == tenant_id,
        Invoice.is_deleted.is_(False),
    ]
    if status is not None:
        conditions.append(Invoice.status == status)
    if vendor_name is not None:
        escaped_vendor = _escape_like_pattern(vendor_name.strip())
        conditions.append(Invoice.vendor_name.ilike(f"%{escaped_vendor}%", escape="\\"))
    if q is not None and q.strip():
        escaped_q = _escape_like_pattern(q.strip())
        pattern = f"%{escaped_q}%"
        conditions.append(
            or_(
                Invoice.vendor_name.ilike(pattern, escape="\\"),
                Invoice.description.ilike(pattern, escape="\\"),
            )
        )
    if min_amount_cents is not None:
        conditions.append(Invoice.amount_cents >= min_amount_cents)
    if max_amount_cents is not None:
        conditions.append(Invoice.amount_cents <= max_amount_cents)
    if currency is not None:
        conditions.append(Invoice.currency == currency.upper())

    total = int(
        (
            await db.execute(select(func.count()).select_from(Invoice).where(*conditions))
        ).scalar_one()
    )

    sort_col = _SORT_COLUMNS[sort_by]
    order_clause = asc(sort_col) if sort_order == "asc" else desc(sort_col)

    stmt = (
        select(Invoice)
        .where(*conditions)
        .order_by(order_clause, Invoice.id.asc())
        .limit(limit)
        .offset(offset)
    )
    items = list((await db.execute(stmt)).scalars().all())
    return items, total


async def bulk_lookup_invoices(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    invoice_ids: list[UUID],
) -> list[Invoice]:
    """Fetch multiple non-deleted invoices strictly scoped to the caller's tenant."""
    if not invoice_ids:
        return []
    stmt = select(Invoice).where(
        Invoice.tenant_id == tenant_id,
        Invoice.is_deleted.is_(False),
        Invoice.id.in_(invoice_ids),
    )
    return list((await db.execute(stmt)).scalars().all())


async def create_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    amount_cents: int,
    currency: str,
    vendor_name: str,
    description: str = "",
    idempotency_key: str | None = None,
) -> Invoice:
    """Create a draft invoice with plan-based processing fee and optional idempotency."""
    if idempotency_key is not None:
        existing = (
            await db.execute(
                select(Invoice).where(
                    Invoice.tenant_id == tenant_id,
                    Invoice.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    plan = await _get_tenant_plan(db, tenant_id)
    fee_cents = calculate_fee_for_plan(amount_cents, plan)

    invoice = Invoice(
        tenant_id=tenant_id,
        created_by=actor_id,
        amount_cents=amount_cents,
        fee_cents=fee_cents,
        currency=currency.upper(),
        status=InvoiceStatus.DRAFT.value,
        vendor_name=vendor_name.strip(),
        description=description,
        idempotency_key=idempotency_key,
    )

    try:
        async with db.begin_nested():
            db.add(invoice)
            await db.flush()
    except IntegrityError:
        if idempotency_key is not None:
            existing = (
                await db.execute(
                    select(Invoice).where(
                        Invoice.tenant_id == tenant_id,
                        Invoice.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing
        raise

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.created",
        resource_type="invoice",
        resource_id=invoice.id,
        details={
            "amount_cents": invoice.amount_cents,
            "fee_cents": invoice.fee_cents,
            "currency": invoice.currency,
            "vendor_name": invoice.vendor_name,
            "requires_executive_review": invoice.amount_cents >= APPROVAL_THRESHOLD_CENTS,
        },
    )
    await db.refresh(invoice)
    return invoice


async def update_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    invoice_id: UUID,
    amount_cents: int | None = None,
    vendor_name: str | None = None,
    description: str | None = None,
) -> Invoice:
    """Edit fields on a draft invoice."""
    invoice = await get_invoice(db, tenant_id=tenant_id, invoice_id=invoice_id, for_update=True)
    if invoice.status != InvoiceStatus.DRAFT.value:
        raise ConflictError("Only draft invoices can be edited")

    if amount_cents is not None:
        plan = await _get_tenant_plan(db, tenant_id)
        invoice.amount_cents = amount_cents
        invoice.fee_cents = calculate_fee_for_plan(amount_cents, plan)
    if vendor_name is not None:
        invoice.vendor_name = vendor_name.strip()
    if description is not None:
        invoice.description = description

    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.updated",
        resource_type="invoice",
        resource_id=invoice.id,
        details={
            "amount_cents": invoice.amount_cents,
            "fee_cents": invoice.fee_cents,
            "vendor_name": invoice.vendor_name,
        },
    )
    await db.refresh(invoice)
    return invoice


async def soft_delete_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    invoice_id: UUID,
) -> None:
    """Soft-delete a non-paid invoice."""
    invoice = await get_invoice(db, tenant_id=tenant_id, invoice_id=invoice_id, for_update=True)
    if invoice.status == InvoiceStatus.PAID.value:
        raise ConflictError("Paid invoices cannot be deleted")

    invoice.is_deleted = True
    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.deleted",
        resource_type="invoice",
        resource_id=invoice.id,
        details={"previous_status": invoice.status},
    )


async def submit_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    invoice_id: UUID,
) -> Invoice:
    """Transition a draft invoice to submitted status."""
    invoice = await get_invoice(db, tenant_id=tenant_id, invoice_id=invoice_id, for_update=True)
    _assert_transition_allowed(invoice.status, InvoiceStatus.SUBMITTED)

    invoice.status = InvoiceStatus.SUBMITTED.value
    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.submitted",
        resource_type="invoice",
        resource_id=invoice.id,
        details={
            "amount_cents": invoice.amount_cents,
            "requires_executive_review": invoice.amount_cents >= APPROVAL_THRESHOLD_CENTS,
        },
    )
    await db.refresh(invoice)
    return invoice


async def approve_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    invoice_id: UUID,
) -> Invoice:
    """Transition a submitted invoice to approved status (admin action)."""
    invoice = await get_invoice(db, tenant_id=tenant_id, invoice_id=invoice_id, for_update=True)
    _assert_transition_allowed(invoice.status, InvoiceStatus.APPROVED)

    invoice.status = InvoiceStatus.APPROVED.value
    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.approved",
        resource_type="invoice",
        resource_id=invoice.id,
        details={
            "amount_cents": invoice.amount_cents,
            "fee_cents": invoice.fee_cents,
            "requires_executive_review": invoice.amount_cents >= APPROVAL_THRESHOLD_CENTS,
        },
    )
    await db.refresh(invoice)
    return invoice


async def void_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    invoice_id: UUID,
) -> Invoice:
    """Transition a draft, submitted, or approved invoice to void status."""
    invoice = await get_invoice(db, tenant_id=tenant_id, invoice_id=invoice_id, for_update=True)
    _assert_transition_allowed(invoice.status, InvoiceStatus.VOID)

    previous_status = invoice.status
    invoice.status = InvoiceStatus.VOID.value
    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.voided",
        resource_type="invoice",
        resource_id=invoice.id,
        details={"previous_status": previous_status},
    )
    await db.refresh(invoice)
    return invoice


async def pay_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    invoice_id: UUID,
) -> Invoice:
    """Atomically pay an approved invoice using consistent lock order (invoice, then wallet)."""
    invoice = await get_invoice(db, tenant_id=tenant_id, invoice_id=invoice_id, for_update=True)
    if invoice.status == InvoiceStatus.PAID.value:
        raise ConflictError("Invoice has already been paid")
    _assert_transition_allowed(invoice.status, InvoiceStatus.PAID)

    wallet = await lock_wallet(db, tenant_id=tenant_id, currency=invoice.currency)
    total_debit = invoice.amount_cents + invoice.fee_cents
    if wallet.balance_cents < total_debit:
        raise InsufficientFundsError("Insufficient wallet balance to pay invoice and fee")

    wallet.balance_cents -= total_debit
    invoice.status = InvoiceStatus.PAID.value

    payout_entry = LedgerEntry(
        tenant_id=tenant_id,
        wallet_id=wallet.id,
        invoice_id=invoice.id,
        delta_cents=-invoice.amount_cents,
        entry_type=LedgerEntryType.INVOICE_PAYOUT.value,
        description=f"Payout for invoice {invoice.id} ({invoice.vendor_name})",
        idempotency_key=f"invoice-payout:{invoice.id}",
    )
    db.add(payout_entry)

    if invoice.fee_cents > 0:
        fee_entry = LedgerEntry(
            tenant_id=tenant_id,
            wallet_id=wallet.id,
            invoice_id=invoice.id,
            delta_cents=-invoice.fee_cents,
            entry_type=LedgerEntryType.FEE.value,
            description=f"Processing fee for invoice {invoice.id}",
            idempotency_key=f"invoice-fee:{invoice.id}",
        )
        db.add(fee_entry)

    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.paid",
        resource_type="invoice",
        resource_id=invoice.id,
        details={
            "amount_cents": invoice.amount_cents,
            "fee_cents": invoice.fee_cents,
            "total_debit_cents": total_debit,
            "wallet_id": str(wallet.id),
            "balance_after_cents": wallet.balance_cents,
        },
    )
    await db.refresh(invoice)
    return invoice


async def refund_invoice(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    invoice_id: UUID,
    reason: str = "Invoice refund",
    refund_fee: bool = False,
) -> Invoice:
    """Refund a paid invoice exactly once by crediting the tenant wallet."""
    invoice = await get_invoice(db, tenant_id=tenant_id, invoice_id=invoice_id, for_update=True)
    if invoice.status != InvoiceStatus.PAID.value:
        raise ConflictError("Only paid invoices can be refunded")

    refund_key = f"invoice-refund:{invoice.id}"
    existing_refund = (
        await db.execute(
            select(LedgerEntry).where(
                LedgerEntry.tenant_id == tenant_id,
                LedgerEntry.idempotency_key == refund_key,
            )
        )
    ).scalar_one_or_none()
    if existing_refund is not None:
        raise ConflictError("Invoice has already been refunded")

    wallet = await lock_wallet(db, tenant_id=tenant_id, currency=invoice.currency)
    refund_amount = invoice.amount_cents + (invoice.fee_cents if refund_fee else 0)
    wallet.balance_cents += refund_amount

    refund_entry = LedgerEntry(
        tenant_id=tenant_id,
        wallet_id=wallet.id,
        invoice_id=invoice.id,
        delta_cents=refund_amount,
        entry_type=LedgerEntryType.REFUND.value,
        description=reason,
        idempotency_key=refund_key,
    )
    db.add(refund_entry)
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="invoice.refunded",
        resource_type="invoice",
        resource_id=invoice.id,
        details={
            "refund_amount_cents": refund_amount,
            "refund_fee": refund_fee,
            "reason": reason,
            "wallet_id": str(wallet.id),
            "balance_after_cents": wallet.balance_cents,
        },
    )
    await db.refresh(invoice)
    return invoice
