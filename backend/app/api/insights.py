"""Brand insights computed from captured interactions and listening rules."""

import csv
import io
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response as HttpResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.enrichment import build_context, enrich, thread_state, utcnow
from app.models import CustomerRecord, Interaction, Ticket, User
from app.permissions import require_capability
from app.text_analysis import first_match
from app.utils import create_audit
from app.workspace_config import get_config, set_config
from config import settings

router = APIRouter()
public_router = APIRouter()

PERIODS = ("today", "week", "month", "quarter", "custom")
SHARE_DAYS = 7


def midnight(value: datetime) -> datetime:
    return datetime.combine(value.date(), datetime.min.time())


def resolve_period(period: str, date_from: date | None, date_to: date | None):
    now = utcnow()
    today = midnight(now)
    if period == "today":
        start, end, compare = today, now, "vs yesterday"
        size = timedelta(hours=4)
        count = 6
        labels = ["12a", "4a", "8a", "12p", "4p", "8p"]
        prev = (start - timedelta(days=1), start)
    elif period == "week":
        start, end, compare = today - timedelta(days=6), now, "vs last week"
        size, count = timedelta(days=1), 7
        labels = [(start + timedelta(days=i)).strftime("%a") for i in range(7)]
        prev = (start - timedelta(days=7), start)
    elif period == "month":
        start, end, compare = today - timedelta(days=27), now, "vs last month"
        size, count = timedelta(days=7), 4
        labels = ["W1", "W2", "W3", "W4"]
        prev = (start - timedelta(days=28), start)
    elif period == "quarter":
        start, end, compare = today - timedelta(days=89), now, "vs last quarter"
        size, count = timedelta(days=30), 3
        labels = [(start + size * i + size - timedelta(days=1)).strftime("%b") for i in range(3)]
        prev = (start - timedelta(days=90), start)
    else:
        if date_from is None or date_to is None or date_from > date_to:
            raise HTTPException(status_code=400, detail="Provide a valid date_from and date_to")
        start = datetime.combine(date_from, datetime.min.time())
        end = datetime.combine(date_to + timedelta(days=1), datetime.min.time())
        span = end - start
        if span > timedelta(days=366):
            raise HTTPException(status_code=400, detail="Custom range must be within 366 days")
        count = min(10, max(1, span.days))
        size = span / count
        labels = [(start + size * i).strftime("%d %b") for i in range(count)]
        compare = "vs previous range"
        prev = (start - span, start)
    return {
        "start": start,
        "end": end,
        "size": size,
        "count": count,
        "labels": labels,
        "compare": compare,
        "prev": prev,
    }


def window_rows(db: Session, ctx, start: datetime, end: datetime) -> list[dict]:
    interactions = (
        db.query(Interaction)
        .options(joinedload(Interaction.platform), joinedload(Interaction.customer))
        .filter(Interaction.captured_at >= start, Interaction.captured_at < end)
        .order_by(Interaction.captured_at)
        .limit(5000)
        .all()
    )
    state = thread_state(db, interactions)
    discard = ctx.noise.get("discard_irrelevant") and bool(ctx.entities)
    rows = []
    for item in interactions:
        info = enrich(ctx, item, state[item.id])
        if info["abuse"]["hidden"]:
            continue
        if discard and not info["relevance"]["kept"]:
            continue
        rows.append({"it": item, "info": info})
    return rows


def net(rows: list[dict]) -> int | None:
    if not rows:
        return None
    positive = sum(1 for row in rows if row["info"]["sentiment"] == "positive")
    negative = sum(1 for row in rows if row["info"]["sentiment"] == "negative")
    return round(100 * (positive - negative) / len(rows))


def negative_share(rows: list[dict]) -> int | None:
    if not rows:
        return None
    return round(100 * sum(1 for row in rows if row["info"]["sentiment"] == "negative") / len(rows))


def resolved_publicly(db: Session, start: datetime, end: datetime) -> int:
    """Tickets on public interactions that were resolved within the window."""
    return (
        db.query(func.count(Ticket.id))
        .join(Interaction, Interaction.id == Ticket.primary_interaction_id)
        .filter(
            Interaction.is_public.is_(True),
            Ticket.resolved_at >= start,
            Ticket.resolved_at < end,
        )
        .scalar()
        or 0
    )


