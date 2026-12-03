"""Workspace-wide configuration stored as JSON in the app_settings table."""

import copy
from typing import Any

from sqlalchemy.orm import Session

from app.models import AppSetting

ROLES = ("agent", "team_leader", "manager", "admin")
ROLE_LABELS = {
    "agent": "Agent",
    "team_leader": "Supervisor",
    "manager": "Manager",
    "admin": "Admin",
}
ROLE_RANK = {"agent": 0, "team_leader": 1, "manager": 2, "admin": 3}

CAPABILITIES = {
    "reply": "Reply to customers",
    "use_drafts": "Use reply templates & tone",
    "edit_drafts": "Edit others’ drafts before posting",
    "approve": "Approve / post on behalf of team",
    "view_insights": "View insights & comparisons",
    "export_reports": "Export / share reports",
    "edit_listening": "Edit listening rules & tags",
    "manage_users": "Manage users, roles & channels",
}

DEFAULT_PERMISSIONS: dict[str, dict[str, bool]] = {
    "reply": {"agent": True, "team_leader": True, "manager": False, "admin": True},
    "use_drafts": {"agent": True, "team_leader": True, "manager": True, "admin": True},
    "edit_drafts": {
        "agent": False,
        "team_leader": True,
        "manager": False,
        "admin": True,
    },
    "approve": {"agent": False, "team_leader": True, "manager": False, "admin": True},
    "view_insights": {
        "agent": False,
        "team_leader": True,
        "manager": True,
        "admin": True,
    },
    "export_reports": {
        "agent": False,
        "team_leader": False,
        "manager": True,
        "admin": True,
    },
    "edit_listening": {
        "agent": False,
        "team_leader": False,
        "manager": True,
        "admin": True,
    },
    "manage_users": {
        "agent": False,
        "team_leader": False,
        "manager": False,
        "admin": True,
    },
}

DEFAULT_ENGLISH_WORDS = [
    "idiot",
    "stupid",
    "moron",
    "shut up",
    "nonsense",
    "bloody",
    "useless people",
    "scumbag",
    "loser",
    "trash people",
    "garbage people",
]
DEFAULT_HINGLISH_WORDS = ["pagal", "bekaar log", "bakwaas", "kamine"]

DEFAULTS: dict[str, Any] = {
    "sla": {"first_response_minutes": 60},
    "noise_filter": {
        "discard_irrelevant": True,
        "require_sentiment": True,
        "detect_aliases": True,
        "threshold": 70,
    },
    "abuse": {
        "actions": {
            "profanity": "hide",
            "threat": "hide_escalate",
            "leadership": "hide_alert",
            "private": "mask",
            "spam": "hide",
        },
        "word_lists": {
            "English": DEFAULT_ENGLISH_WORDS,
            "Hinglish (transliterated)": DEFAULT_HINGLISH_WORDS,
        },
        "ai_context_check": True,
        "notify_supervisor": True,
    },
    "language": {
        "auto_detect": True,
        "translate_incoming": True,
        "default_reply": "customer",
        "preview_translation": True,
        "enabled": [
            "English",
            "Hindi",
            "Marathi",
            "Tamil",
            "Telugu",
            "Kannada",
            "Bengali",
            "Gujarati",
            "Malayalam",
            "Punjabi",
            "Urdu",
            "Odia",
        ],
    },
    "ai_provider": {
        "provider": "byok",
        "monthly_token_budget": 5_000_000,
        "alert_percent": 80,
        "reply_token_cap": 2000,
        "mask_pii": True,
    },
    "approval_rules": {
        "money": True,
        "leadership": True,
        "new_agent_days": 30,
        "new_agent_all": False,
        "reach_followers": 10000,
        "reach_enabled": True,
    },
    "role_permissions": DEFAULT_PERMISSIONS,
    "dismissed_merges": [],
    "relevance_feedback": [],
    "report_schedule": {"enabled": False, "frequency": "weekly", "email": ""},
}


def _merge(default: Any, stored: Any) -> Any:
    if isinstance(default, dict) and isinstance(stored, dict):
        merged = copy.deepcopy(default)
        for key, value in stored.items():
            merged[key] = _merge(default.get(key), value) if key in default else value
        return merged
    return copy.deepcopy(stored) if stored is not None else copy.deepcopy(default)


def get_config(db: Session, key: str) -> Any:
    row = db.get(AppSetting, key)
    return _merge(DEFAULTS[key], row.value if row else None)


def set_config(db: Session, key: str, value: Any) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def all_abuse_words(db: Session) -> list[str]:
    words: list[str] = []
    for list_words in get_config(db, "abuse")["word_lists"].values():
        words.extend(str(word).strip().lower() for word in list_words if str(word).strip())
    return sorted(set(words))
