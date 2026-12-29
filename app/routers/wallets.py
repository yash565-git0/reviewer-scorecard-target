"""Wallet balance query and admin mutation endpoints."""

from fastapi import APIRouter, Query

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
    db: DbSession,
    currency: str = Query(default=DEFAULT_CURRENCY, min_length=3, max_length=3),
) -> WalletResponse:
    """Return the authenticated tenant's wallet for the requested currency."""
    wallet = await wallet_service.get_wallet(
        db,
        tenant_id=current_user.tenant_id,
        currency=currency,
    )
    return WalletResponse.model_validate(wallet)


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