def signed(value: int | None, suffix: str = "") -> str:
    return "—" if value is None else f"{value:+d}{suffix}"


def delta(current, previous, better_when_up: bool, unit: str = "pts", percent: bool = False):
    if current is None or previous is None:
        return {"text": "no prior data", "tone": "muted"}
    if percent:
        if previous == 0:
            return {"text": "new activity" if current else "no change", "tone": "muted"}
        change = round(100 * (current - previous) / previous)
        text = f"{change:+d}%"
    else:
        change = current - previous
        text = f"{change:+d} {unit}".replace("-", "−")
    if change == 0:
        return {"text": text, "tone": "muted"}
    good = (change > 0) == better_when_up
    return {"text": text, "tone": "good" if good else "bad"}


def top_theme(rows: list[dict], sentiment: str | None = None) -> str | None:
    counter = Counter(
        theme
        for row in rows
        if sentiment is None or row["info"]["sentiment"] == sentiment
        for theme in row["info"]["themes"]
    )
    return counter.most_common(1)[0][0] if counter else None


def build_insights(db: Session, period: str, date_from: date | None, date_to: date | None) -> dict:
    window = resolve_period(period, date_from, date_to)
    ctx = build_context(db)
    all_rows = window_rows(db, ctx, window["start"], window["end"])
    # Competitor-only mentions feed the brand comparison, not the brand's own metrics.
    rows = [row for row in all_rows if not row["info"]["relevance"]["competitor_only"]]
    previous = [
        row
        for row in window_rows(db, ctx, *window["prev"])
        if not row["info"]["relevance"]["competitor_only"]
    ]

    resolved_now = resolved_publicly(db, window["start"], window["end"])
    resolved_before = resolved_publicly(db, *window["prev"])

    kpis = [
        {
            "label": "Brand mentions",
            "value": f"{len(rows):,}",
            "delta": delta(len(rows), len(previous), True, percent=True),
        },
        {
            "label": "Net sentiment",
            "value": signed(net(rows)),
            "delta": delta(net(rows), net(previous), True),
        },
        {
            "label": "Negative share",
            "value": "—" if negative_share(rows) is None else f"{negative_share(rows)}%",
            "delta": delta(negative_share(rows), negative_share(previous), False),
        },
        {
            "label": "Resolved publicly",
            "value": f"{resolved_now:,}",
            "delta": delta(resolved_now, resolved_before, True, percent=True),
        },
    ]

    buckets: list[dict] = []
    for index in range(window["count"]):
        low = window["start"] + window["size"] * index
        high = low + window["size"]
        group = [row for row in rows if low <= row["it"].captured_at < high]
        counts = Counter(row["info"]["sentiment"] for row in group)
        total = len(group) or 1
        buckets.append(
            {
                "label": window["labels"][index],
                "total": len(group),
                "positive": counts["positive"],
                "neutral": counts["neutral"],
                "negative": counts["negative"],
                "positive_pct": round(100 * counts["positive"] / total),
                "neutral_pct": round(100 * counts["neutral"] / total),
                "negative_pct": round(100 * counts["negative"] / total),
                "group": group,
            }
        )

    spike = None
    negatives = [bucket["negative"] for bucket in buckets]
    if negatives and max(negatives) >= 2:
        peak = negatives.index(max(negatives))
        others = [value for index, value in enumerate(negatives) if index != peak]
        mean = sum(others) / len(others) if others else 0
        if mean == 0 or max(negatives) / mean >= 1.5:
            peak_rows = [row for row in buckets[peak]["group"] if row["info"]["sentiment"] == "negative"]
            theme = top_theme(peak_rows, "negative")
            share = (
                round(100 * sum(1 for row in peak_rows if theme in row["info"]["themes"]) / len(peak_rows))
                if theme
                else None
            )
            ratio = f"{max(negatives) / mean:.1f}×" if mean else f"{max(negatives)} new"
            spike = {
                "label": buckets[peak]["label"],
                "text": f"negative mentions up {ratio} on {buckets[peak]['label']}"
                + (f" — {share}% tagged “{theme}”" if theme else ""),
            }

    negatives_rows = [row for row in rows if row["info"]["sentiment"] == "negative"]
    callouts = []
    theme = top_theme(rows, "negative")
    if theme:
        count = sum(1 for row in negatives_rows if theme in row["info"]["themes"])
        callouts.append(
            {
                "title": f"“{theme.title()}” drives complaints",
                "tag": "Fix first",
                "tone": "bad",
                "body": f"{count} of {len(negatives_rows)} negative mentions ({round(100 * count / len(negatives_rows))}%) are about {theme}.",
            }
        )
    praise = top_theme(rows, "positive")
    positives = [row for row in rows if row["info"]["sentiment"] == "positive"]
    if positives:
        callouts.append(
            {
                "title": f"{len(positives)} positive mentions" + (f" about {praise}" if praise else ""),
                "tag": "Amplify",
                "tone": "good",
                "body": "Thank these customers publicly and consider featuring their posts.",
            }
        )
    breached = sum(1 for row in rows if row["info"]["sla"]["breached"])
    if breached:
        callouts.append(
            {
                "title": f"{breached} replies are past SLA",
                "tag": "Ops",
                "tone": "warn",
                "body": f"First-response target is {ctx.sla_minutes} minutes. Clear these in the inbox first.",
            }
        )
    leaders = [row for row in negatives_rows if row["info"]["leadership"]]
    if leaders:
        callouts.append(
            {
                "title": f"Leadership tagged in {len(leaders)} complaint{'s' if len(leaders) != 1 else ''}",
                "tag": "Watch",
                "tone": "warn",
                "body": "Executives were mentioned alongside negative sentiment; consider a supervisor reply.",
            }
        )
    reach = sorted(negatives_rows, key=lambda row: row["it"].customer.follower_count or 0, reverse=True)
    if reach and (reach[0]["it"].customer.follower_count or 0) >= 1000:
        top = reach[0]["it"].customer
        callouts.append(
            {
                "title": "High-reach complaint",
                "tag": "Reach",
                "tone": "warn",
                "body": f"{top.display_name or top.platform_user_id} ({top.follower_count:,} followers) posted a negative mention.",
            }
        )

    comparison = []
    entities = [item for item in ctx.entities if item.entity_type in {"brand", "competitor"}]
    counts = {}
    for entity in entities:
        matched = [
            row
            for row in all_rows
            if first_match(row["it"].content or "", entity.include_terms or [])
            and not first_match(row["it"].content or "", entity.exclude_terms or [])
        ]
        counts[entity.id] = matched
    total_mentions = sum(len(matched) for matched in counts.values())
    for entity in entities:
        matched = counts[entity.id]
        comparison.append(
            {
                "name": entity.name,
                "own": entity.entity_type == "brand",
                "mentions": len(matched),
                "share_of_voice": round(100 * len(matched) / total_mentions) if total_mentions else 0,
                "net_sentiment": net(matched),
                "top_theme": top_theme(matched),
            }
        )
    comparison.sort(key=lambda item: (not item["own"], -item["mentions"]))

    city_by_customer = {
        record.customer_id: record.detail
        for record in db.query(CustomerRecord).filter_by(kind="contact", title="city")
        if record.detail
    }
    city_rows: dict[str, list[dict]] = {}
    for row in rows:
        city = city_by_customer.get(row["it"].customer_id)
        if city:
            city_rows.setdefault(city.strip().title(), []).append(row)
    cities = sorted(
        (
            {"name": name, "mentions": len(items), "net_sentiment": net(items)}
            for name, items in city_rows.items()
        ),
        key=lambda item: -item["mentions"],
    )[:8]

    watch = []
    for entity in ctx.entities:
        if entity.entity_type not in {"leadership", "hashtag"}:
            continue
        matched = [
            row
            for row in rows
            if first_match(row["it"].content or "", entity.include_terms or [])
            and not first_match(row["it"].content or "", entity.exclude_terms or [])
        ]
        negative = sum(1 for row in matched if row["info"]["sentiment"] == "negative")
        watch.append(
            {
                "name": entity.name,
                "type": entity.entity_type,
                "mentions": len(matched),
                "net_sentiment": net(matched),
                "negative": negative,
            }
        )

    return {
        "period": period,
        "range": {"from": window["start"], "to": window["end"]},
        "compare": window["compare"],
        "kpis": kpis,
        "buckets": [{key: value for key, value in bucket.items() if key != "group"} for bucket in buckets],
        "spike": spike,
        "callouts": callouts,
        "comparison": comparison,
        "cities": cities,
        "leadership_watch": watch,
        "sla_minutes": ctx.sla_minutes,
        "has_data": bool(rows),
    }


