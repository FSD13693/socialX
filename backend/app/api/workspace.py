"""Workspace administration: roles & permissions, approval/abuse/language config, users."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.enrichment import utcnow
from app.models import AuditLog, User, UserProfile
from app.permissions import capability_matrix, require_capability, user_capabilities
from app.security import get_current_user, require_roles
from app.utils import create_audit, user_data
from app.workspace_config import (
    CAPABILITIES,
    DEFAULTS,
    ROLE_LABELS,
    ROLES,
    get_config,
    set_config,
)

router = APIRouter()

KNOWN_LANGUAGES = DEFAULTS["language"]["enabled"]
ABUSE_CATEGORIES = ("profanity", "threat", "leadership", "private", "spam")
ABUSE_ACTIONS = ("hide", "hide_escalate", "hide_alert", "mask", "flag")


# ------------------------------------------------------------------- current user
@router.get("/me")
def me(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile = db.get(UserProfile, user.id)
    return {
        "user": user_data(user, include_profile=True),
        "role_label": ROLE_LABELS.get(user.role, user.role.title()),
        "capabilities": user_capabilities(db, user),
        "availability": profile.availability if profile else "available",
    }


def ensure_profile(db: Session, user_id: UUID) -> UserProfile:
    profile = db.get(UserProfile, user_id)
    if profile is None:
        profile = UserProfile(user_id=user_id, approval_mode="rules", availability="available")
        db.add(profile)
    return profile


@router.post("/heartbeat")
def heartbeat(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile = ensure_profile(db, user.id)
    profile.last_active_at = utcnow()
    db.commit()
    return {"ok": True}


class PresencePayload(BaseModel):
    availability: Literal["available", "away"]


@router.put("/presence")
def set_presence(
    payload: PresencePayload,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    profile = ensure_profile(db, user.id)
    profile.availability = payload.availability
    profile.last_active_at = utcnow()
    db.commit()
    return {"availability": profile.availability}


class PreferencesPayload(BaseModel):
    language_preference: str | None = Field(default=None, max_length=20)
    timezone: str | None = Field(default=None, max_length=100)


@router.put("/preferences")
def set_preferences(
    payload: PreferencesPayload,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value:
            setattr(user, key, value)
    db.commit()
    return user_data(user, include_profile=True)


# ------------------------------------------------------------------ roles & permissions
@router.get("/permissions")
def get_permissions(
    db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))
):
    matrix = capability_matrix(db)
    return {
        "roles": [{"key": role, "label": ROLE_LABELS[role]} for role in ROLES],
        "capabilities": [
            {"key": key, "label": label, "cells": matrix[key], "locked_admin": key == "manage_users"}
            for key, label in CAPABILITIES.items()
        ],
    }


class PermissionsPayload(BaseModel):
    matrix: dict[str, dict[str, bool]]


@router.put("/permissions")
def update_permissions(
    payload: PermissionsPayload,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    current = capability_matrix(db)
    for capability, cells in payload.matrix.items():
        if capability not in CAPABILITIES:
            raise HTTPException(status_code=400, detail=f"Unknown capability: {capability}")
        for role, allowed in cells.items():
            if role not in ROLES:
                raise HTTPException(status_code=400, detail=f"Unknown role: {role}")
            if capability == "manage_users" and role == "admin" and not allowed:
                raise HTTPException(
                    status_code=400, detail="Administrators must keep user management access"
                )
            current[capability][role] = bool(allowed)
    set_config(db, "role_permissions", current)
    create_audit(db, request, admin, "permissions.updated", "settings", None, new_values=payload.matrix)
    db.commit()
    return get_permissions(db, admin)


# --------------------------------------------------------------------- config sections
@router.get("/approval-rules")
def read_approval_rules(
    db: Session = Depends(get_db), _: User = Depends(require_capability("approve"))
):
    return get_config(db, "approval_rules")


class AiProviderConfig(BaseModel):
    provider: Literal["byok", "managed"]
    monthly_token_budget: int = Field(ge=1000, le=1_000_000_000)
    alert_percent: int = Field(ge=10, le=100)
    reply_token_cap: int = Field(ge=100, le=100_000)
    mask_pii: bool


class ApprovalRulesConfig(BaseModel):
    money: bool
    leadership: bool
    new_agent_days: int = Field(ge=1, le=365)
    new_agent_all: bool
    reach_followers: int = Field(ge=100, le=10_000_000)
    reach_enabled: bool


class AbuseConfig(BaseModel):
    actions: dict[str, str]
    ai_context_check: bool
    notify_supervisor: bool

    @field_validator("actions")
    @classmethod
    def validate_actions(cls, value: dict[str, str]) -> dict[str, str]:
        for key, action in value.items():
            if key not in ABUSE_CATEGORIES or action not in ABUSE_ACTIONS:
                raise ValueError("Unsupported abuse category or action")
        return value


class LanguageConfig(BaseModel):
    auto_detect: bool
    translate_incoming: bool
    default_reply: Literal["customer", "agent", "brand"]
    preview_translation: bool
    enabled: list[str]

    @field_validator("enabled")
    @classmethod
    def validate_enabled(cls, value: list[str]) -> list[str]:
        if not value or any(item not in KNOWN_LANGUAGES for item in value):
            raise ValueError("Choose one or more supported languages")
        return value


class SlaConfig(BaseModel):
    first_response_minutes: int = Field(ge=5, le=1440)


SECTION_MODELS = {
    "ai_provider": AiProviderConfig,
    "approval_rules": ApprovalRulesConfig,
    "abuse": AbuseConfig,
    "language": LanguageConfig,
    "sla": SlaConfig,
}


@router.get("/config")
def get_all_config(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    abuse = get_config(db, "abuse")
    return {
        "ai_provider": get_config(db, "ai_provider"),
        "approval_rules": get_config(db, "approval_rules"),
        "abuse": {
            **abuse,
            "word_lists": [
                {"name": name, "count": len(words)} for name, words in abuse["word_lists"].items()
            ],
        },
        "language": get_config(db, "language"),
        "sla": get_config(db, "sla"),
        "languages": KNOWN_LANGUAGES,
        "abuse_categories": list(ABUSE_CATEGORIES),
        "abuse_actions": list(ABUSE_ACTIONS),
        "ai_tokens_used": 0,
    }


@router.put("/config/{section}")
def update_config(
    section: str,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    model = SECTION_MODELS.get(section)
    if model is None:
        raise HTTPException(status_code=404, detail="Unknown configuration section")
    try:
        values = model.model_validate(payload).model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if section == "abuse":
        existing = get_config(db, "abuse")
        values["actions"] = {**existing["actions"], **values["actions"]}
        values["word_lists"] = existing["word_lists"]
    set_config(db, section, values)
    create_audit(db, request, admin, "settings.updated", "settings", None, new_values={section: values})
    db.commit()
    return get_all_config(db, admin)


class WordListPayload(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    words: list[str] = Field(min_length=1, max_length=2000)

    @field_validator("words")
    @classmethod
    def clean_words(cls, value: list[str]) -> list[str]:
        words = sorted({item.strip().lower() for item in value if item.strip() and len(item.strip()) <= 60})
        if not words:
            raise ValueError("Upload at least one term")
        return words


@router.post("/abuse/word-lists", status_code=201)
def upload_word_list(
    payload: WordListPayload,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    abuse = get_config(db, "abuse")
    abuse["word_lists"][payload.name.strip()] = payload.words
    set_config(db, "abuse", abuse)
    create_audit(db, request, admin, "abuse.word_list_saved", "settings", None,
                 new_values={"name": payload.name, "terms": len(payload.words)})
    db.commit()
    return get_all_config(db, admin)["abuse"]


@router.delete("/abuse/word-lists/{name}")
def delete_word_list(
    name: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    abuse = get_config(db, "abuse")
    if name not in abuse["word_lists"]:
        raise HTTPException(status_code=404, detail="Word list not found")
    if len(abuse["word_lists"]) == 1:
        raise HTTPException(status_code=400, detail="Keep at least one word list")
    del abuse["word_lists"][name]
    set_config(db, "abuse", abuse)
    create_audit(db, request, admin, "abuse.word_list_deleted", "settings", None, new_values={"name": name})
    db.commit()
    return get_all_config(db, admin)["abuse"]


# ------------------------------------------------------------------------------- users
def workspace_user(user: User, profile: UserProfile | None) -> dict:
    last = (profile.last_active_at if profile and profile.last_active_at else None) or user.last_login
    return {
        **user_data(user, include_profile=True),
        "name": " ".join(filter(None, [user.first_name, user.last_name])) or user.username,
        "role_label": ROLE_LABELS.get(user.role, user.role),
        "brands": (profile.brands if profile else None) or [],
        "channels": (profile.channels if profile else None) or [],
        "max_open_tickets": profile.max_open_tickets if profile else None,
        "approval_mode": profile.approval_mode if profile else "rules",
        "last_active": last,
    }


@router.get("/users")
def list_workspace_users(
    search: str | None = Query(None, max_length=100),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("admin")),
):
    query = db.query(User).order_by(User.created_at.desc())
    if search:
        like = f"%{search.strip().lower()}%"
        query = query.filter(
            func.lower(User.username).like(like)
            | func.lower(User.email).like(like)
            | func.lower(func.coalesce(User.first_name, "")).like(like)
            | func.lower(func.coalesce(User.last_name, "")).like(like)
        )
    users = query.all()
    profiles = {row.user_id: row for row in db.query(UserProfile).all()}
    return {
        "data": [workspace_user(item, profiles.get(item.id)) for item in users],
        "total": len(users),
        "all_total": db.query(func.count(User.id)).scalar(),
    }


class ProfilePayload(BaseModel):
    brands: list[str] | None = None
    channels: list[str] | None = None
    max_open_tickets: int | None = Field(default=None, ge=1, le=500)
    approval_mode: Literal["rules", "all", "none"] | None = None
    clear_max_open_tickets: bool = False


@router.put("/users/{user_id}/profile")
def update_user_profile(
    user_id: UUID,
    payload: ProfilePayload,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    profile = ensure_profile(db, user.id)
    changes = payload.model_dump(exclude_unset=True)
    if "brands" in changes and changes["brands"] is not None:
        profile.brands = [item.strip() for item in changes["brands"] if item.strip()][:20]
    if "channels" in changes and changes["channels"] is not None:
        profile.channels = [item.strip() for item in changes["channels"] if item.strip()][:20]
    if payload.clear_max_open_tickets:
        profile.max_open_tickets = None
    elif "max_open_tickets" in changes:
        profile.max_open_tickets = changes["max_open_tickets"]
    if changes.get("approval_mode"):
        profile.approval_mode = changes["approval_mode"]
    create_audit(db, request, admin, "user.profile_updated", "user", user.id, new_values=changes)
    db.commit()
    return workspace_user(user, profile)


# ------------------------------------------------------------------------------ audit
@router.get("/audit-logs")
def audit_logs(
    action: str | None = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("admin")),
):
    query = db.query(AuditLog, User.username).outerjoin(User, User.id == AuditLog.user_id)
    if action:
        query = query.filter(AuditLog.action.like(f"{action}%"))
    total = query.count()
    rows = query.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "data": [
            {
                "id": str(log.id),
                "action": log.action,
                "user": username or "system",
                "entity_type": log.entity_type,
                "entity_id": log.entity_id,
                "details": log.new_values,
                "ip_address": log.ip_address,
                "created_at": log.created_at,
            }
            for log, username in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
