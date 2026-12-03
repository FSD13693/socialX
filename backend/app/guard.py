"""Outgoing-reply guard: abuse check, PII check and approval rules."""

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.enrichment import utcnow
from app.models import Interaction, ListeningEntity, SystemSetting, User, UserProfile
from app.permissions import role_rank
from app.text_analysis import find_abuse, first_match, mentions_money, pii_found
from app.utils import create_audit
from app.workspace_config import ROLE_LABELS, all_abuse_words, get_config


def _workspace_requires_approval(db: Session) -> bool:
    return (
        db.query(SystemSetting)
        .filter_by(setting_key="require_response_approval", setting_value="true")
        .first()
        is not None
    )


def approval_requirement(
    db: Session, user: User, content: str, interaction: Interaction | None
) -> dict:
    rules = get_config(db, "approval_rules")
    profile = db.get(UserProfile, user.id)
    mode = profile.approval_mode if profile else "rules"
    reasons: list[dict] = []
    if mode == "all":
        reasons.append({"text": "All replies from this user need approval", "role": "team_leader"})
    elif mode != "none":
        if rules["money"] and mentions_money(content):
            reasons.append(
                {"text": "Mentions money, refund or voucher", "role": "team_leader"}
            )
        if interaction is not None and rules["leadership"]:
            leaders = (
                db.query(ListeningEntity)
                .filter_by(entity_type="leadership", is_active=True)
                .all()
            )
            if any(
                first_match(interaction.content or "", item.include_terms or [])
                for item in leaders
            ):
                reasons.append({"text": "Reply on a leadership post", "role": "team_leader"})
        if user.role == "agent" and rules["new_agent_all"]:
            age_days = (utcnow() - user.created_at).days if user.created_at else 999
            if age_days < int(rules["new_agent_days"]):
                reasons.append(
                    {
                        "text": f"Agent in first {rules['new_agent_days']} days — all replies reviewed",
                        "role": "team_leader",
                    }
                )
        if (
            interaction is not None
            and rules["reach_enabled"]
            and interaction.customer.follower_count >= int(rules["reach_followers"])
        ):
            reasons.append(
                {
                    "text": f"Author has {int(rules['reach_followers']) // 1000}k+ followers",
                    "role": "manager",
                }
            )
        if user.role == "agent" and _workspace_requires_approval(db):
            reasons.append(
                {"text": "Workspace requires approval for agent replies", "role": "team_leader"}
            )
    if not reasons:
        return {"required": False, "reasons": [], "required_role": None, "can_self_send": True}
    required = max((item["role"] for item in reasons), key=role_rank)
    can_self_send = user.role != "agent" and role_rank(user.role) >= role_rank(required)
    return {
        "required": not can_self_send,
        "reasons": [item["text"] for item in reasons],
        "required_role": required,
        "required_role_label": ROLE_LABELS[required],
        "can_self_send": can_self_send,
    }


def check_content(
    db: Session,
    user: User,
    content: str,
    interaction: Interaction | None = None,
    max_length: int | None = None,
) -> dict:
    hit = find_abuse(content, all_abuse_words(db))
    return {
        "blocked": hit is not None,
        "hit": hit,
        "pii": pii_found(content),
        "length": len(content),
        "max_length": max_length,
        "over_limit": bool(max_length and len(content) > max_length),
        "approval": approval_requirement(db, user, content, interaction),
    }


def enforce_abuse_guard(
    db: Session, request: Request, user: User, content: str, entity_id=None
) -> None:
    """Reject abusive outgoing text for every role and log the attempt."""
    hit = find_abuse(content, all_abuse_words(db))
    if hit is None:
        return
    create_audit(
        db,
        request,
        user,
        "response.abuse_blocked",
        "response",
        entity_id,
        new_values={"matched_term": hit},
    )
    db.commit()
    raise HTTPException(
        status_code=422,
        detail=f"Blocked by abuse guard: “{hit}” is on the abusive-language list. "
        "This reply can't be posted by any role. Rephrase it; the attempt was logged.",
    )
