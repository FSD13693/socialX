"""Open-access auth endpoints — no login required."""

from fastapi import APIRouter, Depends, Request

from app.models import User
from app.security import TokenData, get_current_user, get_token_data
from app.utils import user_data

router = APIRouter()


@router.get("/me", response_model=TokenData, summary="Current open-access profile")
def read_users_me(current_user: TokenData = Depends(get_token_data)):
    return current_user


@router.get("/", summary="Current roles")
def read_users(current_user: TokenData = Depends(get_token_data)):
    return current_user.roles


@router.get("/public", summary="Public ping")
def public_endpoint(current_user: TokenData = Depends(get_token_data)):
    return {
        "message": "Hello open-access user",
        "user": current_user.fullName,
        "authorities": current_user.authorities,
        "local_role": current_user.local_role,
    }


@router.get("/session", summary="Resolved local user (open access)")
def session_user(request: Request, user: User = Depends(get_current_user)):
    token_data: TokenData | None = getattr(request.state, "token_data", None)
    return {
        **user_data(user, include_profile=True),
        "authorities": token_data.authorities if token_data else [],
        "gateway_roles": token_data.roles if token_data else [],
        "auth_mode": "open",
    }
