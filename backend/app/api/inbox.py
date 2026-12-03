"""Inbox workspace: queue, conversation, customer 360, actions and drafting aids."""

import re
from datetime import datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.api.tickets import create_ticket_for_interaction
from app.database import get_db
from app.enrichment import (
    OPEN_STATUSES,
    build_context,
    enrich,
    thread_state,
    utcnow,
)
from app.guard import check_content
from app.models import (
    Customer,
    CustomerLink,
    CustomerRecord,
    Interaction,
    InternalNote,
    Platform,
    Response,
    Ticket,
    TicketInteraction,
    User,
    UserProfile,
)
from app.permissions import has_capability, require_capability
from app.security import get_current_user
from app.text_analysis import extract_order_ids, mask_words
from app.utils import create_audit
from app.workspace_config import get_config, set_config

router = APIRouter()

TONES = ("Empathetic", "Formal", "Friendly", "Concise")
RESOLVED = {"resolved", "closed"}


# --------------------------------------------------------------------------- helpers
def customer_group(db: Session, customer_id: UUID) -> set[UUID]:
    link = db.get(CustomerLink, customer_id)
    primary = link.primary_customer_id if link else customer_id
    ids = {primary}
    ids.update(
        row.customer_id
        for row in db.query(CustomerLink.customer_id).filter_by(
            primary_customer_id=primary
        )
    )
    return ids


def short_number(value: int) -> str:
    return f"{value / 1000:.1f}k".replace(".0k", "k") if value >= 1000 else str(value)


def initials(name: str) -> str:
    parts = [part for part in re.split(r"[\s@._-]+", name or "") if part]
    return ("".join(part[0] for part in parts[:2]) or "?").upper()


def record_data(row: CustomerRecord) -> dict:
    return {
        "id": str(row.id),
        "customer_id": str(row.customer_id),
        "kind": row.kind,
        "title": row.title,
        "detail": row.detail,
        "amount": row.amount,
        "status": row.status,
        "occurred_at": row.occurred_at,
        "created_at": row.created_at,
    }


def agent_can_see(user: User, ticket: Ticket | None) -> bool:
    return not (
        user.role == "agent"
        and ticket is not None
        and ticket.assigned_to_agent_id not in {None, user.id}
    )


def queue_item(it: Interaction, info: dict) -> dict:
    language = info["language"]
    return {
        "id": str(it.id),
        "platform": it.platform.name,
        "platform_label": it.platform.display_name,
        "channel_code": info["channel_code"],
        "customer": {
            "id": str(it.customer_id),
            "name": it.customer.display_name or "Unknown",
            "avatar": it.customer.avatar_url,
        },
        "interaction_type": it.interaction_type,
        "kind_label": info["kind_label"],
        "text": info["display_text"],
        "captured_at": it.captured_at,
        "sentiment": info["sentiment"],
        "themes": info["themes"],
        "leadership": info["leadership"],
        "language": None if language == "English" else language,
        "sla": info["sla"],
        "replied": info["replied"],
        "ticket": info["ticket"],
        "abuse": info["abuse"],
        "relevance": info["relevance"],
    }


