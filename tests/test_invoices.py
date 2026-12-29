"""Invoice lifecycle, RBAC, payout/refund, safe search/sort, and reporting tests."""

from httpx import AsyncClient

from app.services.fee_service import calculate_fee_cents, convert_currency_cents


async def test_fee_service_helpers() -> None:
    # 10,000 cents at 150 bps (1.5%) = 150 cents
    assert calculate_fee_cents(10_000, 150) == 150
    # Half-up rounding check: 100 cents * 250 bps = 2.5 -> 3 cents
    assert calculate_fee_cents(100, 250) == 3
    assert convert_currency_cents(10_000, "USD", "USD") == 10_000
    assert convert_currency_cents(10_000, "EUR", "USD") == 10_850


async def test_invoice_state_machine_payout_and_refund(client: AsyncClient, tenant_a: dict) -> None:
    admin_hdr = tenant_a["headers"]["admin"]
    member_hdr = tenant_a["headers"]["member"]
    auditor_hdr = tenant_a["headers"]["auditor"]

    # Auditor cannot create invoices.
    assert (
        await client.post(
            "/api/v1/invoices",
            json={"amount_cents": 10_000, "vendor_name": "Acme"},
            headers=auditor_hdr,
        )
    ).status_code == 403

    # Member creates draft invoice (tenant_a is pro plan -> 150 bps fee).
    created = await client.post(
        "/api/v1/invoices",
        json={
            "amount_cents": 100_000,
            "vendor_name": "Cloud Vendor",
            "description": "Annual hosting",
            "idempotency_key": "inv-idem-1",
        },
        headers=member_hdr,
    )
    assert created.status_code == 201
    inv = created.json()
    inv_id = inv["id"]
    assert inv["status"] == "draft"
    assert inv["fee_cents"] == 1_500

    # Idempotent replay returns same invoice.
    replay = await client.post(
        "/api/v1/invoices",
        json={
            "amount_cents": 100_000,
            "vendor_name": "Cloud Vendor",
            "idempotency_key": "inv-idem-1",
        },
        headers=member_hdr,
    )
    assert replay.json()["id"] == inv_id

    # Cannot pay or approve a draft directly.
    assert (
        await client.post(f"/api/v1/invoices/{inv_id}/pay", headers=admin_hdr)
    ).status_code == 409
    assert (
        await client.post(f"/api/v1/invoices/{inv_id}/approve", headers=admin_hdr)
    ).status_code == 409

    # Submit draft invoice.
    submitted = await client.post(f"/api/v1/invoices/{inv_id}/submit", headers=member_hdr)
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "submitted"

    # Member cannot approve or pay.
    assert (
        await client.post(f"/api/v1/invoices/{inv_id}/approve", headers=member_hdr)
    ).status_code == 403
    assert (
        await client.post(f"/api/v1/invoices/{inv_id}/pay", headers=member_hdr)
    ).status_code == 403

    # Cannot pay submitted invoice before approval.
    assert (
        await client.post(f"/api/v1/invoices/{inv_id}/pay", headers=admin_hdr)
    ).status_code == 409

    # Approve and pay invoice.
    approved = await client.post(f"/api/v1/invoices/{inv_id}/approve", headers=admin_hdr)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    paid = await client.post(f"/api/v1/invoices/{inv_id}/pay", headers=admin_hdr)
    assert paid.status_code == 200
    assert paid.json()["status"] == "paid"

    # Wallet balance reduced by amount + fee (500_000 - 101_500 = 398_500).
    wallet = await client.get("/api/v1/wallets/current", headers=admin_hdr)
    assert wallet.json()["balance_cents"] == 398_500

    # Double-pay, void, and delete of paid invoice are rejected.
    assert (
        await client.post(f"/api/v1/invoices/{inv_id}/pay", headers=admin_hdr)
    ).status_code == 409
    assert (
        await client.post(f"/api/v1/invoices/{inv_id}/void", headers=admin_hdr)
    ).status_code == 409
    assert (await client.delete(f"/api/v1/invoices/{inv_id}", headers=admin_hdr)).status_code == 409

    # Refund paid invoice once; duplicate refund fails.
    refunded = await client.post(
        f"/api/v1/invoices/{inv_id}/refund",
        json={"reason": "Service cancelled", "refund_fee": True},
        headers=admin_hdr,
    )
    assert refunded.status_code == 200
    wallet_after_refund = await client.get("/api/v1/wallets/current", headers=admin_hdr)
    assert wallet_after_refund.json()["balance_cents"] == 500_000

    dup_refund = await client.post(
        f"/api/v1/invoices/{inv_id}/refund",
        json={"reason": "Duplicate"},
        headers=admin_hdr,
    )
    assert dup_refund.status_code == 409

    # Summary report and audit CSV export work cleanly.
    report = await client.get("/api/v1/reports/summary", headers=auditor_hdr)
    assert report.status_code == 200
    assert report.json()["total_invoices"] == 1
    assert report.json()["current_wallet_balance_cents"] == 500_000

    csv_export = await client.get("/api/v1/audit-logs/export?format=csv", headers=auditor_hdr)
    assert csv_export.status_code == 200
    assert "text/csv" in csv_export.headers["content-type"]
    assert "invoice.paid" in csv_export.text


async def test_soft_delete_and_safe_search_sort(client: AsyncClient, tenant_a: dict) -> None:
    member_hdr = tenant_a["headers"]["member"]
    admin_hdr = tenant_a["headers"]["admin"]

    inv1 = (
        await client.post(
            "/api/v1/invoices",
            json={"amount_cents": 5_000, "vendor_name": "Alpha 100% Real"},
            headers=member_hdr,
        )
    ).json()
    inv2 = (
        await client.post(
            "/api/v1/invoices",
            json={"amount_cents": 20_000, "vendor_name": "Zeta Services"},
            headers=member_hdr,
        )
    ).json()

    # Soft delete inv2 -> hidden from GET and list.
    assert (
        await client.delete(f"/api/v1/invoices/{inv2['id']}", headers=admin_hdr)
    ).status_code == 204
    assert (
        await client.get(f"/api/v1/invoices/{inv2['id']}", headers=admin_hdr)
    ).status_code == 404

    # Escaped LIKE search matches literal '%' only.
    search_pct = await client.get("/api/v1/invoices", params={"q": "100%"}, headers=member_hdr)
    assert search_pct.status_code == 200
    assert search_pct.json()["total"] == 1
    assert search_pct.json()["items"][0]["id"] == inv1["id"]

    # Invalid sort_by rejected by allowlist (422).
    bad_sort = await client.get(
        "/api/v1/invoices",
        params={"sort_by": "created_at; DROP TABLE invoices;--"},
        headers=member_hdr,
    )
    assert bad_sort.status_code == 422

    # Valid sort works.
    good_sort = await client.get(
        "/api/v1/invoices",
        params={"sort_by": "amount_cents", "sort_order": "asc"},
        headers=member_hdr,
    )
    assert good_sort.status_code == 200
    assert good_sort.json()["total"] == 1
