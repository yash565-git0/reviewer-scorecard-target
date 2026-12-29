"""Wallet operations, RBAC, idempotency, and concurrent locking tests."""

import asyncio

from httpx import AsyncClient


async def test_wallet_deposit_withdraw_adjust_and_idempotency(
    client: AsyncClient, tenant_a: dict
) -> None:
    admin_hdr = tenant_a["headers"]["admin"]
    member_hdr = tenant_a["headers"]["member"]
    auditor_hdr = tenant_a["headers"]["auditor"]

    # Member and auditor can read wallet, cannot mutate.
    for hdr in (member_hdr, auditor_hdr):
        assert (await client.get("/api/v1/wallets/current", headers=hdr)).status_code == 200
        assert (
            await client.post(
                "/api/v1/wallets/deposit",
                json={"amount_cents": 1000},
                headers=hdr,
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/wallets/withdraw",
                json={"amount_cents": 1000},
                headers=hdr,
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/wallets/adjust",
                json={"delta_cents": 500, "reason": "Unauthorized"},
                headers=hdr,
            )
        ).status_code == 403

    # Deposit with idempotency key applies only once.
    dep1 = await client.post(
        "/api/v1/wallets/deposit",
        json={"amount_cents": 50_000, "idempotency_key": "dep-key-1"},
        headers=admin_hdr,
    )
    assert dep1.status_code == 200
    assert dep1.json()["wallet"]["balance_cents"] == 550_000
    assert dep1.json()["idempotent_replay"] is False

    dep2 = await client.post(
        "/api/v1/wallets/deposit",
        json={"amount_cents": 50_000, "idempotency_key": "dep-key-1"},
        headers=admin_hdr,
    )
    assert dep2.status_code == 200
    assert dep2.json()["wallet"]["balance_cents"] == 550_000
    assert dep2.json()["idempotent_replay"] is True
    assert dep2.json()["ledger_entry_id"] == dep1.json()["ledger_entry_id"]

    # Withdraw exceeding balance fails with 409.
    too_big = await client.post(
        "/api/v1/wallets/withdraw",
        json={"amount_cents": 999_999},
        headers=admin_hdr,
    )
    assert too_big.status_code == 409

    # Valid adjustment updates balance.
    adj = await client.post(
        "/api/v1/wallets/adjust",
        json={"delta_cents": -10_000, "reason": "Bank fee reconciliation"},
        headers=admin_hdr,
    )
    assert adj.status_code == 200
    assert adj.json()["wallet"]["balance_cents"] == 540_000

    # Adjustment causing negative balance is rejected.
    neg_adj = await client.post(
        "/api/v1/wallets/adjust",
        json={"delta_cents": -600_000, "reason": "Invalid negative"},
        headers=admin_hdr,
    )
    assert neg_adj.status_code == 409

    ledger = await client.get("/api/v1/ledger", headers=auditor_hdr)
    assert ledger.status_code == 200
    assert ledger.json()["total"] == 2


async def test_concurrent_withdrawals_respect_row_lock(client: AsyncClient, tenant_a: dict) -> None:
    admin_hdr = tenant_a["headers"]["admin"]
    # Initial balance is 500_000; 5 concurrent withdrawals of 200_000 -> at most 2 succeed.
    results = await asyncio.gather(
        *[
            client.post(
                "/api/v1/wallets/withdraw",
                json={"amount_cents": 200_000, "description": f"Concurrent {i}"},
                headers=admin_hdr,
            )
            for i in range(5)
        ]
    )
    successes = [r for r in results if r.status_code == 200]
    conflicts = [r for r in results if r.status_code == 409]
    assert len(successes) == 2
    assert len(conflicts) == 3

    wallet = await client.get("/api/v1/wallets/current", headers=admin_hdr)
    assert wallet.status_code == 200
    assert wallet.json()["balance_cents"] == 100_000
