"""Open-access test helpers — impersonate users via X-Open-User-* headers."""

from sqlalchemy import func

from app.database import SessionLocal
from app.models import User


def open_headers(
    email: str,
    *,
    local_role: str = "admin",
    username_hint: str | None = None,
) -> dict[str, str]:
    headers = {
        "X-Open-User-Email": email,
        "X-Open-User-Role": local_role,
    }
    if username_hint:
        headers["X-Open-Username"] = username_hint
    return headers


def register(client, username, email, password="GoodPass123!", role=None):
    """Create/sync a user through open-access headers. Returns (user_id, headers)."""
    if role is None:
        with SessionLocal() as db:
            count = db.query(func.count(User.id)).scalar() or 0
        role = "admin" if count == 0 else "agent"

    headers = open_headers(email, local_role=role, username_hint=username)
    response = client.get("/api/dms/users/me", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    return data["id"], headers
