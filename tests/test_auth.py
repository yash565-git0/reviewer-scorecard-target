"""Authentication, JWT validation, and user management tests."""

from httpx import AsyncClient

from tests.conftest import make_expired_token


async def test_register_and_login_flow(client: AsyncClient) -> None:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "tenant_name": "Gamma Systems",
            "plan": "pro",
            "email": "Founder@Gamma.example",
            "password": "StrongPassword123!",
        },
    )
    assert reg.status_code == 201
    reg_body = reg.json()
    assert reg_body["token_type"] == "bearer"
    assert reg_body["user"]["email"] == "founder@gamma.example"
    assert reg_body["user"]["role"] == "admin"
    assert reg_body["tenant"]["name"] == "Gamma Systems"

    # Duplicate email returns 409 Conflict.
    dup = await client.post(
        "/api/v1/auth/register",
        json={
            "tenant_name": "Other Corp",
            "plan": "free",
            "email": "founder@gamma.example",
            "password": "StrongPassword123!",
        },
    )
    assert dup.status_code == 409

    # Login with valid password succeeds.
    login_ok = await client.post(
        "/api/v1/auth/login",
        json={"email": "founder@gamma.example", "password": "StrongPassword123!"},
    )
    assert login_ok.status_code == 200
    token = login_ok.json()["access_token"]

    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "founder@gamma.example"

    # Login with wrong password fails closed.
    login_bad = await client.post(
        "/api/v1/auth/login",
        json={"email": "founder@gamma.example", "password": "WrongPassword!"},
    )
    assert login_bad.status_code == 401


async def test_auth_fails_closed_on_missing_invalid_or_expired_token(
    client: AsyncClient, tenant_a: dict
) -> None:
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    assert (
        await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    ).status_code == 401

    expired = make_expired_token(tenant_a["users"]["admin"].id, tenant_a["tenant"].id)
    assert (
        await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"})
    ).status_code == 401


async def test_user_role_management_and_last_admin_protection(
    client: AsyncClient, tenant_a: dict
) -> None:
    admin_hdr = tenant_a["headers"]["admin"]
    member_hdr = tenant_a["headers"]["member"]
    auditor_hdr = tenant_a["headers"]["auditor"]

    # Member cannot list or modify users.
    assert (await client.get("/api/v1/users", headers=member_hdr)).status_code == 403
    # Auditor can read users list but cannot update.
    users_resp = await client.get("/api/v1/users", headers=auditor_hdr)
    assert users_resp.status_code == 200
    assert users_resp.json()["total"] == 3

    member_id = str(tenant_a["users"]["member"].id)
    assert (
        await client.patch(
            f"/api/v1/users/{member_id}",
            json={"role": "admin"},
            headers=auditor_hdr,
        )
    ).status_code == 403

    # Admin cannot demote the last active admin.
    admin_id = str(tenant_a["users"]["admin"].id)
    demote_last = await client.patch(
        f"/api/v1/users/{admin_id}",
        json={"role": "member"},
        headers=admin_hdr,
    )
    assert demote_last.status_code == 409

    # Admin can deactivate member; deactivated member token is rejected.
    deactivate = await client.patch(
        f"/api/v1/users/{member_id}",
        json={"is_active": False},
        headers=admin_hdr,
    )
    assert deactivate.status_code == 200
    assert deactivate.json()["is_active"] is False

    assert (await client.get("/api/v1/auth/me", headers=member_hdr)).status_code == 403
