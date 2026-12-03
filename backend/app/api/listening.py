"""Listening setup: tracked entities, AI-style relevance filter preview and sources."""

from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.enrichment import (
    CHANNEL_CODES,
    ENTITY_LABELS,
    build_context,
    enrich,
    thread_state,
    utcnow,
)
from app.models import Interaction, ListeningEntity, Platform, PlatformCredential, User
from app.permissions import require_capability
from app.security import get_current_user
from app.text_analysis import first_match
from app.utils import create_audit
from app.workspace_config import get_config, set_config

router = APIRouter()

ENTITY_TYPES = ("brand", "leadership", "hashtag", "competitor")
SOURCE_TYPES = {
    "facebook": "Page posts · comments · Messenger",
    "instagram": "Posts · reels · comments · DMs",
    "twitter": "Posts · replies · quotes · DMs",
    "linkedin": "Company page · comments",
    "youtube": "Videos · comments",
}


def clean_terms(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text.lower() not in {item.lower() for item in cleaned}:
            if len(text) > 100:
                raise ValueError("Each term must be 100 characters or fewer")
            cleaned.append(text)
    if len(cleaned) > 50:
        raise ValueError("Use at most 50 terms per list")
    return cleaned


class EntityPayload(BaseModel):
    entity_type: str = Field(pattern="^(brand|leadership|hashtag|competitor)$")
    name: str = Field(min_length=1, max_length=255)
    include_terms: list[str] = Field(default_factory=list)
    exclude_terms: list[str] = Field(default_factory=list)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name must not be blank")
        return value

    @field_validator("include_terms", "exclude_terms")
    @classmethod
    def validate_terms(cls, value: list[str]) -> list[str]:
        return clean_terms(value)


def entity_data(entity: ListeningEntity, volume: int | None = None) -> dict:
    return {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "type_label": ENTITY_LABELS.get(entity.entity_type, entity.entity_type.title()),
        "name": entity.name,
        "include_terms": entity.include_terms or [],
        "exclude_terms": entity.exclude_terms or [],
        "is_active": entity.is_active,
        "volume_per_day": volume,
    }


def week_rows(db: Session):
    since = utcnow() - timedelta(days=7)
    interactions = (
        db.query(Interaction)
        .options(joinedload(Interaction.platform), joinedload(Interaction.customer))
        .filter(Interaction.captured_at >= since)
        .order_by(Interaction.captured_at.desc())
        .limit(3000)
        .all()
    )
    return interactions, thread_state(db, interactions)


def entity_matches(entity: ListeningEntity, text: str) -> bool:
    return bool(first_match(text, entity.include_terms or [])) and not first_match(
        text, entity.exclude_terms or []
    )


@router.get("/entities")
def list_entities(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    interactions, _state = week_rows(db)
    result = []
    for entity in db.query(ListeningEntity).order_by(ListeningEntity.created_at):
        count = sum(1 for item in interactions if entity_matches(entity, item.content or ""))
        result.append(entity_data(entity, round(count / 7)))
    return {"data": result, "types": list(ENTITY_TYPES)}


@router.post("/entities", status_code=201)
def create_entity(
    payload: EntityPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("edit_listening")),
):
    if not payload.include_terms:
        raise HTTPException(status_code=422, detail="Add at least one term to match")
    entity = ListeningEntity(**payload.model_dump())
    db.add(entity)
    db.flush()
    create_audit(db, request, user, "listening.entity_created", "listening_entity", entity.id,
                 new_values=payload.model_dump())
    db.commit()
    return entity_data(entity)


@router.put("/entities/{entity_id}")
def update_entity(
    entity_id: UUID,
    payload: EntityPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("edit_listening")),
):
    entity = db.get(ListeningEntity, entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    if not payload.include_terms:
        raise HTTPException(status_code=422, detail="Add at least one term to match")
    for key, value in payload.model_dump().items():
        setattr(entity, key, value)
    create_audit(db, request, user, "listening.entity_updated", "listening_entity", entity.id,
                 new_values=payload.model_dump())
    db.commit()
    return entity_data(entity)


@router.delete("/entities/{entity_id}", status_code=204)
def delete_entity(
    entity_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("edit_listening")),
):
    entity = db.get(ListeningEntity, entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    create_audit(db, request, user, "listening.entity_deleted", "listening_entity", entity.id)
    db.delete(entity)
    db.commit()


class NoisePayload(BaseModel):
    discard_irrelevant: bool
    require_sentiment: bool
    detect_aliases: bool
    threshold: int = Field(ge=40, le=95)


def noise_stats(db: Session, threshold: int) -> dict:
    ctx = build_context(db)
    interactions, state = week_rows(db)
    kept = dropped = 0
    for item in interactions:
        info = enrich(ctx, item, state[item.id])
        if info["abuse"]["hidden"]:
            continue
        if info["relevance"]["score"] * 100 >= threshold:
            kept += 1
        else:
            dropped += 1
    return {"kept_per_day": round(kept / 7), "discarded_per_day": round(dropped / 7),
            "sample_size": kept + dropped}


@router.get("/noise-filter")
def get_noise_filter(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    config = get_config(db, "noise_filter")
    return {**config, **noise_stats(db, int(config["threshold"]))}


@router.get("/noise-stats")
def get_noise_stats(
    threshold: int = Query(70, ge=40, le=95),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return noise_stats(db, threshold)


@router.put("/noise-filter")
def update_noise_filter(
    payload: NoisePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("edit_listening")),
):
    set_config(db, "noise_filter", payload.model_dump())
    create_audit(db, request, user, "listening.noise_filter_updated", "settings", None,
                 new_values=payload.model_dump())
    db.commit()
    return {**payload.model_dump(), **noise_stats(db, payload.threshold)}


@router.get("/preview")
def preview(
    tab: str = Query("discarded", pattern="^(kept|discarded)$"),
    limit: int = Query(6, ge=1, le=20),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    ctx = build_context(db)
    interactions, state = week_rows(db)
    threshold = int(ctx.noise.get("threshold", 70)) / 100
    items = []
    feedback = {entry.get("interaction_id") for entry in get_config(db, "relevance_feedback")}
    for item in interactions:
        info = enrich(ctx, item, state[item.id])
        if info["abuse"]["hidden"]:
            continue
        kept = info["relevance"]["kept"]
        if (tab == "kept") != kept:
            continue
        items.append(
            {
                "interaction_id": str(item.id),
                "channel": CHANNEL_CODES.get(item.platform.name, item.platform.name[:2].upper()),
                "text": (item.content or "")[:200],
                "why": info["relevance"]["why"],
                "score": info["relevance"]["score"],
                "kept": kept,
                "marked": str(item.id) in feedback,
            }
        )
        if len(items) >= limit:
            break
    return {"data": items, "threshold": int(threshold * 100)}


class FeedbackPayload(BaseModel):
    interaction_id: UUID
    should_keep: bool


@router.post("/feedback")
def feedback(
    payload: FeedbackPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("edit_listening")),
):
    entries = [
        entry
        for entry in get_config(db, "relevance_feedback")
        if entry.get("interaction_id") != str(payload.interaction_id)
    ]
    entries.append(
        {
            "interaction_id": str(payload.interaction_id),
            "should_keep": payload.should_keep,
            "by": user.username,
            "at": utcnow().isoformat(),
        }
    )
    set_config(db, "relevance_feedback", entries[-500:])
    create_audit(db, request, user, "listening.feedback", "interaction", payload.interaction_id,
                 new_values={"should_keep": payload.should_keep})
    db.commit()
    return {"saved": True, "total_corrections": len(entries)}


@router.post("/test")
def test_rules(
    db: Session = Depends(get_db), _: User = Depends(require_capability("edit_listening"))
):
    ctx = build_context(db)
    interactions, state = week_rows(db)
    threshold = int(ctx.noise.get("threshold", 70)) / 100
    kept = dropped = hidden = 0
    per_entity = {entity.id: 0 for entity in ctx.entities}
    for item in interactions:
        info = enrich(ctx, item, state[item.id])
        if info["abuse"]["hidden"]:
            hidden += 1
            continue
        if info["relevance"]["score"] >= threshold:
            kept += 1
        else:
            dropped += 1
        for entity in ctx.entities:
            if entity_matches(entity, item.content or ""):
                per_entity[entity.id] += 1
    return {
        "days": 7,
        "total": len(interactions),
        "kept": kept,
        "discarded": dropped,
        "abusive_hidden": hidden,
        "entities": [
            {"name": entity.name, "type": entity.entity_type, "matches": per_entity[entity.id]}
            for entity in ctx.entities
        ],
    }


@router.get("/sources")
def sources(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    now = utcnow()
    result = []
    for platform in db.query(Platform).order_by(Platform.display_name):
        credentials = db.query(PlatformCredential).filter_by(platform_id=platform.id).all()
        active = [item for item in credentials if item.is_active]
        if not platform.is_active:
            status, tone = "Integration not available yet", "muted"
        elif not credentials:
            status, tone = "Not connected", "muted"
        elif not active:
            status, tone = "Paused", "warn"
        elif any(item.sync_status == "error" for item in active):
            status, tone = "Needs attention", "bad"
        else:
            expiring = [
                item.token_expires_at
                for item in active
                if item.token_expires_at and item.token_expires_at - now <= timedelta(days=14)
            ]
            if expiring:
                days = max(0, (min(expiring) - now).days)
                status, tone = f"Token expires in {days} days", "warn"
            else:
                status, tone = "Connected", "good"
        result.append(
            {
                "name": platform.display_name,
                "platform": platform.name,
                "types": SOURCE_TYPES.get(platform.name, "Mentions · comments"),
                "accounts": [item.business_account_name or item.business_account_id for item in active],
                "status": status,
                "tone": tone,
            }
        )
    return {"data": result}
