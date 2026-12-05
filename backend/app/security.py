"""CXFirst gateway authentication and authorization (same pattern as voice-assist).

Identity comes from the portal/gateway JWT (internalJWT / Authorization).
This service does not issue its own login tokens.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import uuid
from typing import Any, List, Optional

import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, status
from passlib.context import CryptContext
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from config import settings

logger = logging.getLogger(__name__)

password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

GATEWAY_PASSWORD_PLACEHOLDER = "!cxfirst-gateway-no-local-password"
LOCAL_ROLES = ("admin", "team_leader", "manager", "agent")
ALLOWED_SERVICES = {"VAB", "vab", "DMS", "dms", "SOCIAL", "social"}


class TokenData(BaseModel):
    jti: Optional[str] = Field(None, description="JWT ID")
    employeeId: Optional[str] = None
    fullName: Optional[str] = None
    emailID: Optional[str] = None
    iss: Optional[str] = None
    organizationId: Optional[str] = None
    locationId: Optional[str] = None
    managerId: Optional[str] = None
    roles: List[str] = Field(default_factory=list)
    lobsAndLocations: List[str] = Field(default_factory=list)
    authorities: List[str] = Field(default_factory=list)
    local_role: str = "agent"
    role_explicit: bool = False


def hash_password(password: str) -> str:
    return password_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password_hash or password_hash.startswith("!"):
        return False
    return password_context.verify(password, password_hash)


def get_jwt_token_from_request(request: Request) -> Optional[str]:
    """Extract JWT from the same header names the CXFirst gateway uses."""
    possible_headers = [
        "internalJWT",
        "Internal-JWT",
        "internaljwt",
        "Authorization",
        "x-jwt-token",
        "JWT-Token",
        "X-Auth-Token",
    ]

    for header_name in possible_headers:
        token = request.headers.get(header_name)
        if token:
            return token

    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.replace("Bearer ", "").strip()

    return None


def parse_roles_from_string(role_string: str) -> List[str]:
    """Parse gateway role strings like \"[ROLE1, ROLE2]\" into a list."""
    if not role_string or role_string == "[]" or role_string == "null":
        return []

    cleaned_string = role_string.strip("[]").strip()
    if not cleaned_string:
        return []

    return [role.strip() for role in cleaned_string.split(",") if role.strip()]


def merge_auth_and_lob_loc(roles: List[str], lobs_and_locations: List[str]) -> List[str]:
    """Merge roles with LOBs/locations the same way the Java gateway does."""
    if not lobs_and_locations:
        return list(roles)

    merged_authorities: List[str] = []
    for role in roles:
        for lob_loc in lobs_and_locations:
            authority = f"{role}:{lob_loc}".replace(" ", "")
            merged_authorities.append(authority)
    return merged_authorities


def check_service_authorization(authorities: List[str]) -> bool:
    """Require access to a CXFirst service (VAB / DMS / SOCIAL)."""
    for authority in authorities:
        service = authority.split(":")[0].strip()
        if service in ALLOWED_SERVICES:
            return True
    return False


def map_local_role(roles: List[str], authorities: List[str]) -> str:
    """Map gateway roles/authorities onto SocialX local roles used by capabilities."""
    candidates = list(roles) + list(authorities)
    for raw in candidates:
        cleaned = raw.strip()
        if cleaned.upper().startswith("VAB:"):
            cleaned = cleaned[4:]
        elif cleaned.upper().startswith("DMS:"):
            cleaned = cleaned[4:]
        elif cleaned.upper().startswith("SOCIAL:"):
            cleaned = cleaned[7:]

        lower = cleaned.lower().replace(" ", "")
        for role in LOCAL_ROLES:
            if lower == role or lower.endswith(f":{role}") or lower.startswith(f"{role}:"):
                return role

        parts = [part for part in cleaned.split(":") if part]
        if len(parts) >= 3:
            level = parts[-1].upper()
            if level in {"SUPER", "SUPER_ADMIN"}:
                return "admin"
            if level in {"MANAGE", "BUSINESS_ADMIN", "USER_ADMIN"}:
                return "manager"
            if level in {"READ_ONLY", "BASIC", "READ"}:
                return "agent"

    # Portal users with only a service grant default to admin (matches frontend portal fallback).
    return "admin"