def compute_queue(
    db: Session,
    user: User,
    search: str | None = None,
    platform: str | None = None,
    include_hidden: bool = False,
):
    interactions = (
        db.query(Interaction)
        .options(joinedload(Interaction.platform), joinedload(Interaction.customer))
        .order_by(Interaction.captured_at.desc())
        .limit(800)
        .all()
    )
    ctx = build_context(db)
    state = thread_state(db, interactions)
    discard_irrelevant = ctx.noise.get("discard_irrelevant") and bool(ctx.entities)
    day_start = datetime.combine(ctx.now.date(), datetime.min.time())
    needle = (search or "").strip().lower()
    record_customers: set = set()
    ticket_matches: set = set()
    if needle:
        like = f"%{needle}%"
        record_customers = {
            row.customer_id
            for row in db.query(CustomerRecord.customer_id).filter(
                or_(
                    func.lower(CustomerRecord.title).like(like),
                    func.lower(func.coalesce(CustomerRecord.detail, "")).like(like),
                )
            )
        }
        ticket_matches = {
            row.id
            for row in db.query(Ticket.id).filter(
                func.lower(Ticket.ticket_number).like(like)
            )
        }
    rows: list[dict] = []
    hidden_today = irrelevant = 0
    for it in interactions:
        st = state[it.id]
        if not agent_can_see(user, st["ticket"]):
            continue
        info = enrich(ctx, it, st)
        if info["abuse"]["hidden"]:
            if it.captured_at >= day_start:
                hidden_today += 1
            if not include_hidden:
                continue
        elif info["relevance"]["competitor_only"]:
            continue  # market intelligence for Insights, not a conversation to answer
        elif discard_irrelevant and not info["relevance"]["kept"]:
            irrelevant += 1
            if not include_hidden:
                continue
        if platform and it.platform.name != platform.lower():
            continue
        if needle:
            haystack = " ".join(
                [
                    (it.content or "").lower(),
                    (it.customer.display_name or "").lower(),
                    (it.customer.platform_user_id or "").lower(),
                    info["ticket"]["number"].lower() if info["ticket"] else "",
                ]
            )
            hit = (
                needle in haystack
                or it.customer_id in record_customers
                or (st["ticket"] is not None and st["ticket"].id in ticket_matches)
            )
            if not hit:
                continue
        rows.append(queue_item(it, info))

    def risk(row: dict):
        sla = row["sla"]
        if row["replied"] or sla["minutes_left"] is None:
            return (2, 0, -row["captured_at"].timestamp())
        if sla["minutes_left"] < -480:  # stale: long overdue, keep behind live work
            return (1, 0, -row["captured_at"].timestamp())
        return (0, sla["minutes_left"], 0)

    rows.sort(key=risk)
    return rows, {"irrelevant_filtered": irrelevant, "abusive_hidden_today": hidden_today}


def tab_rows(rows: list[dict], tab: str, user: User) -> list[dict]:
    if tab == "negative":
        return [row for row in rows if row["sentiment"] == "negative"]
    if tab == "leadership":
        return [row for row in rows if row["leadership"]]
    if tab == "unassigned":
        return [
            row
            for row in rows
            if not row["ticket"] or not row["ticket"]["assigned_to_id"]
        ]
    if tab == "mine":
        return [
            row
            for row in rows
            if row["ticket"] and row["ticket"]["assigned_to_id"] == str(user.id)
        ]
    return rows


