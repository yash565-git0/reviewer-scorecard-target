"""Idempotent CLI script to populate LedgerFlow API with sample tenants and records."""

import asyncio
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.constants import InvoiceStatus, LedgerEntryType, TenantPlan, UserRole
from app.core.security import hash_password
from app.db.models import AuditLog, Invoice, LedgerEntry, Tenant, User, Wallet
from app.services.fee_service import calculate_fee_for_plan

DEFAULT_DEMO_PASSWORD = "Password123!"


def _stable_id(key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"ledgerflow:{key}")


TENANT_SPECS = [
    {
        "key": "acme",
        "name": "Acme Corp",
        "plan": TenantPlan.PRO.value,
        "initial_deposit_cents": 500_000,
        "users": [
            ("admin", "admin@acme.example", UserRole.ADMIN.value),
            ("member", "member@acme.example", UserRole.MEMBER.value),
            ("auditor", "auditor@acme.example", UserRole.AUDITOR.value),
        ],
        "invoices": [
            (
                "inv-1",
                15_000,
                InvoiceStatus.DRAFT.value,
                "CloudHost LLC",
                "Monthly staging servers",
            ),
            ("inv-2", 45_000, InvoiceStatus.SUBMITTED.value, "DesignCo", "Brand assets package"),
            ("inv-3", 120_000, InvoiceStatus.APPROVED.value, "SecOps Partners", "Quarterly audit"),
            ("inv-4", 25_000, InvoiceStatus.PAID.value, "FastShip Inc", "Hardware shipping"),
            ("inv-5", 8_000, InvoiceStatus.VOID.value, "Legacy Print", "Duplicate print order"),
        ],
    },
    {
        "key": "globex",
        "name": "Globex Inc",
        "plan": TenantPlan.ENTERPRISE.value,
        "initial_deposit_cents": 800_000,
        "users": [
            ("admin", "admin@globex.example", UserRole.ADMIN.value),
            ("member", "member@globex.example", UserRole.MEMBER.value),
            ("auditor", "auditor@globex.example", UserRole.AUDITOR.value),
        ],
        "invoices": [
            ("inv-1", 32_000, InvoiceStatus.DRAFT.value, "DataPipe IO", "ETL connector license"),
            ("inv-2", 95_000, InvoiceStatus.SUBMITTED.value, "OfficeHub", "Ergonomic furniture"),
            ("inv-3", 210_000, InvoiceStatus.APPROVED.value, "Apex Legal", "Contract review"),
            ("inv-4", 150_000, InvoiceStatus.PAID.value, "ScaleDB Cloud", "Annual DB reservation"),
            ("inv-5", 12_500, InvoiceStatus.VOID.value, "OldVendor Co", "Cancelled subscription"),
        ],
    },
]


