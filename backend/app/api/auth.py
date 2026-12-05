"""CXFirst-style auth endpoints — identity comes from the gateway JWT."""

from typing import Optional

from fastapi import APIRouter, Depends, Request

from app.models import User
from app.security import (
    TokenData,
    get_current_user,
    get_optional_token_data,
    get_token_data,
)
from app.utils import user_data

router = APIRouter()


@router.get("/me", response_model=TokenData, summary="Get current user's gateway profile")
def read_users_me(current_user: TokenData = Depends(get_token_data)):
    """Protected endpoint that returns claims from the CXFirst gateway JWT."""
    return current_user


@router.get("/", summary="Get current user's profile roles")
def read_users(current_user: TokenData = Depends(get_token_data)):
    """Return roles with the VAB:/DMS:/SOCIAL: prefix stripped (voice-assist parity)."""
    clean_roles = []
    for role in current_user.roles:
        upper = role.upper()
        if upper.startswith("VAB:"):
            clean_roles.append(role[4:])
        elif upper.startswith("DMS:"):
            clean_roles.append(role[4:])
        elif upper.startswith("SOCIAL:"):
            clean_roles.append(role[7:])
        else:
            clean_roles.append(role)
    return clean_roles


@router.get("/public", summary="Public endpoint that can handle optional auth")
def public_endpoint(current_user: Optional[TokenData] = Depends(get_optional_token_data)):
    """Works with or without a token — mirrors the Java filter null-token path."""
    if current_user:
        return {
            "message": "Hello authenticated user",
            "user": current_user.fullName,
            "authorities": current_user.authorities,
            "local_role": current_user.local_role,
        }
    return {"message": "Hello anonymous user"}


@router.get("/session", summary="Resolved local user for the current gateway token")
def session_user(request: Request, user: User = Depends(get_current_user)):
    """Convenience for the UI: local User row synced from the gateway JWT."""
    token_data: TokenData | None = getattr(request.state, "token_data", None)
    return {
        **user_data(user, include_profile=True),
        "authorities": token_data.authorities if token_data else [],
        "gateway_roles": token_data.roles if token_data else [],
    }