# --------------------------------------------------------------------------- queue
@router.get("/queue")
def queue(
    tab: str = Query("all", pattern="^(all|negative|leadership|unassigned|mine)$"),
    search: str | None = Query(None, max_length=200),
    platform: str | None = None,
    include_hidden: bool = False,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows, guards = compute_queue(db, user, search, platform, include_hidden)
    counts = {
        name: len(tab_rows(rows, name, user))
        for name in ("all", "negative", "leadership", "unassigned", "mine")
    }
    selected = tab_rows(rows, tab, user)
    platforms = [
        {"name": row.name, "display_name": row.display_name}
        for row in db.query(Platform).filter_by(is_active=True).order_by(Platform.name)
    ]
    return {
        "data": selected[offset : offset + limit],
        "total": len(selected),
        "counts": counts,
        "guards": guards,
        "platforms": platforms,
        "sorted_by": "SLA risk",
        "limit": limit,
        "offset": offset,
    }


@router.get("/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    from app.models import ResponseApproval
    from app.permissions import role_rank

    rows, guards = compute_queue(db, user)
    awaiting = sum(1 for row in rows if not row["replied"] and row["sla"]["label"] != "—")
    pending = 0
    if has_capability(db, user, "approve"):
        pending = sum(
            1
            for item in db.query(ResponseApproval).filter_by(decision="pending")
            if role_rank(user.role) >= role_rank(item.required_role)
        )
    return {"awaiting_reply": awaiting, "pending_approvals": pending, **guards}


# ---------------------------------------------------------------------- conversation
def message_payload(it: Interaction, info: dict) -> dict:
    abuse = info["abuse"]
    text = it.content or ""
    return {
        "id": str(it.id),
        "type": "customer",
        "author": it.customer.display_name or "Customer",
        "handle": it.customer.platform_user_id,
        "platform": it.platform.name,
        "platform_label": it.platform.display_name,
        "channel_code": info["channel_code"],
        "kind_label": info["kind_label"],
        "text": info["display_text"],
        "original_text": text,
        "language": info["language"],
        "sentiment": info["sentiment"],
        "timestamp": it.captured_at,
        "hidden": abuse["hidden"],
        "abuse_category": abuse["category"],
        "masked_text": mask_words(text, [abuse["hit"]]) if abuse["hit"] else text,
    }


def duplicate_suggestions(
    db: Session, customer: Customer, text: str, enabled: bool
) -> list[dict]:
    if not enabled:
        return []
    group = customer_group(db, customer.id)
    dismissed = {
        tuple(sorted(item))
        for item in get_config(db, "dismissed_merges")
        if isinstance(item, list)
    }
    base_name = re.sub(r"[^a-z0-9 ]", "", (customer.display_name or "").lower()).strip()
    base_handle = re.sub(r"[^a-z]", "", (customer.platform_user_id or "").lower())
    base_orders = set(extract_order_ids(text))
    contact = {
        row.title: (row.detail or "").lower()
        for row in db.query(CustomerRecord).filter(
            CustomerRecord.customer_id.in_(group), CustomerRecord.kind == "contact"
        )
    }
    suggestions = []
    for other in (
        db.query(Customer)
        .options(joinedload(Customer.platform))
        .filter(Customer.id.notin_(group))
        .all()
    ):
        pair = tuple(sorted([str(customer.id), str(other.id)]))
        if pair in dismissed:
            continue
        if db.get(CustomerLink, other.id) is not None:
            continue
        other_name = re.sub(r"[^a-z0-9 ]", "", (other.display_name or "").lower()).strip()
        other_handle = re.sub(r"[^a-z]", "", (other.platform_user_id or "").lower())
        score, reasons = 0, []
        if base_name and base_name == other_name:
            score += 55
            reasons.append("name")
        elif base_name and other_name and set(base_name.split()) & set(other_name.split()):
            overlap = len(set(base_name.split()) & set(other_name.split()))
            if overlap >= 2:
                score += 40
                reasons.append("name")
        if base_handle and other_handle and (
            base_handle == other_handle
            or base_handle in other_handle
            or other_handle in base_handle
        ) and min(len(base_handle), len(other_handle)) >= 4:
            score += 35
            reasons.append("handle")
        other_text = " ".join(
            row.content or ""
            for row in db.query(Interaction.content)
            .filter(Interaction.customer_id == other.id)
            .limit(20)
        )
        if base_orders and base_orders & set(extract_order_ids(other_text)):
            score += 30
            reasons.append("order ID")
        other_contact = {
            row.title: (row.detail or "").lower()
            for row in db.query(CustomerRecord).filter(
                CustomerRecord.customer_id == other.id, CustomerRecord.kind == "contact"
            )
        }
        for key in ("email", "phone"):
            if contact.get(key) and contact.get(key) == other_contact.get(key):
                score += 40
                reasons.append(key)
        if contact.get("city") and contact.get("city") == other_contact.get("city"):
            score += 8
            reasons.append("city")
        if score >= 60:
            latest = (
                db.query(Interaction)
                .filter(Interaction.customer_id == other.id)
                .order_by(Interaction.captured_at.desc())
                .first()
            )
            suggestions.append(
                {
                    "customer_id": str(other.id),
                    "name": other.display_name or other.platform_user_id,
                    "handle": other.platform_user_id,
                    "platform": other.platform.name if other.platform else None,
                    "match_percent": min(99, score),
                    "reasons": reasons,
                    "latest_text": (latest.content or "")[:160] if latest else "",
                    "latest_at": latest.captured_at if latest else None,
                }
            )
    suggestions.sort(key=lambda item: -item["match_percent"])
    return suggestions[:3]


@router.get("/interactions/{interaction_id}")
def conversation(
    interaction_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = (
        db.query(Interaction)
        .options(joinedload(Interaction.platform), joinedload(Interaction.customer))
        .filter(Interaction.id == interaction_id)
        .one_or_none()
    )
    if it is None:
        raise HTTPException(status_code=404, detail="Interaction not found")
    ctx = build_context(db)
    state = thread_state(db, [it])
    ticket = state[it.id]["ticket"]
    if not agent_can_see(user, ticket):
        raise HTTPException(status_code=403, detail="Ticket is assigned to another agent")
    info = enrich(ctx, it, state[it.id])

    thread = [it]
    if ticket is not None:
        thread = [
            link.interaction
            for link in db.query(TicketInteraction)
            .options(
                joinedload(TicketInteraction.interaction).joinedload(Interaction.platform),
                joinedload(TicketInteraction.interaction).joinedload(Interaction.customer),
            )
            .filter(TicketInteraction.ticket_id == ticket.id)
            .order_by(TicketInteraction.sequence_number)
        ]
    thread_state_map = thread_state(db, thread)
    messages = [
        message_payload(item, enrich(ctx, item, thread_state_map[item.id]))
        for item in thread
    ]

    # Abusive replies hidden under the same post/comment are shown as a hidden card.
    parent_ids = {
        it.platform_interaction_id,
        (it.platform_metadata or {}).get("parent_id"),
    } - {None}
    known = {item.id for item in thread}
    for candidate in (
        db.query(Interaction)
        .options(joinedload(Interaction.platform), joinedload(Interaction.customer))
        .filter(Interaction.platform_id == it.platform_id, Interaction.id.notin_(known))
        .order_by(Interaction.captured_at.desc())
        .limit(300)
    ):
        if (candidate.platform_metadata or {}).get("parent_id") in parent_ids:
            cinfo = enrich(ctx, candidate, {"ticket": None, "replied_at": None})
            if cinfo["abuse"]["hidden"]:
                messages.append(message_payload(candidate, cinfo))

    replies: list[Response] = []
    drafts: list[dict] = []
    if ticket is not None:
        from app.models import ResponseApproval

        for row in (
            db.query(Response)
            .options(joinedload(Response.agent))
            .filter(Response.ticket_id == ticket.id)
            .order_by(Response.created_at)
        ):
            if row.status == "published":
                replies.append(row)
                continue
            approval = (
                db.query(ResponseApproval)
                .filter_by(response_id=row.id)
                .order_by(ResponseApproval.created_at.desc())
                .first()
            )
            drafts.append(
                {
                    "id": str(row.id),
                    "content": row.content,
                    "status": row.status,
                    "agent": row.agent.username,
                    "error_message": row.error_message,
                    "responding_to_interaction_id": str(row.responding_to_interaction_id),
                    "response_type": row.response_type,
                    "created_at": row.created_at,
                    "approval_reason": approval.reason if approval else None,
                    "coaching_note": approval.coaching_note
                    if approval and approval.decision == "returned"
                    else None,
                }
            )
    for row in replies:
        messages.append(
            {
                "id": str(row.id),
                "type": "agent",
                "author": row.agent.username,
                "text": row.content,
                "timestamp": row.sent_at,
                "private": row.is_private_message,
            }
        )
    for note in (
        db.query(InternalNote)
        .options(joinedload(InternalNote.author))
        .filter(InternalNote.interaction_id.in_([item.id for item in thread]))
    ):
        messages.append(
            {
                "id": str(note.id),
                "type": "note",
                "author": note.author.username if note.author else "Unknown",
                "text": note.content,
                "timestamp": note.created_at,
            }
        )
    messages.sort(key=lambda item: item["timestamp"] or datetime.min)

    customer = it.customer
    followers = customer.follower_count or 0
    open_commitments = (
        db.query(CustomerRecord)
        .filter(
            CustomerRecord.customer_id.in_(customer_group(db, customer.id)),
            CustomerRecord.kind == "commitment",
            func.lower(func.coalesce(CustomerRecord.status, "")).notin_(
                ["done", "fulfilled", "resolved", "closed"]
            ),
        )
        .count()
    )
    chips = []
    if info["sentiment"] != "neutral":
        chips.append(
            {
                "tone": info["sentiment"],
                "text": f"{info['sentiment'].title()} · {info['sentiment_score']:.2f}",
            }
        )
    chips.extend({"tone": "neutral", "text": theme.title()} for theme in info["themes"][:3])
    if open_commitments:
        chips.append(
            {"tone": "negative", "text": f"{open_commitments} open commitment{'s' if open_commitments != 1 else ''}"}
        )
    if followers >= 1000:
        chips.append({"tone": "neutral", "text": f"Reach: {short_number(followers)} followers"})
    if info["leadership"]:
        chips.append({"tone": "warn", "text": "Leadership: " + ", ".join(info["leadership"])})

    limit = it.platform.max_message_length
    return {
        "interaction": queue_item(it, info),
        "customer": {
            "id": str(customer.id),
            "name": customer.display_name or "Unknown",
            "handle": customer.platform_user_id,
            "avatar": customer.avatar_url,
            "followers": followers,
            "profile_url": customer.profile_url,
            "initials": initials(customer.display_name or ""),
        },
        "ticket": info["ticket"],
        "post_url": it.post_url,
        "chips": chips,
        "messages": messages,
        "drafts": drafts,
        "max_length": limit,
        "can_reply": it.interaction_type in {"message", "comment"}
        and it.platform.name in {"facebook", "instagram"},
        "reply_mode": "private" if it.interaction_type == "message" else "public",
        "duplicates": duplicate_suggestions(
            db, customer, it.content or "", bool(ctx.noise.get("detect_aliases"))
        ),
    }


# -------------------------------------------------------------------------- actions
class NotePayload(BaseModel):
    content: str = Field(min_length=1, max_length=5000)


class AssignPayload(BaseModel):
    user_id: UUID | None = None


class ClosePayload(BaseModel):
    resolution_summary: str = Field(min_length=1, max_length=10000)


class EscalatePayload(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


def interaction_or_404(db: Session, interaction_id: UUID) -> Interaction:
    it = db.get(Interaction, interaction_id)
    if it is None:
        raise HTTPException(status_code=404, detail="Interaction not found")
    return it


def ticket_for(db: Session, it: Interaction, user: User, create: bool = True) -> Ticket:
    link = db.query(TicketInteraction).filter_by(interaction_id=it.id).first()
    if link is not None:
        ticket = db.get(Ticket, link.ticket_id)
        if not agent_can_see(user, ticket):
            raise HTTPException(status_code=403, detail="Ticket is assigned to another agent")
        return ticket
    if not create:
        raise HTTPException(status_code=404, detail="No ticket linked to this interaction")
    return create_ticket_for_interaction(db, it)


@router.post("/interactions/{interaction_id}/notes", status_code=201)
def add_note(
    interaction_id: UUID,
    payload: NotePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = interaction_or_404(db, interaction_id)
    if db.query(TicketInteraction).filter_by(interaction_id=it.id).first():
        ticket_for(db, it, user, create=False)  # enforces agent visibility
    note = InternalNote(interaction_id=it.id, author_id=user.id, content=payload.content.strip())
    db.add(note)
    create_audit(db, request, user, "interaction.note_added", "interaction", it.id)
    db.commit()
    return {"id": str(note.id), "created_at": note.created_at}


@router.post("/interactions/{interaction_id}/assign")
def assign(
    interaction_id: UUID,
    payload: AssignPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = interaction_or_404(db, interaction_id)
    target_id = payload.user_id or user.id
    if user.role == "agent" and target_id != user.id:
        raise HTTPException(status_code=403, detail="Agents can only assign to themselves")
    assignee = db.get(User, target_id)
    if assignee is None or not assignee.is_active:
        raise HTTPException(status_code=400, detail="Assignee must be an active user")
    if not has_capability(db, assignee, "reply"):
        raise HTTPException(status_code=400, detail="Assignee's role cannot reply to customers")
    profile = db.get(UserProfile, assignee.id)
    if profile and profile.max_open_tickets:
        open_count = (
            db.query(func.count(Ticket.id))
            .filter(
                Ticket.assigned_to_agent_id == assignee.id,
                Ticket.status.in_(OPEN_STATUSES),
            )
            .scalar()
        )
        if open_count >= profile.max_open_tickets:
            raise HTTPException(
                status_code=409,
                detail=f"{assignee.username} is at the maximum of {profile.max_open_tickets} open tickets",
            )
    ticket = ticket_for(db, it, user)
    old = ticket.assigned_to_agent_id
    ticket.assigned_to_agent_id = assignee.id
    create_audit(
        db, request, user, "ticket.assigned", "ticket", ticket.id,
        old_values={"assigned_to": str(old) if old else None},
        new_values={"assigned_to": str(assignee.id)},
    )
    db.commit()
    return {"ticket_id": str(ticket.id), "assigned_to": assignee.username}


@router.post("/interactions/{interaction_id}/escalate")
def escalate(
    interaction_id: UUID,
    payload: EscalatePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = interaction_or_404(db, interaction_id)
    ticket = ticket_for(db, it, user)
    ticket.priority = "urgent"
    if ticket.status == "open":
        ticket.status = "in_progress"
    lead = (
        db.query(User)
        .filter(User.role == "team_leader", User.is_active.is_(True), User.id != user.id)
        .order_by(User.created_at)
        .first()
    )
    if lead is not None:
        ticket.assigned_to_team_lead_id = lead.id
    reason = (payload.reason or "").strip()
    db.add(
        InternalNote(
            interaction_id=it.id,
            author_id=user.id,
            content=f"Escalated to {lead.username if lead else 'supervisors'}"
            + (f": {reason}" if reason else "."),
        )
    )
    create_audit(db, request, user, "ticket.escalated", "ticket", ticket.id)
    db.commit()
    return {
        "ticket_id": str(ticket.id),
        "priority": ticket.priority,
        "escalated_to": lead.username if lead else None,
    }


@router.post("/interactions/{interaction_id}/close")
def close(
    interaction_id: UUID,
    payload: ClosePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = interaction_or_404(db, interaction_id)
    ticket = ticket_for(db, it, user)
    ticket.status = "resolved"
    ticket.resolved_at = ticket.resolved_at or utcnow()
    ticket.resolution_summary = payload.resolution_summary.strip()
    create_audit(db, request, user, "ticket.resolved", "ticket", ticket.id,
                 new_values={"resolution_summary": ticket.resolution_summary})
    db.commit()
    return {"ticket_id": str(ticket.id), "status": ticket.status}


# ------------------------------------------------------------------ same-person links
class MergePayload(BaseModel):
    primary_customer_id: UUID
    secondary_customer_id: UUID


@router.post("/duplicates/merge")
def merge_profiles(
    payload: MergePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    primary = db.get(Customer, payload.primary_customer_id)
    secondary = db.get(Customer, payload.secondary_customer_id)
    if primary is None or secondary is None or primary.id == secondary.id:
        raise HTTPException(status_code=400, detail="Choose two different customers")
    root = db.get(CustomerLink, primary.id)
    root_id = root.primary_customer_id if root else primary.id
    group = customer_group(db, secondary.id)
    for member in group:
        link = db.get(CustomerLink, member)
        if link is None and member != root_id:
            db.add(CustomerLink(customer_id=member, primary_customer_id=root_id))
        elif link is not None:
            link.primary_customer_id = root_id
    create_audit(
        db, request, user, "customer.profiles_linked", "customer", root_id,
        new_values={"linked": str(secondary.id)},
    )
    db.commit()
    return {"primary_customer_id": str(root_id), "linked": sorted(str(i) for i in group)}


@router.post("/duplicates/dismiss")
def dismiss_duplicate(
    payload: MergePayload,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    pair = sorted([str(payload.primary_customer_id), str(payload.secondary_customer_id)])
    dismissed = get_config(db, "dismissed_merges")
    if pair not in dismissed:
        dismissed.append(pair)
        set_config(db, "dismissed_merges", dismissed)
        db.commit()
    return {"dismissed": pair}


# ------------------------------------------------------------------------ customer 360
@router.get("/customers/{customer_id}/profile")
def customer_profile(
    customer_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    customer = (
        db.query(Customer)
        .options(joinedload(Customer.platform))
        .filter(Customer.id == customer_id)
        .one_or_none()
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    ids = customer_group(db, customer.id)
    members = (
        db.query(Customer).options(joinedload(Customer.platform)).filter(Customer.id.in_(ids)).all()
    )
    interactions = (
        db.query(Interaction)
        .options(joinedload(Interaction.platform))
        .filter(Interaction.customer_id.in_(ids))
        .order_by(Interaction.captured_at.desc())
        .all()
    )
    tickets = (
        db.query(Ticket)
        .options(joinedload(Ticket.platform))
        .filter(Ticket.customer_id.in_(ids))
        .order_by(Ticket.opened_at.desc())
        .all()
    )
    records = (
        db.query(CustomerRecord)
        .filter(CustomerRecord.customer_id.in_(ids))
        .order_by(CustomerRecord.created_at.desc())
        .all()
    )
    ticket_ids = [item.id for item in tickets]
    published = (
        db.query(Response)
        .filter(Response.ticket_id.in_(ticket_ids or [None]), Response.status == "published")
        .all()
    )
    contact = {row.title: row.detail for row in records if row.kind == "contact"}
    blocked = any(row.kind == "flag" and row.title == "blocked" for row in records)

    ctx = build_context(db)
    timeline = []
    for item in interactions[:40]:
        info = enrich(ctx, item, {"ticket": None, "replied_at": None})
        timeline.append(
            {
                "channel": info["channel_code"],
                "what": f"{info['kind_label']} · {item.platform.display_name}",
                "detail": (info["display_text"] or "")[:140],
                "sentiment": info["sentiment"],
                "at": item.captured_at,
                "tone": "interaction",
            }
        )
    for row in published:
        timeline.append(
            {
                "channel": "Reply",
                "what": "Team reply published",
                "detail": row.content[:140],
                "sentiment": None,
                "at": row.sent_at,
                "tone": "reply",
            }
        )
    for row in records:
        if row.kind in {"order", "commitment"}:
            timeline.append(
                {
                    "channel": "Order" if row.kind == "order" else "Promise",
                    "what": row.title,
                    "detail": " · ".join(filter(None, [row.detail, row.amount, row.status])),
                    "sentiment": None,
                    "at": row.occurred_at or row.created_at,
                    "tone": row.kind,
                }
            )
    timeline.sort(key=lambda item: item["at"] or datetime.min, reverse=True)

    since = " · ".join(
        filter(
            None,
            [
                contact.get("city"),
                f"since {customer.first_interaction_at.year}" if customer.first_interaction_at else None,
            ],
        )
    )
    return {
        "customer": {
            "id": str(customer.id),
            "name": customer.display_name or "Unknown",
            "initials": initials(customer.display_name or ""),
            "avatar": customer.avatar_url,
            "subtitle": since,
            "contact": contact,
            "blocked": blocked,
            "profile_url": customer.profile_url,
        },
        "handles": [
            {
                "customer_id": str(item.id),
                "platform": item.platform.name if item.platform else None,
                "handle": item.platform_user_id,
                "name": item.display_name,
            }
            for item in members
        ],
        "stats": {
            "contacts": len(interactions),
            "channels": len({item.platform_id for item in interactions}),
            "open_tickets": sum(1 for item in tickets if item.status in OPEN_STATUSES),
            "followers": max([item.follower_count or 0 for item in members] or [0]),
        },
        "commitments": [record_data(row) for row in records if row.kind == "commitment"],
        "orders": [record_data(row) for row in records if row.kind == "order"],
        "timeline": timeline[:40],
        "tickets": [
            {
                "id": str(item.id),
                "number": item.ticket_number,
                "channel": item.platform.display_name,
                "status": item.status,
                "subject": item.subject,
                "priority": item.priority,
                "opened_at": item.opened_at,
            }
            for item in tickets
        ],
    }


class RecordPayload(BaseModel):
    kind: str = Field(pattern="^(order|commitment|contact)$")
    title: str = Field(min_length=1, max_length=255)
    detail: str | None = Field(default=None, max_length=2000)
    amount: str | None = Field(default=None, max_length=50)
    status: str | None = Field(default=None, max_length=100)
    occurred_at: datetime | None = None


class QuickAddPayload(BaseModel):
    value: str = Field(min_length=1, max_length=255)


@router.post("/customers/{customer_id}/records", status_code=201)
def add_record(
    customer_id: UUID,
    payload: RecordPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    row = CustomerRecord(
        customer_id=customer_id, created_by=user.id, **payload.model_dump()
    )
    db.add(row)
    create_audit(db, request, user, "customer.record_added", "customer", customer_id)
    db.commit()
    db.refresh(row)
    return record_data(row)


@router.post("/customers/{customer_id}/quick-add", status_code=201)
def quick_add(
    customer_id: UUID,
    payload: QuickAddPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Classify typed text as an email, phone number or order reference."""
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    value = payload.value.strip()
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        kind, title, detail = "contact", "email", value.lower()
    elif re.fullmatch(r"\+?[\d\s-]{9,15}", value):
        kind, title, detail = "contact", "phone", value
    else:
        kind, title, detail = "order", f"Order {value.lstrip('#')}", None
    row = CustomerRecord(
        customer_id=customer_id, kind=kind, title=title, detail=detail, created_by=user.id
    )
    db.add(row)
    create_audit(db, request, user, "customer.record_added", "customer", customer_id)
    db.commit()
    db.refresh(row)
    return record_data(row)


class RecordUpdate(BaseModel):
    status: str | None = Field(default=None, max_length=100)
    detail: str | None = Field(default=None, max_length=2000)


@router.put("/records/{record_id}")
def update_record(
    record_id: UUID,
    payload: RecordUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.get(CustomerRecord, record_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Record not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    db.commit()
    return record_data(row)


@router.delete("/records/{record_id}", status_code=204)
def delete_record(
    record_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.get(CustomerRecord, record_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Record not found")
    db.delete(row)
    db.commit()


@router.post("/customers/{customer_id}/block")
def block_customer(
    customer_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if db.get(Customer, customer_id) is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    existing = (
        db.query(CustomerRecord)
        .filter_by(customer_id=customer_id, kind="flag", title="blocked")
        .first()
    )
    if existing is None:
        db.add(CustomerRecord(customer_id=customer_id, kind="flag", title="blocked", created_by=user.id))
        create_audit(db, request, user, "customer.blocked", "customer", customer_id)
        db.commit()
    return {"blocked": True}


@router.delete("/customers/{customer_id}/block")
def unblock_customer(
    customer_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    db.query(CustomerRecord).filter_by(
        customer_id=customer_id, kind="flag", title="blocked"
    ).delete()
    create_audit(db, request, user, "customer.unblocked", "customer", customer_id)
    db.commit()
    return {"blocked": False}


# ---------------------------------------------------------------------- drafting aids
DRAFT_BODIES = {
    "delivery delay": (
        "we're chasing the delivery update{order} right now and will share a firm date as soon as logistics confirms it.",
        "your order{order} is being prioritised and we'll update you with a confirmed delivery slot shortly.",
    ),
    "refund": (
        "we've started reviewing your refund request{order} and will confirm the next step shortly.",
        "your refund request{order} is with our team and we'll confirm the status shortly.",
    ),
    "product quality": (
        "we'd like to put this right — we'll arrange a repair or replacement{order}.",
        "we're arranging a repair or replacement{order} and will get back to you with the details.",
    ),
    "staff & service": (
        "that isn't the standard we aim for, and we've shared your feedback with the team.",
        "we've escalated your feedback to the store team so it's addressed.",
    ),
}
POSITIVE_BODIES = (
    "thank you so much for the kind words — it means a lot to the whole team!",
    "thanks for the lovely feedback, we're delighted you're happy!",
)
GENERIC_BODIES = (
    "thanks for reaching out — we're looking into this and will get back to you shortly.",
    "thanks for getting in touch. We're checking the details and will update you soon.",
)
INTROS = {
    "Empathetic": "{name}, we're really sorry to hear this —",
    "Formal": "Dear {name}, we apologise for the inconvenience:",
    "Friendly": "Hi {name}!",
    "Concise": "Sorry {name}.",
}
POSITIVE_INTROS = {
    "Empathetic": "{name}, thank you —",
    "Formal": "Dear {name}, thank you:",
    "Friendly": "Hi {name}!",
    "Concise": "Thanks {name}!",
}


@router.get("/interactions/{interaction_id}/templates")
def draft_template(
    interaction_id: UUID,
    tone: str = Query("Empathetic"),
    variant: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("use_drafts")),
):
    if tone not in TONES:
        raise HTTPException(status_code=400, detail="Unsupported tone")
    it = db.query(Interaction).options(
        joinedload(Interaction.customer), joinedload(Interaction.platform)
    ).filter(Interaction.id == interaction_id).one_or_none()
    if it is None:
        raise HTTPException(status_code=404, detail="Interaction not found")
    ctx = build_context(db)
    info = enrich(ctx, it, {"ticket": None, "replied_at": None})
    name = (it.customer.display_name or "there").split()[0].lstrip("@")
    orders = extract_order_ids(it.content or "")
    order = f" #{orders[0]}" if orders else ""
    if info["sentiment"] == "positive":
        intro = POSITIVE_INTROS[tone].format(name=name)
        body = POSITIVE_BODIES[variant % len(POSITIVE_BODIES)]
        label = "Thank you — public"
    else:
        theme = next((item for item in info["themes"] if item in DRAFT_BODIES), None)
        bodies = DRAFT_BODIES.get(theme, GENERIC_BODIES)
        intro = INTROS[tone].format(name=name)
        body = bodies[variant % len(bodies)].format(order=order)
        label = f"{(theme or 'General reply').title()} — {'private' if it.interaction_type == 'message' else 'public'}"
    if tone == "Concise":
        body = body.split(" — ")[0].split(", ")[0].rstrip(".") + "."
    closing = ""
    if it.interaction_type == "comment" and info["sentiment"] != "positive" and tone != "Concise":
        closing = " Please send us your order details by direct message so we can help."
    text = f"{intro} {body}{closing}".replace("  ", " ")
    limit = it.platform.max_message_length
    if limit and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return {"tone": tone, "variant": variant, "text": text, "template": label, "tones": list(TONES)}


class GuardPayload(BaseModel):
    content: str = Field(default="", max_length=63206)
    interaction_id: UUID | None = None


@router.post("/guard/check")
def guard_check(
    payload: GuardPayload,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    interaction = None
    max_length = None
    if payload.interaction_id:
        interaction = (
            db.query(Interaction)
            .options(joinedload(Interaction.customer), joinedload(Interaction.platform))
            .filter(Interaction.id == payload.interaction_id)
            .one_or_none()
        )
        if interaction is not None:
            max_length = interaction.platform.max_message_length
    return check_content(db, user, payload.content, interaction, max_length)
