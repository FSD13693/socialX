"""Derives analysis fields (sentiment, relevance, abuse, SLA) for interactions."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session, joinedload

from app.models import (
    CustomerRecord,
    Interaction,
    ListeningEntity,
    Response,
    Ticket,
    TicketInteraction,
)
from app.text_analysis import (
    abuse_category,
    analyze_sentiment,
    detect_language,
    detect_themes,
    find_abuse,
    first_match,
    is_spam,
    mask_words,
)
from app.workspace_config import all_abuse_words, get_config

CHANNEL_CODES = {
    "twitter": "X",
    "instagram": "IG",
    "facebook": "FB",
    "linkedin": "in",
    "youtube": "YT",
}
KIND_LABELS = {
    "comment": "Comment",
    "message": "Direct message",
    "mention": "Mention",
    "review": "Review",
    "post": "Post",
}
ENTITY_LABELS = {
    "brand": "Brand",
    "leadership": "Leadership",
    "hashtag": "Hashtag",
    "competitor": "Competitor",
}
OPEN_STATUSES = ("open", "in_progress", "pending")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class Context:
    entities: list[ListeningEntity]
    abuse_words: list[str]
    abuse_cfg: dict[str, Any]
    noise: dict[str, Any]
    sla_minutes: int
    blocked_customer_ids: set
    feedback: dict = field(default_factory=dict)
    now: datetime = field(default_factory=utcnow)

    @property
    def leadership(self) -> list[ListeningEntity]:
        return [item for item in self.entities if item.entity_type == "leadership"]


def build_context(db: Session) -> Context:
    entities = db.query(ListeningEntity).filter_by(is_active=True).all()
    blocked = {
        row.customer_id
        for row in db.query(CustomerRecord.customer_id).filter_by(
            kind="flag", title="blocked"
        )
    }
    return Context(
        entities=entities,
        abuse_words=all_abuse_words(db),
        abuse_cfg=get_config(db, "abuse"),
        noise=get_config(db, "noise_filter"),
        sla_minutes=int(get_config(db, "sla")["first_response_minutes"]),
        blocked_customer_ids=blocked,
        feedback={
            entry["interaction_id"]: bool(entry.get("should_keep"))
            for entry in get_config(db, "relevance_feedback")
            if isinstance(entry, dict) and entry.get("interaction_id")
        },
    )


def thread_state(db: Session, interactions: list[Interaction]) -> dict:
    """Map interaction id -> {ticket, replied_at} using two batched queries."""
    ids = [item.id for item in interactions]
    state = {item.id: {"ticket": None, "replied_at": None} for item in interactions}
    if not ids:
        return state
    links = (
        db.query(TicketInteraction.interaction_id, Ticket)
        .join(Ticket, Ticket.id == TicketInteraction.ticket_id)
        .options(joinedload(Ticket.assigned_agent))
        .filter(TicketInteraction.interaction_id.in_(ids))
        .all()
    )
    tickets = {}
    for interaction_id, ticket in links:
        state[interaction_id]["ticket"] = ticket
        tickets[ticket.id] = ticket
    if tickets:
        replies: dict = {}
        for row in (
            db.query(Response)
            .filter(Response.ticket_id.in_(list(tickets)), Response.status == "published")
            .all()
        ):
            replies.setdefault(row.ticket_id, []).append(row)
        for item in interactions:
            ticket = state[item.id]["ticket"]
            if ticket is None:
                continue
            sent = [
                row.sent_at
                for row in replies.get(ticket.id, [])
                if row.sent_at
                and (
                    row.responding_to_interaction_id == item.id
                    or row.sent_at >= item.captured_at
                )
            ]
            state[item.id]["replied_at"] = min(sent) if sent else None
    return state


def score_relevance(
    ctx: Context, interaction: Interaction, text: str, sentiment: str, themes: list[str]
) -> tuple[float, str, list[str]]:
    if not ctx.entities:
        return 1.0, "No listening rules configured", []
    owned = bool((interaction.platform_metadata or {}).get("business_account_id"))
    if owned or interaction.interaction_type in {"message", "review"}:
        return 0.95, "Direct engagement on your own channel", []
    if is_spam(text):
        return 0.21, "Spam / engagement bait", []
    matched: list[tuple[ListeningEntity, str]] = []
    excluded: tuple[str, str] | None = None
    for entity in ctx.entities:
        include = first_match(text, entity.include_terms or [])
        if not include:
            continue
        blocked = first_match(text, entity.exclude_terms or [])
        if blocked:
            excluded = (include, blocked)
            continue
        matched.append((entity, include))
    if matched:
        entity, term = matched[0]
        if text.count("#") >= 5:
            return 0.12, "Hashtag stuffing, no brand opinion", [entity.name]
        score = 0.6
        if sentiment != "neutral":
            score += 0.25
        if themes:
            score += 0.05
        if entity.entity_type in {"brand", "leadership"}:
            score += 0.05
        if ctx.noise.get("require_sentiment") and sentiment == "neutral" and not themes:
            score = min(score, 0.45)
            why = f"{ENTITY_LABELS.get(entity.entity_type, 'Tracked')} mention without an opinion"
        else:
            why = (
                f"{ENTITY_LABELS.get(entity.entity_type, 'Tracked')} “{term}” · "
                f"{sentiment.title()}"
            )
        return round(min(score, 0.99), 2), why, [item.name for item, _ in matched]
    if excluded:
        return 0.08, f"Matched “{excluded[0]}” but excluded context “{excluded[1]}”", []
    return 0.12, "No tracked term matched", []


def sla_state(ctx: Context, interaction: Interaction, replied_at: datetime | None) -> dict:
    if replied_at is not None:
        return {"label": "Replied", "tone": "ok", "minutes_left": None, "breached": False}
    if interaction.interaction_type == "post":
        return {"label": "—", "tone": "muted", "minutes_left": None, "breached": False}
    deadline = interaction.captured_at + timedelta(minutes=ctx.sla_minutes)
    minutes = int((deadline - ctx.now).total_seconds() // 60)
    if minutes < 0:
        over = -minutes
        if over < 120:
            label = f"Breached {over}m"
        elif over < 2880:
            label = f"Breached {over // 60}h"
        else:
            label = f"Breached {over // 1440}d"
        return {"label": label, "tone": "breach", "minutes_left": minutes, "breached": True}
    label = f"{minutes}m left" if minutes < 120 else f"{minutes // 60}h left"
    tone = "breach" if minutes <= 15 else "warn" if minutes <= 60 else "muted"
    return {"label": label, "tone": tone, "minutes_left": minutes, "breached": False}


def enrich(ctx: Context, interaction: Interaction, state: dict) -> dict[str, Any]:
    text = interaction.content or ""
    sentiment, confidence = analyze_sentiment(text)
    themes = detect_themes(text)
    leadership = [
        entity.name
        for entity in ctx.leadership
        if first_match(text, entity.include_terms or [])
        and not first_match(text, entity.exclude_terms or [])
    ]
    hit = find_abuse(text, ctx.abuse_words)
    category = abuse_category(text, interaction.is_public, bool(leadership))
    if category is None and hit:
        category = (
            "private"
            if not interaction.is_public
            else "leadership"
            if leadership
            else "profanity"
        )
    if category is None and is_spam(text):
        category = "spam"
    action = ctx.abuse_cfg["actions"].get(category) if category else None
    blocked = interaction.customer_id in ctx.blocked_customer_ids
    hidden = blocked or bool(action and action.startswith("hide"))
    display_text = mask_words(text, [hit]) if hit and action == "mask" else text
    relevance, why, matched = score_relevance(ctx, interaction, text, sentiment, themes)
    threshold = int(ctx.noise.get("threshold", 70)) / 100
    hits = [
        entity
        for entity in ctx.entities
        if first_match(text, entity.include_terms or [])
        and not first_match(text, entity.exclude_terms or [])
    ]
    own_channel = bool((interaction.platform_metadata or {}).get("business_account_id")) or (
        interaction.interaction_type in {"message", "review"}
    )
    competitor_only = bool(hits) and not own_channel and all(
        entity.entity_type == "competitor" for entity in hits
    )
    ticket = state.get("ticket")
    replied_at = state.get("replied_at")
    return {
        "sentiment": sentiment,
        "sentiment_score": confidence,
        "themes": themes,
        "leadership": leadership,
        "language": detect_language(text),
        "abuse": {
            "category": category,
            "action": action,
            "hit": hit,
            "hidden": hidden,
            "blocked_customer": blocked,
        },
        "display_text": display_text,
        "relevance": {
            "score": relevance,
            "why": why,
            "matched": matched,
            "kept": ctx.feedback.get(str(interaction.id), relevance >= threshold),
            "corrected": str(interaction.id) in ctx.feedback,
            "competitor_only": competitor_only,
        },
        "sla": sla_state(ctx, interaction, replied_at),
        "replied": replied_at is not None,
        "ticket": (
            {
                "id": str(ticket.id),
                "number": ticket.ticket_number,
                "status": ticket.status,
                "priority": ticket.priority,
                "assigned_to_id": str(ticket.assigned_to_agent_id)
                if ticket.assigned_to_agent_id
                else None,
                "assigned_to": ticket.assigned_agent.username
                if ticket.assigned_agent
                else None,
            }
            if ticket
            else None
        ),
        "channel_code": CHANNEL_CODES.get(
            interaction.platform.name, interaction.platform.name[:2].upper()
        ),
        "kind_label": KIND_LABELS.get(
            interaction.interaction_type, interaction.interaction_type.title()
        ),
    }