async def _populate_tenant(session: AsyncSession, spec: dict) -> None:
    tenant_key = spec["key"]
    tenant_id = _stable_id(f"tenant:{tenant_key}")

    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        tenant = Tenant(id=tenant_id, name=spec["name"], plan=spec["plan"])
        session.add(tenant)
        await session.flush()

    user_ids: dict[str, UUID] = {}
    for role_key, email, role in spec["users"]:
        user_id = _stable_id(f"user:{tenant_key}:{role_key}")
        user_ids[role_key] = user_id
        existing_user = (
            await session.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()
        if existing_user is None:
            session.add(
                User(
                    id=user_id,
                    tenant_id=tenant_id,
                    email=email,
                    hashed_password=hash_password(DEFAULT_DEMO_PASSWORD),
                    role=role,
                    is_active=True,
                )
            )
    await session.flush()

    wallet_id = _stable_id(f"wallet:{tenant_key}:USD")
    wallet = await session.get(Wallet, wallet_id)
    if wallet is None:
        wallet = Wallet(
            id=wallet_id,
            tenant_id=tenant_id,
            balance_cents=0,
            currency="USD",
        )
        session.add(wallet)
        await session.flush()

    deposit_key = f"sample-deposit:{tenant_key}"
    existing_deposit = (
        await session.execute(
            select(LedgerEntry).where(
                LedgerEntry.tenant_id == tenant_id,
                LedgerEntry.idempotency_key == deposit_key,
            )
        )
    ).scalar_one_or_none()
    if existing_deposit is None:
        deposit_amount = int(spec["initial_deposit_cents"])
        wallet.balance_cents += deposit_amount
        session.add(
            LedgerEntry(
                id=_stable_id(f"ledger:{tenant_key}:deposit"),
                tenant_id=tenant_id,
                wallet_id=wallet_id,
                delta_cents=deposit_amount,
                entry_type=LedgerEntryType.DEPOSIT.value,
                description=f"Initial funding for {spec['name']}",
                idempotency_key=deposit_key,
            )
        )
        session.add(
            AuditLog(
                id=_stable_id(f"audit:{tenant_key}:deposit"),
                tenant_id=tenant_id,
                actor_id=user_ids["admin"],
                action="wallet.deposit",
                resource_type="wallet",
                resource_id=wallet_id,
                details={"amount_cents": deposit_amount, "currency": "USD"},
            )
        )
        await session.flush()

    for inv_key, amount_cents, inv_status, vendor_name, description in spec["invoices"]:
        invoice_id = _stable_id(f"invoice:{tenant_key}:{inv_key}")
        invoice = await session.get(Invoice, invoice_id)
        fee_cents = calculate_fee_for_plan(amount_cents, spec["plan"])

        if invoice is None:
            invoice = Invoice(
                id=invoice_id,
                tenant_id=tenant_id,
                created_by=user_ids["member"],
                amount_cents=amount_cents,
                fee_cents=fee_cents,
                currency="USD",
                status=inv_status,
                vendor_name=vendor_name,
                description=description,
                idempotency_key=f"sample-{tenant_key}-{inv_key}",
            )
            session.add(invoice)
            session.add(
                AuditLog(
                    id=_stable_id(f"audit:{tenant_key}:{inv_key}:created"),
                    tenant_id=tenant_id,
                    actor_id=user_ids["member"],
                    action="invoice.created",
                    resource_type="invoice",
                    resource_id=invoice_id,
                    details={
                        "amount_cents": amount_cents,
                        "fee_cents": fee_cents,
                        "status": inv_status,
                        "vendor_name": vendor_name,
                    },
                )
            )
            await session.flush()

        if inv_status == InvoiceStatus.PAID.value:
            payout_key = f"invoice-payout:{invoice_id}"
            existing_payout = (
                await session.execute(
                    select(LedgerEntry).where(
                        LedgerEntry.tenant_id == tenant_id,
                        LedgerEntry.idempotency_key == payout_key,
                    )
                )
            ).scalar_one_or_none()
            if existing_payout is None:
                wallet.balance_cents -= amount_cents + fee_cents
                session.add(
                    LedgerEntry(
                        id=_stable_id(f"ledger:{tenant_key}:{inv_key}:payout"),
                        tenant_id=tenant_id,
                        wallet_id=wallet_id,
                        invoice_id=invoice_id,
                        delta_cents=-amount_cents,
                        entry_type=LedgerEntryType.INVOICE_PAYOUT.value,
                        description=f"Payout for invoice {invoice_id} ({vendor_name})",
                        idempotency_key=payout_key,
                    )
                )
                if fee_cents > 0:
                    session.add(
                        LedgerEntry(
                            id=_stable_id(f"ledger:{tenant_key}:{inv_key}:fee"),
                            tenant_id=tenant_id,
                            wallet_id=wallet_id,
                            invoice_id=invoice_id,
                            delta_cents=-fee_cents,
                            entry_type=LedgerEntryType.FEE.value,
                            description=f"Processing fee for invoice {invoice_id}",
                            idempotency_key=f"invoice-fee:{invoice_id}",
                        )
                    )
                session.add(
                    AuditLog(
                        id=_stable_id(f"audit:{tenant_key}:{inv_key}:paid"),
                        tenant_id=tenant_id,
                        actor_id=user_ids["admin"],
                        action="invoice.paid",
                        resource_type="invoice",
                        resource_id=invoice_id,
                        details={
                            "amount_cents": amount_cents,
                            "fee_cents": fee_cents,
                            "wallet_id": str(wallet_id),
                        },
                    )
                )
                await session.flush()


async def populate_sample_data() -> None:
    """Populate initial sample tenants, users, wallets, invoices, ledger, and audit logs."""
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, pool_pre_ping=True)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as session, session.begin():
        for spec in TENANT_SPECS:
            await _populate_tenant(session, spec)

    await engine.dispose()
    print("Sample data loaded successfully.")


if __name__ == "__main__":
    asyncio.run(populate_sample_data())
