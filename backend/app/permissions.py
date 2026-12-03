"""Capability checks driven by the editable role-permission matrix."""

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.security import get_current_user
from app.workspace_config import CAPABILITIES, ROLE_RANK, get_config


def capability_matrix(db: Session) -> dict[str, dict[str, bool]]:
    matrix = get_config(db, "role_permissions")
    # Administrators always keep user management so the workspace can't be locked out.
    matrix["manage_users"]["admin"] = True
    return matrix


def has_capability(db: Session, user: User, capability: str) -> bool:
    if capability not in CAPABILITIES:
        return False
    return bool(capability_matrix(db).get(capability, {}).get(user.role, False))


def user_capabilities(db: Session, user: User) -> dict[str, bool]:
    matrix = capability_matrix(db)
    return {key: bool(matrix.get(key, {}).get(user.role, False)) for key in CAPABILITIES}


def require_capability(capability: str):
    def dependency(
        user: User = Depends(get_current_user), db: Session = Depends(get_db)
    ) -> User:
        if not has_capability(db, user, capability):
            raise HTTPException(
                status_code=403,
                detail=f"Your role is not permitted to: {CAPABILITIES[capability]}",
            )
        return user

    return dependency


def role_rank(role: str) -> int:
    return ROLE_RANK.get(role, 0)
