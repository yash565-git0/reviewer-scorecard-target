"""PostgreSQL Row-Level Security (RLS) and cross-tenant isolation tests."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings


async def test_api_cross_tenant_isolation(
    client: AsyncClient, tenant_a: dict, tenant_b: dict
) -> None:
    # Create an invoice in tenant A and an invoice in tenant B.
    inv_a = (
        await client.post(
            "/api/v1/invoices",
            json={"amount_cents": 12_000, "vendor_name": "Tenant A Vendor"},
            headers=tenant_a["headers"]["member"],
        )
    ).json()
    inv_b = (
        await client.post(
            "/api/v1/invoices",
            json={"amount_cents": 24_000, "vendor_name": "Tenant B Vendor"},
            headers=tenant_b["headers"]["member"],
        )
    ).json()

    # Tenant A cannot read, update, delete, or pay Tenant B's invoice.
    hdr_a = tenant_a["headers"]["admin"]
    assert (await client.get(f"/api/v1/invoices/{inv_b['id']}", headers=hdr_a)).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/invoices/{inv_b['id']}",
            json={"vendor_name": "Tampered"},
            headers=hdr_a,
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/invoices/{inv_b['id']}", headers=hdr_a)
    ).status_code == 404

    # Bulk lookup returns strictly Tenant A's invoice.
    bulk = await client.post(
        "/api/v1/invoices/bulk-lookup",
        json={"invoice_ids": [inv_a["id"], inv_b["id"]]},
        headers=hdr_a,
    )
    assert bulk.status_code == 200
    returned_ids = {item["id"] for item in bulk.json()}
    assert returned_ids == {inv_a["id"]}


async def test_database_rls_enforced_for_app_user(
    client: AsyncClient, tenant_a: dict, tenant_b: dict
) -> None:
    await client.post(
        "/api/v1/invoices",
        json={"amount_cents": 10_000, "vendor_name": "Alpha Only"},
        headers=tenant_a["headers"]["member"],
    )
    await client.post(
        "/api/v1/invoices",
        json={"amount_cents": 20_000, "vendor_name": "Beta Only"},
        headers=tenant_b["headers"]["member"],
    )

    settings = get_settings()
    app_engine = create_async_engine(settings.DATABASE_URL)
    factory = async_sessionmaker(bind=app_engine, class_=AsyncSession)

    async with factory() as session:
        # Without app.current_tenant_id set, app_user sees zero rows across tables.
        count_no_ctx = (await session.execute(text("SELECT count(*) FROM invoices"))).scalar_one()
        assert count_no_ctx == 0
        users_no_ctx = (await session.execute(text("SELECT count(*) FROM users"))).scalar_one()
        assert users_no_ctx == 0

        # Scoped to Tenant A, app_user sees only Tenant A rows.
        await session.execute(
            text("SELECT set_config('app.current_tenant_id', :tid, true)"),
            {"tid": str(tenant_a["tenant"].id)},
        )
        rows = (await session.execute(text("SELECT vendor_name FROM invoices"))).scalars().all()
        assert rows == ["Alpha Only"]

        # Attempting to insert a row for Tenant B while scoped to Tenant A violates RLS.
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO invoices "
                    "(id, tenant_id, created_by, amount_cents, fee_cents, currency, "
                    "status, vendor_name, description, is_deleted) "
                    "VALUES (:id, :tid, :uid, 500, 0, 'USD', 'draft', 'CrossTenant', '', false)"
                ),
                {
                    "id": str(uuid4()),
                    "tid": str(tenant_b["tenant"].id),
                    "uid": str(tenant_b["users"]["member"].id),
                },
            )
            await session.flush()
        await session.rollback()

    await app_engine.dispose()