@router.get("")
def insights(
    period: str = Query("week", pattern="^(today|week|month|quarter|custom)$"),
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_capability("view_insights")),
):
    return build_insights(db, period, date_from, date_to)


@router.get("/export.csv")
def export_csv(
    period: str = Query("week", pattern="^(today|week|month|quarter|custom)$"),
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_capability("export_reports")),
):
    data = build_insights(db, period, date_from, date_to)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["SocialX brand insights", period, data["compare"]])
    writer.writerow([])
    writer.writerow(["KPI", "Value", "Change"])
    for item in data["kpis"]:
        writer.writerow([item["label"], item["value"], item["delta"]["text"]])
    writer.writerow([])
    writer.writerow(["Bucket", "Positive", "Neutral", "Negative"])
    for bucket in data["buckets"]:
        writer.writerow([bucket["label"], bucket["positive"], bucket["neutral"], bucket["negative"]])
    writer.writerow([])
    writer.writerow(["Brand", "Mentions", "Share of voice %", "Net sentiment", "Top theme"])
    for item in data["comparison"]:
        writer.writerow([item["name"], item["mentions"], item["share_of_voice"], item["net_sentiment"], item["top_theme"]])
    writer.writerow([])
    writer.writerow(["Watch item", "Mentions", "Net sentiment", "Negative mentions"])
    for item in data["leadership_watch"]:
        writer.writerow([item["name"], item["mentions"], item["net_sentiment"], item["negative"]])
    return HttpResponse(
        content=out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="socialx-insights-{period}.csv"'},
    )


