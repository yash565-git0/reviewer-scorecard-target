"""Atomic wallet balance mutations using PostgreSQL row-level locking."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.constants import DEFAULT_CURRENCY, LedgerEntryType
from app.core.exceptions import (
    BadRequestError,
    InsufficientFundsError,
    NotFoundError,
)
from app.db.models import LedgerEntry, Wallet
from app.services.audit_service import record_audit_log


async def get_wallet(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    currency: str = DEFAULT_CURRENCY,
) -> Wallet:
    """Fetch a tenant wallet by currency."""
    result = await db.execute(
        select(Wallet).where(
            Wallet.tenant_id == tenant_id,
            Wallet.currency == currency.upper(),
        )
    )
    wallet = result.scalar_one_or_none()
    if wallet is None:
        raise NotFoundError(f"Wallet not found for currency {currency.upper()}")
    return wallet


async def lock_wallet(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    currency: str = DEFAULT_CURRENCY,
) -> Wallet:
    """Acquire a SELECT ... FOR UPDATE row lock on the tenant wallet."""
    result = await db.execute(
        select(Wallet)
        .where(
            Wallet.tenant_id == tenant_id,
            Wallet.currency == currency.upper(),
        )
        .with_for_update()
    )
    wallet = result.scalar_one_or_none()
    if wallet is None:
        raise NotFoundError(f"Wallet not found for currency {currency.upper()}")
    return wallet


async def _find_ledger_entry_by_idempotency_key(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    idempotency_key: str,
) -> LedgerEntry | None:
    result = await db.execute(
        select(LedgerEntry).where(
            LedgerEntry.tenant_id == tenant_id,
            LedgerEntry.idempotency_key == idempotency_key,
        )
    )
    return result.scalar_one_or_none()


async def deposit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    amount_cents: int,
    currency: str = DEFAULT_CURRENCY,
    description: str = "",
    idempotency_key: str | None = None,
) -> tuple[Wallet, LedgerEntry, bool]:
    """Atomically credit funds to a tenant wallet."""
    if amount_cents <= 0:
        raise BadRequestError("Deposit amount must be positive")

    wallet = await lock_wallet(db, tenant_id=tenant_id, currency=currency)

    if idempotency_key is not None:
        existing = await _find_ledger_entry_by_idempotency_key(
            db, tenant_id=tenant_id, idempotency_key=idempotency_key
        )
        if existing is not None:
            return wallet, existing, True

    wallet.balance_cents += amount_cents
    entry = LedgerEntry(
        tenant_id=tenant_id,
        wallet_id=wallet.id,
        delta_cents=amount_cents,
        entry_type=LedgerEntryType.DEPOSIT.value,
        description=description or "Wallet deposit",
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="wallet.deposit",
        resource_type="wallet",
        resource_id=wallet.id,
        details={
            "amount_cents": amount_cents,
            "currency": wallet.currency,
            "ledger_entry_id": str(entry.id),
            "balance_after_cents": wallet.balance_cents,
        },
    )
    await db.refresh(wallet)
    await db.refresh(entry)
    return wallet, entry, False


async def withdraw(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    amount_cents: int,
    currency: str = DEFAULT_CURRENCY,
    description: str = "",
    idempotency_key: str | None = None,
) -> tuple[Wallet, LedgerEntry, bool]:
    """Atomically debit funds from a tenant wallet after row-locked balance verification."""
    if amount_cents <= 0:
        raise BadRequestError("Withdrawal amount must be positive")

    wallet = await lock_wallet(db, tenant_id=tenant_id, currency=currency)

    if idempotency_key is not None:
        existing = await _find_ledger_entry_by_idempotency_key(
            db, tenant_id=tenant_id, idempotency_key=idempotency_key
        )
        if existing is not None:
            return wallet, existing, True

    if wallet.balance_cents < amount_cents:
        raise InsufficientFundsError("Insufficient wallet balance for withdrawal")

    wallet.balance_cents -= amount_cents
    entry = LedgerEntry(
        tenant_id=tenant_id,
        wallet_id=wallet.id,
        delta_cents=-amount_cents,
        entry_type=LedgerEntryType.WITHDRAWAL.value,
        description=description or "Wallet withdrawal",
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="wallet.withdrawal",
        resource_type="wallet",
        resource_id=wallet.id,
        details={
            "amount_cents": amount_cents,
            "currency": wallet.currency,
            "ledger_entry_id": str(entry.id),
            "balance_after_cents": wallet.balance_cents,
        },
    )
    await db.refresh(wallet)
    await db.refresh(entry)
    return wallet, entry, False


async def adjust_balance(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    delta_cents: int,
    reason: str,
    currency: str = DEFAULT_CURRENCY,
    idempotency_key: str | None = None,
) -> tuple[Wallet, LedgerEntry, bool]:
    """Apply a signed manual adjustment to a tenant wallet under row lock."""
    if delta_cents == 0:
        raise BadRequestError("Adjustment delta must be non-zero")

    wallet = await lock_wallet(db, tenant_id=tenant_id, currency=currency)

    if idempotency_key is not None:
        existing = await _find_ledger_entry_by_idempotency_key(
            db, tenant_id=tenant_id, idempotency_key=idempotency_key
        )
        if existing is not None:
            return wallet, existing, True

    new_balance = wallet.balance_cents + delta_cents
    if new_balance < 0:
        raise InsufficientFundsError("Adjustment would result in a negative wallet balance")

    wallet.balance_cents = new_balance
    entry = LedgerEntry(
        tenant_id=tenant_id,
        wallet_id=wallet.id,
        delta_cents=delta_cents,
        entry_type=LedgerEntryType.ADJUSTMENT.value,
        description=reason,
        idempotency_key=idempotency_key,
    )
    db.add(entry)
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action="wallet.adjustment",
        resource_type="wallet",
        resource_id=wallet.id,
        details={
            "delta_cents": delta_cents,
            "currency": wallet.currency,
            "reason": reason,
            "ledger_entry_id": str(entry.id),
            "balance_after_cents": wallet.balance_cents,
        },
    )
    await db.refresh(wallet)
    await db.refresh(entry)
    return wallet, entry, False


async def list_ledger_entries(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    wallet_id: UUID | None = None,
    entry_type: str | None = None,
    invoice_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[LedgerEntry], int]:
    """Query ledger entries with optional filters and pagination."""
    if wallet_id is not None:
        conditions = [LedgerEntry.wallet_id == wallet_id]
        if entry_type is not None:
            conditions.append(LedgerEntry.entry_type == entry_type)
        if invoice_id is not None:
            conditions.append(LedgerEntry.invoice_id == invoice_id)

        settings = get_settings()
        engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )
        try:
            async with session_factory() as read_session:
                total = int(
                    (
                        await read_session.execute(
                            select(func.count()).select_from(LedgerEntry).where(*conditions)
                        )
                    ).scalar_one()
                )
                stmt = (
                    select(LedgerEntry)
                    .where(*conditions)
                    .order_by(LedgerEntry.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
                items = list((await read_session.execute(stmt)).scalars().all())
                return items, total
        finally:
            await engine.dispose()

    conditions = [LedgerEntry.tenant_id == tenant_id]
    if entry_type is not None:
        conditions.append(LedgerEntry.entry_type == entry_type)
    if invoice_id is not None:
        conditions.append(LedgerEntry.invoice_id == invoice_id)

    total = int(
        (
            await db.execute(select(func.count()).select_from(LedgerEntry).where(*conditions))
        ).scalar_one()
    )
    stmt = (
        select(LedgerEntry)
        .where(*conditions)
        .order_by(LedgerEntry.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = list((await db.execute(stmt)).scalars().all())
    return items, total
