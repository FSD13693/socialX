"""Open-access security helpers.

Authentication is disabled by default (`AUTH_DISABLED=True`).
Every request runs as a local admin user so the app can be demoed / self-hosted
without login. Optional `X-Open-User-*` headers let tests impersonate roles.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import uuid
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request
from passlib.context import CryptContext
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from config import settings

logger = logging.getLogger(__name__)

password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

OPEN_PASSWORD_PLACEHOLDER = "!open-access-no-password"
LOCAL_ROLES = ("admin", "team_leader", "manager", "agent")
DEFAULT_OPEN_EMAIL = "open@socialx.local"
DEFAULT_OPEN_USERNAME = "openadmin"


class TokenData(BaseModel):
    """Compatibility shape for /auth/me (no real JWT in open mode)."""

    jti: Optional[str] = None
    employeeId: Optional[str] = None
    fullName: Optional[str] = "Open Admin"
    emailID: Optional[str] = DEFAULT_OPEN_EMAIL
    iss: Optional[str] = "open-access"
    organizationId: Optional[str] = "local"
    locationId: Optional[str] = None
    managerId: Optional[str] = None
    roles: list[str] = Field(default_factory=lambda: ["admin"])
    lobsAndLocations: list[str] = Field(default_factory=lambda: ["*"])
    authorities: list[str] = Field(default_factory=lambda: ["admin:*"])
    local_role: str = "admin"
    role_explicit: bool = True


def hash_password(password: str) -> str:
    return password_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password_hash or password_hash.startswith("!"):
        return False
    return password_context.verify(password, password_hash)


def _safe_username(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", (raw or "").strip())[:50]
    return cleaned or f"user_{uuid.uuid4().hex[:8]}"


def get_or_create_user(
    db: Session,
    *,
    email: str,
    username: str | None = None,
    role: str = "admin",
    first_name: str | None = "Open",
    last_name: str | None = "Admin",
) -> User:
    email = email.strip().lower()
    user = db.query(User).filter(User.email == email).one_or_none()
    if user is not None:
        if not user.is_active:
            raise HTTPException(status_code=401, detail="User is inactive")
        return user

    desired = _safe_username(username or email.split("@")[0])
    candidate = desired
    suffix = 1
    while db.query(User.id).filter(User.username == candidate).first() is not None:
        candidate = f"{desired[:40]}_{suffix}"
        suffix += 1

    role = role if role in LOCAL_ROLES else "admin"
    user = User(
        username=candidate,
        email=email,
        password_hash=OPEN_PASSWORD_PLACEHOLDER,
        first_name=first_name,
        last_name=last_name,
        role=role,
        is_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def resolve_open_user(request: Request, db: Session) -> User:
    """Resolve the acting user without authentication.

    Headers (optional, for tests / multi-user demos):
      X-Open-User-Email
      X-Open-Username
      X-Open-User-Role   (only applied on first create)
    """
    email = (request.headers.get("X-Open-User-Email") or "").strip().lower()
    username = (request.headers.get("X-Open-Username") or "").strip() or None
    role = (request.headers.get("X-Open-User-Role") or "admin").strip().lower()
    if not email:
        email = DEFAULT_OPEN_EMAIL
        username = username or DEFAULT_OPEN_USERNAME
        role = "admin"
    return get_or_create_user(
        db,
        email=email,
        username=username,
        role=role if role in LOCAL_ROLES else "admin",
        first_name=(username or "Open").replace("_", " ").title(),
        last_name="User",
    )


def token_data_for_user(user: User) -> TokenData:
    name = " ".join(part for part in [user.first_name, user.last_name] if part) or user.username
    return TokenData(
        jti=str(user.id),
        employeeId=user.username,
        fullName=name,
        emailID=user.email,
        roles=[user.role],
        authorities=[f"{user.role}:*"],
        local_role=user.role,
    )


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = resolve_open_user(request, db)
    request.state.token_data = token_data_for_user(user)
    request.state.authorities = request.state.token_data.authorities
    return user


def get_optional_user(
    request: Request, db: Session = Depends(get_db)
) -> Optional[User]:
    return get_current_user(request, db)


def get_token_data(request: Request, db: Session = Depends(get_db)) -> TokenData:
    user = get_current_user(request, db)
    return token_data_for_user(user)


def get_optional_token_data(
    request: Request, db: Session = Depends(get_db)
) -> Optional[TokenData]:
    return get_token_data(request, db)


def require_roles(*roles: str):
    """Role gate — still enforced so Admin UI / tests can model permissions.

    In open-access mode the default user is admin, so most UI paths work.
    Tests impersonate other roles via X-Open-User-Role on first create.
    """

    def role_dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return role_dependency


class RoleChecker:
    def __init__(self, allowed_authorities: list[str]):
        self.allowed_authorities = set(allowed_authorities)

    def __call__(self, user: User = Depends(get_current_user)) -> bool:
        # Open access: any authenticated (auto) user passes authority checks.
        return True


def encrypt_secret(value: str) -> str:
    key = base64.urlsafe_b64encode(
        hashlib.sha256(settings.SECRET_KEY.encode()).digest()
    )
    return Fernet(key).encrypt(value.encode()).decode()


def require_credential_key() -> None:
    if settings.SECRET_KEY in {
        "your-secret-key-change-in-production",
        "your-super-secret-key-change-in-production-minimum-32-chars",
    } or len(settings.SECRET_KEY) < 32:
        raise HTTPException(
            status_code=503,
            detail="Configure a private SECRET_KEY of at least 32 characters before storing credentials",
        )


def decrypt_secret(value: str) -> str:
    key = base64.urlsafe_b64encode(
        hashlib.sha256(settings.SECRET_KEY.encode()).digest()
    )
    try:
        return Fernet(key).decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise ValueError(
            "Stored platform credential cannot be decrypted; reconnect the account"
        ) from exc


def verify_webhook_signature(
    body: bytes, signature: str | None, app_secret: str | None
) -> bool:
    if not app_secret:
        return settings.DEBUG
    if not signature or not signature.startswith("sha256="):
        return False
    digest = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature.removeprefix("sha256="), digest)