class ShareRequest(BaseModel):
    period: str = Field(default="week", pattern="^(today|week|month|quarter)$")


@router.post("/share")
def create_share_link(
    payload: ShareRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("export_reports")),
):
    expires = datetime.now(timezone.utc) + timedelta(days=SHARE_DAYS)
    token = jwt.encode(
        {"type": "insights_share", "period": payload.period, "exp": expires},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    create_audit(db, request, user, "insights.share_link_created", "insights", None,
                 new_values={"period": payload.period, "expires_days": SHARE_DAYS})
    db.commit()
    return {"token": token, "expires_at": expires, "expires_in_days": SHARE_DAYS}


@public_router.get("/insights")
def public_insights(token: str = Query(min_length=20), db: Session = Depends(get_db)):
    try:
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="This share link is invalid or has expired") from exc
    if claims.get("type") != "insights_share" or claims.get("period") not in {"today", "week", "month", "quarter"}:
        raise HTTPException(status_code=401, detail="This share link is invalid or has expired")
    return build_insights(db, claims["period"], None, None)


class ScheduleUpdate(BaseModel):
    enabled: bool
    frequency: str = Field(pattern="^(daily|weekly|monthly)$")
    email: str = Field(default="", max_length=255)


@router.get("/schedule")
def get_schedule(
    db: Session = Depends(get_db), _: User = Depends(require_capability("export_reports"))
):
    return get_config(db, "report_schedule")


@router.put("/schedule")
def update_schedule(
    payload: ScheduleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_capability("export_reports")),
):
    if payload.enabled and "@" not in payload.email:
        raise HTTPException(status_code=422, detail="Enter the email address that should receive the report")
    set_config(db, "report_schedule", payload.model_dump())
    create_audit(db, request, user, "insights.schedule_saved", "insights", None, new_values=payload.model_dump())
    db.commit()
    return {**payload.model_dump(), "delivery": "Saved. Automatic email delivery requires SMTP to be configured on the server."}
