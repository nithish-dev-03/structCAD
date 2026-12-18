import pytest


async def register_and_login(client, email: str, full_name: str = "Test Engineer"):
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123", "full_name": full_name},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    return data["user"], data["tokens"]


@pytest.mark.asyncio
async def test_auth_lifecycle_and_secret_masking(test_client):
    user, tokens = await register_and_login(test_client, "alice@struct.io", "Alice PE")
    assert user["email"] == "alice@struct.io"

    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    me = await test_client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "alice@struct.io"

    # Settings status must never expose GOOGLE_API_KEY
    cfg_res = await test_client.get("/api/v1/health/config-status", headers=headers)
    assert cfg_res.status_code == 200
    body_text = cfg_res.text
    assert "AIzaSyTestFakeKey" not in body_text
    assert cfg_res.json()["ai_configured"] is True
    assert cfg_res.json()["model_name"] == "gemini-test-model"

    # Refresh token works, then logout revokes it
    ref_res = await test_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert ref_res.status_code == 200
    assert ref_res.json()["access_token"]

    logout_res = await test_client.post(
        "/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]}
    )
    assert logout_res.status_code == 204

    revoked_ref = await test_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert revoked_ref.status_code == 401


@pytest.mark.asyncio
async def test_strict_user_isolation(test_client):
    _, tokens_a = await register_and_login(test_client, "user_a@struct.io", "Engineer A")
    _, tokens_b = await register_and_login(test_client, "user_b@struct.io", "Engineer B")

    headers_a = {"Authorization": f"Bearer {tokens_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {tokens_b['access_token']}"}

    proj_res = await test_client.post(
        "/api/v1/projects",
        headers=headers_a,
        json={"name": "Tower Foundation", "code": "TF-01", "default_units": "mm"},
    )
    assert proj_res.status_code == 201
    project_id = proj_res.json()["id"]

    # User B cannot list, view, update, delete, or upload into User A's project
    list_b = await test_client.get("/api/v1/projects", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json() == []

    for method, url in [
        ("GET", f"/api/v1/projects/{project_id}"),
        ("PATCH", f"/api/v1/projects/{project_id}"),
        ("DELETE", f"/api/v1/projects/{project_id}"),
        ("GET", f"/api/v1/projects/{project_id}/documents"),
        ("GET", f"/api/v1/projects/{project_id}/validation"),
    ]:
        kwargs = {"json": {"name": "Hacked"}} if method == "PATCH" else {}
        res = await test_client.request(method, url, headers=headers_b, **kwargs)
        assert res.status_code == 404


@pytest.mark.asyncio
async def test_unauthorized_role_cannot_approve_review(test_client):
    from app.core.security import create_access_token
    from app.db.session import get_session_factory
    from app.models.user import User

    session_factory = get_session_factory()
    async with session_factory() as db:
        viewer = User(
            email="viewer@struct.io",
            hashed_password="x",
            full_name="Viewer Only",
            role="viewer",
            is_active=True,
        )
        db.add(viewer)
        await db.commit()
        token = create_access_token(viewer.id, extra={"role": viewer.role})

    res = await test_client.post(
        "/api/v1/reviews/nonexistent-id/approve",
        headers={"Authorization": f"Bearer {token}"},
        json={"comments": "Trying to approve as viewer"},
    )
    assert res.status_code == 403
