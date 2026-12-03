import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["DEBUG"] = "True"
os.environ["CORS_ORIGINS"] = '["http://localhost:8080"]'
os.environ["SECRET_KEY"] = "local-test-key-that-is-at-least-thirty-two-characters"
os.environ["WEBHOOK_VERIFY_TOKEN"] = "local-webhook-verify"
os.environ["FACEBOOK_APP_SECRET"] = ""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, engine
from app.models import ResponseApproval
from main import app

API = "/api/dms"


def register(client, username, email, password="GoodPass123!"):
    response = client.post(
        f"{API}/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    return data["id"], {"Authorization": f"Bearer {data['access_token']}"}


def capture(client, headers, **overrides):
    payload = {
        "platform": "facebook",
        "platform_interaction_id": overrides.pop("pid"),
        "platform_user_id": overrides.pop("uid"),
        "customer_name": overrides.pop("name"),
        "interaction_type": overrides.pop("kind", "comment"),
        "content": overrides.pop("content"),
        "captured_at": (
            datetime.now(timezone.utc).replace(tzinfo=None)
            - timedelta(minutes=overrides.pop("minutes_ago", 10))
        ).isoformat(),
        **overrides,
    }
    response = client.post(f"{API}/interactions", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_socialx_workspace_flow():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as client:
        admin_id, admin = register(client, "admin", "admin@example.test")
        agent_id, agent = register(client, "agentone", "agent@example.test")
        lead_id, lead = register(client, "leadone", "lead@example.test")
        manager_id, manager = register(client, "managerone", "manager@example.test")
        for user_id, role in ((lead_id, "team_leader"), (manager_id, "manager")):
            assert (
                client.put(f"{API}/users/{user_id}", headers=admin, json={"role": role}).status_code
                == 200
            )

        # capabilities follow the role matrix
        assert client.get(f"{API}/workspace/me", headers=lead).json()["capabilities"]["approve"]
        assert not client.get(f"{API}/workspace/me", headers=agent).json()["capabilities"]["approve"]
        assert client.get(f"{API}/insights", headers=agent).status_code == 403
        assert client.get(f"{API}/insights", headers=manager).status_code == 200

        # listening rules: managers may edit, agents may not
        rules = {
            "entity_type": "brand",
            "name": "Acme Home",
            "include_terms": ["Acme Home", "@AcmeHome"],
            "exclude_terms": ["Acme Corp"],
        }
        assert client.post(f"{API}/listening/entities", headers=agent, json=rules).status_code == 403
        assert client.post(f"{API}/listening/entities", headers=manager, json=rules).status_code == 201
        leader = {
            "entity_type": "leadership",
            "name": "Vikram Shah · CEO",
            "include_terms": ["Vikram Shah"],
            "exclude_terms": ["cricketer"],
        }
        assert client.post(f"{API}/listening/entities", headers=manager, json=leader).status_code == 201

        negative = capture(
            client, admin, pid="c1", uid="u1", name="Rohan Mehta",
            content="Ordered the sofa on 12 Nov, still nothing. Order #408-77213 is late. @AcmeHome Vikram Shah?",
        )
        capture(client, admin, pid="c2", uid="u2", name="Meera", content="Loving my new @AcmeHome lamp, thank you!")
        capture(client, admin, pid="c3", uid="u3", name="Troll", content="You people are idiot, useless people")
        capture(client, admin, pid="c4", uid="u4", name="Cricket Fan",
                content="Vikram Shah cricketer hits a century", kind="mention", is_public=True)

        queue = client.get(f"{API}/inbox/queue", headers=admin).json()
        texts = [row["text"] for row in queue["data"]]
        assert any("Order #408-77213" in text for text in texts)
        assert not any("idiot" in text for text in texts)  # abusive comment hidden
        assert not any("cricketer" in text for text in texts)  # excluded context filtered
        assert queue["guards"]["abusive_hidden_today"] == 1
        assert queue["guards"]["irrelevant_filtered"] == 1
        assert queue["counts"]["negative"] == 1
        assert queue["counts"]["leadership"] == 1
        search = client.get(f"{API}/inbox/queue?search=408-77213", headers=admin).json()
        assert search["total"] == 1

        detail = client.get(f"{API}/inbox/interactions/{negative}", headers=admin).json()
        assert detail["interaction"]["sentiment"] == "negative"
        assert "delivery delay" in detail["interaction"]["themes"]
        assert detail["can_reply"] and detail["reply_mode"] == "public"

        # same person on another handle -> suggestion, then link profiles
        capture(client, admin, pid="c5", uid="rohan.m", name="Rohan Mehta", platform="instagram",
                content="Order #408-77213 still not here")
        # a second Instagram platform capture requires the platform to exist (seeded)
        detail = client.get(f"{API}/inbox/interactions/{negative}", headers=admin).json()
        assert detail["duplicates"], detail
        other = detail["duplicates"][0]["customer_id"]
        merged = client.post(
            f"{API}/inbox/duplicates/merge", headers=admin,
            json={"primary_customer_id": detail["customer"]["id"], "secondary_customer_id": other},
        )
        assert merged.status_code == 200, merged.text
        profile = client.get(
            f"{API}/inbox/customers/{detail['customer']['id']}/profile", headers=admin
        ).json()
        assert profile["stats"]["channels"] == 2 and len(profile["handles"]) == 2
        quick = client.post(
            f"{API}/inbox/customers/{detail['customer']['id']}/quick-add", headers=admin,
            json={"value": "rohan@example.com"},
        )
        assert quick.json()["kind"] == "contact"

        # templates + guard
        template = client.get(
            f"{API}/inbox/interactions/{negative}/templates?tone=Formal", headers=agent
        ).json()
        assert "408-77213" in template["text"]

        ticket = client.post(
            f"{API}/tickets", headers=admin, json={"primary_interaction_id": negative}
        ).json()
        assert (
            client.post(
                f"{API}/inbox/interactions/{negative}/assign", headers=admin,
                json={"user_id": agent_id},
            ).status_code
            == 200
        )
        blocked = client.post(
            f"{API}/responses", headers=agent,
            json={"ticket_id": ticket["id"], "responding_to_interaction_id": negative,
                  "content": "You are an idiot"},
        )
        assert blocked.status_code == 422
        assert "abuse guard" in blocked.json()["detail"].lower()
        logs = client.get(f"{API}/workspace/audit-logs?action=response.abuse", headers=admin).json()
        assert logs["total"] == 1

        check = client.post(
            f"{API}/inbox/guard/check", headers=agent,
            json={"content": "We will refund ₹500 today", "interaction_id": negative},
        ).json()
        assert check["approval"]["required"] and not check["blocked"]

        draft = client.post(
            f"{API}/responses", headers=agent,
            json={"ticket_id": ticket["id"], "responding_to_interaction_id": negative,
                  "content": "We will refund ₹500 today", "draft_source": "template"},
        )
        assert draft.status_code == 201, draft.text
        draft_id = draft.json()["id"]
        needs = client.post(f"{API}/responses/{draft_id}/send", headers=agent)
        assert needs.status_code == 409 and "approval" in str(needs.json()).lower()

        assert client.post(f"{API}/responses/{draft_id}/submit", headers=agent).status_code == 200
        pending = client.get(f"{API}/approvals", headers=lead).json()["data"]
        assert len(pending) == 1 and pending[0]["agent"] == "agentone"
        assert client.get(f"{API}/approvals", headers=agent).status_code == 403
        approval_id = pending[0]["id"]
        review = client.get(f"{API}/approvals/{approval_id}", headers=lead).json()
        assert review["agent_draft"] == "We will refund ₹500 today"
        summary = client.get(f"{API}/approvals/summary", headers=lead).json()
        assert summary["awaiting"] == 1

        # editing in review must pass the abuse guard even for supervisors
        bad_edit = client.post(
            f"{API}/approvals/{approval_id}/approve", headers=lead,
            json={"edited_content": "stupid customer"},
        )
        assert bad_edit.status_code == 422

        # approval cannot publish without a connected account; request stays pending
        failed = client.post(f"{API}/approvals/{approval_id}/approve", headers=lead, json={})
        assert failed.status_code in {409, 503}, failed.text
        with SessionLocal() as db:
            assert db.query(ResponseApproval).one().decision == "pending"

        sent_back = client.post(
            f"{API}/approvals/{approval_id}/send-back", headers=lead,
            json={"coaching_note": "Check with logistics first"},
        )
        assert sent_back.status_code == 200
        refreshed = client.get(f"{API}/inbox/interactions/{negative}", headers=agent).json()
        assert refreshed["drafts"][0]["coaching_note"] == "Check with logistics first"

        team = client.get(f"{API}/approvals/team", headers=lead).json()["data"]
        assert {member["username"] for member in team} >= {"agentone", "leadone"}

        # insights, share link and csv
        data = client.get(f"{API}/insights?period=week", headers=manager).json()
        assert data["has_data"] and len(data["kpis"]) == 4 and len(data["buckets"]) == 7
        assert data["comparison"][0]["name"] == "Acme Home"
        assert client.get(f"{API}/insights/export.csv", headers=manager).status_code == 200
        link = client.post(f"{API}/insights/share", headers=manager, json={"period": "week"}).json()
        public = client.get(f"{API}/public/insights", params={"token": link["token"]})
        assert public.status_code == 200 and public.json()["period"] == "week"
        assert client.get(f"{API}/public/insights", params={"token": "x" * 30}).status_code == 401

        # permission matrix edits take effect
        matrix = client.get(f"{API}/workspace/permissions", headers=admin).json()
        assert len(matrix["capabilities"]) == 8
        assert (
            client.put(
                f"{API}/workspace/permissions", headers=admin,
                json={"matrix": {"view_insights": {"agent": True}}},
            ).status_code
            == 200
        )
        assert client.get(f"{API}/insights", headers=agent).status_code == 200
        assert (
            client.put(
                f"{API}/workspace/permissions", headers=admin,
                json={"matrix": {"manage_users": {"admin": False}}},
            ).status_code
            == 400
        )
        assert client.put(
            f"{API}/workspace/permissions", headers=admin, json={"matrix": {"reply": {"agent": False}}}
        ).status_code == 200
        no_reply = client.post(
            f"{API}/responses", headers=agent,
            json={"ticket_id": ticket["id"], "responding_to_interaction_id": negative, "content": "Hello"},
        )
        assert no_reply.status_code == 403

        # admin config + word list upload feed the guard
        assert client.put(
            f"{API}/workspace/config/approval_rules", headers=admin,
            json={"money": True, "leadership": True, "new_agent_days": 30, "new_agent_all": False,
                  "reach_followers": 5000, "reach_enabled": True},
        ).status_code == 200
        assert client.post(
            f"{API}/workspace/abuse/word-lists", headers=admin,
            json={"name": "Brand custom", "words": ["dummyword"]},
        ).status_code == 201
        assert client.post(
            f"{API}/inbox/guard/check", headers=admin, json={"content": "this is dummyword"}
        ).json()["blocked"]
        users = client.get(f"{API}/workspace/users", headers=admin).json()
        assert users["total"] == 4
        assert client.put(
            f"{API}/workspace/users/{agent_id}/profile", headers=admin,
            json={"max_open_tickets": 5, "approval_mode": "all"},
        ).json()["max_open_tickets"] == 5
