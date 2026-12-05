import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["DEBUG"] = "True"
os.environ["CORS_ORIGINS"] = '["http://localhost:8080"]'
os.environ["SECRET_KEY"] = "local-test-key-that-is-at-least-thirty-two-characters"

from fastapi.testclient import TestClient

from app.database import Base, engine
from main import app
from tests.auth_helpers import gateway_headers, register

API = "/api/dms"


def test_admin_user_management():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as client:
        _, admin = register(client, "admin", "admin@example.test")
        _, agent = register(client, "agentone", "agent@example.test")

        new_user = {
            "username": "leadtwo",
            "email": "Lead.Two@Example.test",
            "password": "TempPass123!",
            "first_name": "Lead",
            "role": "team_leader",
        }
        assert client.post(f"{API}/users", headers=agent, json=new_user).status_code == 403

        created = client.post(f"{API}/users", headers=admin, json=new_user)
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["role"] == "team_leader"
        assert body["email"] == "lead.two@example.test"
        assert "password_hash" not in body

        duplicate = client.post(f"{API}/users", headers=admin, json=new_user)
        assert duplicate.status_code == 409

        weak = client.post(
            f"{API}/users",
            headers=admin,
            json={
                **new_user,
                "username": "weak",
                "email": "weak@example.test",
                "password": "alllowercase1!",
            },
        )
        assert weak.status_code == 422

        # Gateway session for the provisioned user (password login removed).
        lead_headers = gateway_headers(
            "lead.two@example.test",
            local_role="team_leader",
            full_name="Lead Two",
            username_hint="leadtwo",
        )
        lead_me = client.get(f"{API}/users/me", headers=lead_headers)
        assert lead_me.status_code == 200
        assert lead_me.json()["role"] == "team_leader"

        user_id = body["id"]
        assert (
            client.post(
                f"{API}/users/{user_id}/reset-password",
                headers=agent,
                json={"password": "NewPass456!"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"{API}/users/{user_id}/reset-password",
                headers=admin,
                json={"password": "short"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"{API}/users/{user_id}/reset-password",
                headers=admin,
                json={"password": "NewPass456!"},
            ).status_code
            == 204
        )

        # Password reset still works as an admin maintenance action; auth remains gateway JWT.
        assert client.get(f"{API}/users/me", headers=lead_headers).status_code == 200

        assert client.delete(f"{API}/users/{user_id}", headers=admin).status_code == 204
        assert client.get(f"{API}/users/{user_id}", headers=admin).status_code == 404

        actions = {
            row["action"]
            for row in client.get(
                f"{API}/workspace/audit-logs?limit=100", headers=admin
            ).json()["data"]
        }
        assert {"user.created", "user.password_reset", "user.deleted"} <= actions