def decode_gateway_token(token: str) -> TokenData:
    """Decode portal JWT without signature verification (gateway already validated it)."""
    cleaned_token = token.replace("Bearer ", "").strip()
    try:
        payload = jwt.decode(
            cleaned_token,
            key="",
            options={"verify_signature": False},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not process credentials - invalid token structure or claims",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    raw_roles = payload.get("roles", "[]")
    raw_lobs = payload.get("lobsAndLocations", "[]")
    roles = parse_roles_from_string(str(raw_roles))
    lobs_and_locations = parse_roles_from_string(str(raw_lobs))
    merged_authorities = merge_auth_and_lob_loc(roles, lobs_and_locations)

    if not check_service_authorization(merged_authorities or roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions: No access to required services (VAB/DMS)",
        )

    local_role = map_local_role(roles, merged_authorities)
    role_explicit = False
    explicit = payload.get("dmsRole") or payload.get("localRole")
    if isinstance(explicit, str) and explicit.lower() in LOCAL_ROLES:
        local_role = explicit.lower()
        role_explicit = True
    else:
        # A concrete SocialX role listed alongside the service grant counts as explicit.
        for role in roles:
            cleaned = role.strip().lower()
            if cleaned in LOCAL_ROLES:
                local_role = cleaned
                role_explicit = True
                break

    return TokenData(
        jti=payload.get("jti"),
        employeeId=payload.get("employeeId"),
        fullName=payload.get("fullName") or payload.get("name"),
        emailID=payload.get("emailID") or payload.get("email") or payload.get("preferred_username"),
        iss=payload.get("iss"),
        organizationId=payload.get("organizationId"),
        locationId=payload.get("locationId"),
        managerId=payload.get("managerId"),
        roles=roles,
        lobsAndLocations=lobs_and_locations,
        authorities=merged_authorities or roles,
        local_role=local_role,
        role_explicit=role_explicit,
    )


def _split_name(full_name: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not full_name:
        return None, None
    parts = [part for part in re.split(r"\s+", full_name.strip()) if part]
    if not parts:
        return None, None
    if len(parts) == 1:
        return parts[0], None
    return parts[0], " ".join(parts[1:])


def _username_from_token(token_data: TokenData) -> str:
    employee = (token_data.employeeId or "").strip()
    if employee and re.fullmatch(r"[A-Za-z0-9_-]{3,50}", employee):
        return employee
    email = (token_data.emailID or "").strip().lower()
    if email and "@" in email:
        local = re.sub(r"[^a-zA-Z0-9_-]", "_", email.split("@", 1)[0])[:40]
        if local:
            return local
    fallback = (token_data.jti or "portal_user").strip()
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", fallback)[:50]
    return cleaned or f"user_{uuid.uuid4().hex[:8]}"


def sync_user_from_token(db: Session, token_data: TokenData) -> User:
    """Upsert a local User row from gateway claims so FK-based features keep working."""
    email = (token_data.emailID or "").strip().lower()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token is missing an email claim",
            headers={"WWW-Authenticate": "Bearer"},
        )

    first_name, last_name = _split_name(token_data.fullName)
    user = db.query(User).filter(User.email == email).one_or_none()
    if user is None:
        username = _username_from_token(token_data)
        # Avoid unique collisions on username.
        base = username
        suffix = 1
        while db.query(User.id).filter(User.username == username).first() is not None:
            username = f"{base[:40]}_{suffix}"
            suffix += 1

        user = User(
            username=username,
            email=email,
            password_hash=GATEWAY_PASSWORD_PLACEHOLDER,
            first_name=first_name,
            last_name=last_name,
            role=token_data.local_role,
            is_verified=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User is inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )

    changed = False
    if first_name and user.first_name != first_name:
        user.first_name = first_name
        changed = True
    if last_name and user.last_name != last_name:
        user.last_name = last_name
        changed = True
    # Existing users keep the workspace-assigned role (Admin → users).
    # Gateway JWT only seeds role on first sync / create.
    if changed:
        db.commit()
        db.refresh(user)
    return user


def authenticate_request(request: Request) -> Optional[TokenData]:
    token = get_jwt_token_from_request(request)
    if token is None:
        return None
    return decode_gateway_token(token)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token_data = authenticate_request(request)
    if token_data is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = sync_user_from_token(db, token_data)
    request.state.token_data = token_data
    request.state.authorities = token_data.authorities
    return user


def get_optional_user(
    request: Request, db: Session = Depends(get_db)
) -> Optional[User]:
    token_data = authenticate_request(request)
    if token_data is None:
        return None
    try:
        user = sync_user_from_token(db, token_data)
    except HTTPException:
        return None
    request.state.token_data = token_data
    return user


def get_token_data(request: Request) -> TokenData:
    token_data = authenticate_request(request)
    if token_data is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token_data


def get_optional_token_data(request: Request) -> Optional[TokenData]:
    try:
        return authenticate_request(request)
    except HTTPException as exc:
        if exc.status_code == 401:
            return None
        raise


def require_roles(*roles: str):
    """Authorization: require one of the mapped local roles."""

    def role_dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return role_dependency


class RoleChecker:
    """Authorization: require at least one of the allowed gateway authorities."""

    def __init__(self, allowed_authorities: List[str]):
        self.allowed_authorities = set(allowed_authorities)

    def __call__(self, request: Request, user: User = Depends(get_current_user)) -> bool:
        token_data: TokenData | None = getattr(request.state, "token_data", None)
        user_authorities = set(token_data.authorities if token_data else [])
        if not self.allowed_authorities.intersection(user_authorities):
            raise HTTPException(
                status_code=403,
                detail=f"Insufficient permissions. Requires one of: {list(self.allowed_authorities)}",
            )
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


def mint_gateway_token(
    *,
    email: str,
    full_name: str = "Test User",
    roles: list[str] | None = None,
    lobs_and_locations: list[str] | None = None,
    local_role: str | None = None,
    employee_id: str | None = None,
) -> str:
    """Build an unsigned gateway-style JWT for tests and local tooling."""
    role_list = roles or ["VAB", local_role or "admin"]
    lob_list = lobs_and_locations or ["*"]
    payload: dict[str, Any] = {
        "jti": str(uuid.uuid4()),
        "employeeId": employee_id or str(uuid.uuid4()),
        "fullName": full_name,
        "emailID": email,
        "iss": "cxfirst-gateway",
        "organizationId": "test-org",
        "roles": "[" + ", ".join(role_list) + "]",
        "lobsAndLocations": "[" + ", ".join(lob_list) + "]",
    }
    if local_role:
        payload["dmsRole"] = local_role
    # Signature is ignored by decode_gateway_token; any key works for encoding.
    return jwt.encode(payload, key=secrets.token_hex(16), algorithm="HS256")
