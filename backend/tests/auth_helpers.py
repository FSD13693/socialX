"""Helpers that mint CXFirst gateway JWTs for API tests."""

from sqlalchemy import func

from app.database import SessionLocal
from app.models import User
from app.security import mint_gateway_token


def gateway_headers(
    email: str,
    *,
    local_role: str = "admin",
    full_name: str = "Test User",
    username_hint: str | None = None,
) -> dict[str, str]:
    roles = ["VAB", local_role]
    token = mint_gateway_token(
        email=email,
        full_name=full_name,
        roles=roles,
        lobs_and_locations=["*"],
        local_role=local_role,
        employee_id=username_hint or email.split("@")[0],
    )
    return {
        "Authorization": f"Bearer {token}",
        "internalJWT": token,
    }


def register(client, username, email, password="GoodPass123!", role=None):
    """Authenticate as a gateway user and sync the local User row.

    Mirrors the old /auth/register bootstrap: first account becomes admin.
    Returns (user_id, headers).
    """
    if role is None:
        with SessionLocal() as db:
            count = db.query(func.count(User.id)).scalar() or 0
        role = "admin" if count == 0 else "agent"

    headers = gateway_headers(
        email,
        local_role=role,
        full_name=username.replace("_", " ").title(),
        username_hint=username,
    )
    response = client.get("/api/dms/users/me", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    return data["id"], headers
