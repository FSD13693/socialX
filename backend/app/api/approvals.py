"""Supervisor workspace: approvals queue, KPIs and the team live view."""

import statistics
from datetime import datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.api.responses import publish_response
from app.database import get_db
from app.enrichment import OPEN_STATUSES, build_context, enrich, thread_state, utcnow
from app.guard import check_content, enforce_abuse_guard
from app.models import (
    AuditLog,
    CustomerRecord,
    Interaction,
    Response,
    ResponseApproval,
    Ticket,
    TicketInteraction,
    User,
    UserProfile,
)
from app.permissions import require_capability, role_rank
from app.text_analysis import analyze_sentiment, detect_language, sentiment_value
from app.utils import create_audit
from app.workspace_config import ROLE_LABELS

router = APIRouter()


def waiting_minutes(created_at: datetime) -> int:
    return max(0, int((utcnow() - created_at).total_seconds() // 60))


def age_label(minutes: int) -> str:
    return f"{minutes}m" if minutes < 120 else f"{minutes // 60}h"


def visible_approvals(db: Session, user: User) -> list[ResponseApproval]:
    pending = (
        db.query(ResponseApproval)
        .options(
            joinedload(ResponseApproval.response).joinedload(Response.platform),
            joinedload(ResponseApproval.requester),
        )
        .filter_by(decision="pending")
        .order_by(ResponseApproval.created_at)
        .all()
    )
    return [item for item in pending if role_rank(user.role) >= role_rank(item.required_role)]


def approval_summary(db: Session, item: ResponseApproval) -> dict:
    row = item.response
    interaction = db.get(Interaction, row.responding_to_interaction_id)
    customer = interaction.customer if interaction else None
    minutes = waiting_minutes(item.created_at)
    return {
        "id": str(item.id),
        "response_id": str(row.id),
        "agent": item.requester.username,
        "channel": row.platform.display_name,
        "customer": (
            f"{customer.display_name or 'Unknown'} · {customer.platform_user_id}"
            if customer
            else "Unknown"
        ),
        "reason": item.reason,
        "required_role": item.required_role,
        "required_role_label": ROLE_LABELS[item.required_role],
        "age_minutes": minutes,
        "age": age_label(minutes),
        "overdue": minutes > 15,
        "interaction_id": str(interaction.id) if interaction else None,
    }


@router.get("")
def list_pending(
    db: Session = Depends(get_db), user: User = Depends(require_capability("approve"))
):
    return {"data": [approval_summary(db, item) for item in visible_approvals(db, user)]}


def median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def frt_values(db: Session, start: datetime, end: datetime, user_id=None) -> list[float]:
    query = db.query(Ticket.opened_at, Ticket.first_response_at).filter(
        Ticket.first_response_at.is_not(None),
        Ticket.opened_at >= start,
        Ticket.opened_at < end,
    )
    if user_id is not None:
        query = query.filter(Ticket.assigned_to_agent_id == user_id)
    return [
        (responded - opened).total_seconds() / 60
        for opened, responded in query
        if opened and responded
    ]


@router.get("/summary")
def summary(
    db: Session = Depends(get_db), user: User = Depends(require_capability("approve"))
):
    now = utcnow()
    pending = visible_approvals(db, user)
    this_week = median(frt_values(db, now - timedelta(days=7), now + timedelta(days=1)))
    last_week = median(frt_values(db, now - timedelta(days=14), now - timedelta(days=7)))
    delta = round(this_week - last_week, 1) if this_week is not None and last_week is not None else None

    ctx = build_context(db)
    recent = (
        db.query(Interaction)
        .options(joinedload(Interaction.platform), joinedload(Interaction.customer))
        .filter(Interaction.captured_at >= now - timedelta(days=7))
        .all()
    )
    state = thread_state(db, recent)
    day_start = datetime.combine(now.date(), datetime.min.time())
    breached: dict[str, int] = {}
    hidden_today = 0
    for item in recent:
        info = enrich(ctx, item, state[item.id])
        if info["abuse"]["hidden"]:
            if item.captured_at >= day_start:
                hidden_today += 1
            continue
        if info["sla"]["breached"]:
            breached[item.platform.display_name] = breached.get(item.platform.display_name, 0) + 1
    top_channel = max(breached, key=breached.get) if breached else None
    drafts_stopped = (
        db.query(func.count(AuditLog.id))
        .filter(AuditLog.action == "response.abuse_blocked", AuditLog.created_at >= day_start)
        .scalar()
        or 0
    )
    published = (
        db.query(Response.response_type)
        .filter(Response.status == "published", Response.sent_at >= now - timedelta(days=30))
        .all()
    )
    templated = [row for row in published if row[0] in {"template", "template_edited"}]
    use_pct = round(100 * len(templated) / len(published)) if published else None
    edited_pct = (
        round(100 * sum(1 for row in templated if row[0] == "template_edited") / len(templated))
        if templated
        else None
    )
    return {
        "awaiting": len(pending),
        "older_than_15": sum(1 for item in pending if waiting_minutes(item.created_at) > 15),
        "median_first_response_minutes": this_week,
        "median_delta_minutes": delta,
        "sla_breaches": sum(breached.values()),
        "sla_top_channel": top_channel,
        "sla_top_channel_count": breached.get(top_channel, 0) if top_channel else 0,
        "abuse_blocked": hidden_today + drafts_stopped,
        "abuse_incoming_hidden": hidden_today,
        "abuse_drafts_stopped": drafts_stopped,
        "template_use_percent": use_pct,
        "template_edited_percent": edited_pct,
    }


# ------------------------------------------------------------------------ team live view
def presence(profile: UserProfile | None) -> str:
    if profile is None or profile.last_active_at is None:
        return "Offline"
    if utcnow() - profile.last_active_at > timedelta(minutes=5):
        return "Offline"
    return "Away" if profile.availability == "away" else "Available"


@router.get("/team")
def team(
    db: Session = Depends(get_db), _: User = Depends(require_capability("approve"))
):
    now = utcnow()
    ctx = build_context(db)
    day_start = datetime.combine(now.date(), datetime.min.time())
    members = (
        db.query(User)
        .filter(User.is_active.is_(True), User.role.in_(["agent", "team_leader"]))
        .order_by(User.username)
        .all()
    )
    result = []
    for member in members:
        profile = db.get(UserProfile, member.id)
        tickets = (
            db.query(Ticket)
            .options(joinedload(Ticket.customer))
            .filter(Ticket.assigned_to_agent_id == member.id, Ticket.status.in_(OPEN_STATUSES))
            .all()
        )
        done = (
            db.query(func.count(Response.id))
            .filter(
                Response.agent_id == member.id,
                Response.status == "published",
                Response.sent_at >= day_start,
            )
            .scalar()
            or 0
        )
        frt = median(frt_values(db, now - timedelta(days=7), now + timedelta(days=1), member.id))
        risky = 0
        shifts: list[int] = []
        for ticket in tickets:
            primary = db.get(Interaction, ticket.primary_interaction_id)
            if primary is not None:
                info = enrich(ctx, primary, thread_state(db, [primary])[primary.id])
                if not info["replied"] and (
                    info["sla"]["breached"] or (info["sla"]["minutes_left"] or 999) <= 15
                ):
                    risky += 1
        for ticket in (
            db.query(Ticket)
            .filter(Ticket.assigned_to_agent_id == member.id, Ticket.opened_at >= now - timedelta(days=14))
            .all()
        ):
            texts = [
                link.interaction.content or ""
                for link in db.query(TicketInteraction)
                .options(joinedload(TicketInteraction.interaction))
                .filter_by(ticket_id=ticket.id)
                .order_by(TicketInteraction.sequence_number)
            ]
            if len(texts) >= 2:
                shifts.append(
                    sentiment_value(analyze_sentiment(texts[-1])[0])
                    - sentiment_value(analyze_sentiment(texts[0])[0])
                )
        latest_draft = (
            db.query(Response)
            .filter(Response.agent_id == member.id, Response.status.in_(["draft", "pending_approval"]))
            .order_by(Response.created_at.desc())
            .first()
        )
        working_on = (
            f"Drafting a reply on {latest_draft.platform.display_name}"
            if latest_draft
            else (f"{tickets[0].ticket_number} · {tickets[0].customer.display_name or 'Customer'}" if tickets else "—")
        )
        result.append(
            {
                "id": str(member.id),
                "name": " ".join(filter(None, [member.first_name, member.last_name])) or member.username,
                "username": member.username,
                "role_label": ROLE_LABELS[member.role],
                "status": presence(profile),
                "open": len(tickets),
                "handled_today": done,
                "median_frt_minutes": frt,
                "sla_risk": "High" if risky >= 2 else "Medium" if risky == 1 else "Low",
                "sla_risk_count": risky,
                "sentiment_shift": round(sum(shifts) / len(shifts), 2) if shifts else None,
                "working_on": working_on,
            }
        )
    return {"data": result}


@router.get("/team/{user_id}")
def team_member(
    user_id: UUID,
    db: Session = Depends(get_db),
    _: User = Depends(require_capability("approve")),
):
    member = db.get(User, user_id)
    if member is None:
        raise HTTPException(status_code=404, detail="User not found")
    tickets = (
        db.query(Ticket)
        .options(joinedload(Ticket.customer), joinedload(Ticket.platform))
        .filter(Ticket.assigned_to_agent_id == member.id, Ticket.status.in_(OPEN_STATUSES))
        .order_by(Ticket.opened_at)
        .all()
    )
    replies = (
        db.query(Response)
        .options(joinedload(Response.platform))
        .filter(Response.agent_id == member.id, Response.status == "published")
        .order_by(Response.sent_at.desc())
        .limit(8)
        .all()
    )
    return {
        "name": " ".join(filter(None, [member.first_name, member.last_name])) or member.username,
        "username": member.username,
        "open_tickets": [
            {
                "number": item.ticket_number,
                "customer": item.customer.display_name or "Unknown",
                "channel": item.platform.display_name,
                "subject": item.subject,
                "status": item.status,
                "priority": item.priority,
                "opened_at": item.opened_at,
            }
            for item in tickets
        ],
        "recent_replies": [
            {"channel": item.platform.display_name, "content": item.content, "sent_at": item.sent_at}
            for item in replies
        ],
    }


class ReassignPayload(BaseModel):
    from_user_id: UUID
    to_user_id: UUID


@router.post("/reassign")
def reassign(
    payload: ReassignPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("approve")),
):
    target = db.get(User, payload.to_user_id)
    if target is None or not target.is_active or payload.from_user_id == payload.to_user_id:
        raise HTTPException(status_code=400, detail="Choose two different active users")
    profile = db.get(UserProfile, target.id)
    tickets = (
        db.query(Ticket)
        .filter(Ticket.assigned_to_agent_id == payload.from_user_id, Ticket.status.in_(OPEN_STATUSES))
        .all()
    )
    current = (
        db.query(func.count(Ticket.id))
        .filter(Ticket.assigned_to_agent_id == target.id, Ticket.status.in_(OPEN_STATUSES))
        .scalar()
        or 0
    )
    cap = profile.max_open_tickets if profile and profile.max_open_tickets else None
    moved = 0
    for ticket in tickets:
        if cap is not None and current + moved >= cap:
            break
        ticket.assigned_to_agent_id = target.id
        moved += 1
    create_audit(
        db, request, user, "tickets.bulk_reassigned", "user", target.id,
        new_values={"from": str(payload.from_user_id), "moved": moved, "skipped": len(tickets) - moved},
    )
    db.commit()
    return {"moved": moved, "skipped": len(tickets) - moved}


# ----------------------------------------------------------------------- review actions
def pending_approval(db: Session, approval_id: UUID, user: User) -> ResponseApproval:
    item = (
        db.query(ResponseApproval)
        .options(
            joinedload(ResponseApproval.response).joinedload(Response.platform),
            joinedload(ResponseApproval.requester),
        )
        .filter(ResponseApproval.id == approval_id)
        .one_or_none()
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if item.decision != "pending":
        raise HTTPException(status_code=409, detail=f"This request was already {item.decision}")
    if role_rank(user.role) < role_rank(item.required_role):
        raise HTTPException(
            status_code=403,
            detail=f"This reply needs approval from a {ROLE_LABELS[item.required_role]} or higher",
        )
    return item


@router.get("/{approval_id}")
def detail(
    approval_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("approve")),
):
    item = pending_approval(db, approval_id, user)
    row = item.response
    interaction = (
        db.query(Interaction)
        .options(joinedload(Interaction.customer), joinedload(Interaction.platform))
        .filter(Interaction.id == row.responding_to_interaction_id)
        .one_or_none()
    )
    customer = interaction.customer if interaction else None
    context = {"commitments": "None open", "tickets": "None", "last_contact": "First contact", "purchase": "No orders on file"}
    said = ""
    language = "English"
    if interaction and customer:
        from app.api.inbox import customer_group

        ids = customer_group(db, customer.id)
        records = db.query(CustomerRecord).filter(CustomerRecord.customer_id.in_(ids)).all()
        open_commitments = [
            r.title for r in records
            if r.kind == "commitment" and (r.status or "").lower() not in {"done", "fulfilled", "resolved", "closed"}
        ]
        orders = sorted((r for r in records if r.kind == "order"), key=lambda r: r.created_at, reverse=True)
        tickets = db.query(Ticket).filter(Ticket.customer_id.in_(ids)).all()
        previous = (
            db.query(Interaction)
            .filter(Interaction.customer_id.in_(ids), Interaction.id != interaction.id)
            .order_by(Interaction.captured_at.desc())
            .first()
        )
        context = {
            "commitments": "; ".join(open_commitments) or "None open",
            "has_open_commitments": bool(open_commitments),
            "tickets": ", ".join(
                f"{t.ticket_number} {t.status.replace('_', ' ')}" for t in tickets[:4]
            ) or "None",
            "last_contact": (
                f"{previous.platform.display_name} · {previous.captured_at:%d %b}"
                if previous
                else "First contact"
            ),
            "purchase": (
                " · ".join(filter(None, [orders[0].title, orders[0].amount, orders[0].status]))
                if orders
                else "No orders on file"
            ),
        }
        said = interaction.content or ""
        language = detect_language(said)
    content_now = item.edited_content or row.content
    return {
        **approval_summary(db, item),
        "customer_said": said,
        "language": language,
        "language_note": "English" if language == "English" else f"detected {language}",
        "context": context,
        "agent_draft": item.original_content,
        "edited_content": item.edited_content,
        "guard": check_content(
            db, item.requester, content_now, interaction,
            row.platform.max_message_length,
        ),
        "send_note": "Sends in English",
        "interaction_type": interaction.interaction_type if interaction else None,
    }


class ApprovePayload(BaseModel):
    edited_content: str | None = Field(default=None, min_length=1, max_length=63206)


class SendBackPayload(BaseModel):
    coaching_note: str | None = Field(default=None, max_length=2000)


@router.post("/{approval_id}/approve")
async def approve(
    approval_id: UUID,
    payload: ApprovePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("approve")),
):
    item = pending_approval(db, approval_id, user)
    row = item.response
    if row.status not in {"pending_approval", "failed"}:
        raise HTTPException(status_code=409, detail=f"Response is '{row.status}' and cannot be posted")
    final_text = payload.edited_content or row.content
    if (
        row.platform.max_message_length
        and len(final_text) > row.platform.max_message_length
    ):
        raise HTTPException(status_code=422, detail="Reply exceeds the platform character limit")
    enforce_abuse_guard(db, request, user, final_text, row.id)
    if payload.edited_content and payload.edited_content != row.content:
        item.edited_content = payload.edited_content
        row.content = payload.edited_content
        if row.response_type == "template":
            row.response_type = "template_edited"
    row.status = "draft"
    item.decision = "approved"
    item.reviewer_id = user.id
    item.decided_at = utcnow()
    create_audit(db, request, user, "response.approved", "response", row.id,
                 new_values={"edited": bool(item.edited_content)})
    db.commit()
    try:
        return await publish_response(row.id, request, db, user, bypass_approval=True)
    except HTTPException:
        db.rollback()
        item = db.get(ResponseApproval, approval_id)
        item.decision = "pending"
        item.reviewer_id = None
        item.decided_at = None
        current = db.get(Response, item.response_id)
        if current.status in {"draft", "failed"}:
            current.status = "pending_approval"
        db.commit()
        raise


@router.post("/{approval_id}/send-back")
def send_back(
    approval_id: UUID,
    payload: SendBackPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("approve")),
):
    item = pending_approval(db, approval_id, user)
    item.decision = "returned"
    item.reviewer_id = user.id
    item.decided_at = utcnow()
    item.coaching_note = (payload.coaching_note or "").strip() or None
    item.response.status = "draft"
    create_audit(db, request, user, "response.returned", "response", item.response_id)
    db.commit()
    return {"id": str(item.id), "decision": item.decision}


@router.post("/{approval_id}/take-over")
def take_over(
    approval_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("approve")),
):
    item = pending_approval(db, approval_id, user)
    row = item.response
    ticket = db.get(Ticket, row.ticket_id)
    item.decision = "taken_over"
    item.reviewer_id = user.id
    item.decided_at = utcnow()
    row.status = "draft"
    row.agent_id = user.id
    if ticket is not None:
        ticket.assigned_to_agent_id = user.id
        ticket.assigned_to_team_lead_id = user.id
    create_audit(db, request, user, "response.taken_over", "response", row.id)
    db.commit()
    return {
        "id": str(item.id),
        "decision": item.decision,
        "interaction_id": str(row.responding_to_interaction_id),
    }
