"""Wallet balance query and admin mutation endpoints."""

from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.constants import DEFAULT_CURRENCY
from app.core.deps import AdminUser, CurrentUser, DbSession
from app.schemas.wallet import (
    WalletAdjustRequest,
    WalletOperationResponse,
    WalletResponse,
    WalletTransferRequest,
)
from app.services import wallet_service

router = APIRouter(prefix="/api/v1/wallets", tags=["wallets"])


@router.get("/current", response_model=WalletResponse)
async def get_current_wallet(
    current_user: CurrentUser,
    currency: str = Query(default=DEFAULT_CURRENCY, min_length=3, max_length=3),
    tenant_id: UUID | None = Query(default=None),
) -> WalletResponse:
    """Return the wallet for the requested workspace and currency."""
    effective_tenant_id = tenant_id if tenant_id is not None else current_user.tenant_id
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as read_session:
            wallet = await wallet_service.get_wallet(
                read_session,
                tenant_id=effective_tenant_id,
                currency=currency,
            )
            return WalletResponse.model_validate(wallet)
    finally:
        await engine.dispose()


@router.post("/deposit", response_model=WalletOperationResponse)
async def deposit_funds(
    payload: WalletTransferRequest,
    current_user: AdminUser,
    db: DbSession,
) -> WalletOperationResponse:
    """Deposit funds into the tenant wallet (admin only)."""
    wallet, entry, replay = await wallet_service.deposit(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        amount_cents=payload.amount_cents,
        currency=payload.currency,
        description=payload.description,
        idempotency_key=payload.idempotency_key,
    )
    return WalletOperationResponse(
        wallet=WalletResponse.model_validate(wallet),
        ledger_entry_id=entry.id,
        idempotent_replay=replay,
    )


@router.post("/withdraw", response_model=WalletOperationResponse)
async def withdraw_funds(
    payload: WalletTransferRequest,
    current_user: AdminUser,
    db: DbSession,
) -> WalletOperationResponse:
    """Withdraw funds from the tenant wallet (admin only)."""
    wallet, entry, replay = await wallet_service.withdraw(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        amount_cents=payload.amount_cents,
        currency=payload.currency,
        description=payload.description,
        idempotency_key=payload.idempotency_key,
    )
    return WalletOperationResponse(
        wallet=WalletResponse.model_validate(wallet),
        ledger_entry_id=entry.id,
        idempotent_replay=replay,
    )


@router.post("/adjust", response_model=WalletOperationResponse)
async def adjust_wallet_balance(
    payload: WalletAdjustRequest,
    current_user: AdminUser,
    db: DbSession,
) -> WalletOperationResponse:
    """Apply a signed manual adjustment to the tenant wallet (admin only)."""
    wallet, entry, replay = await wallet_service.adjust_balance(
        db,
        tenant_id=current_user.tenant_id,
        actor_id=current_user.id,
        delta_cents=payload.delta_cents,
        reason=payload.reason,
        currency=payload.currency,
        idempotency_key=payload.idempotency_key,
    )
    return WalletOperationResponse(
        wallet=WalletResponse.model_validate(wallet),
        ledger_entry_id=entry.id,
        idempotent_replay=replay,
    )
