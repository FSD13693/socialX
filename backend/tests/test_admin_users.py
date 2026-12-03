import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["DEBUG"] = "True"
os.environ["CORS_ORIGINS"] = '["http://localhost:8080"]'
os.environ["SECRET_KEY"] = "local-test-key-that-is-at-least-thirty-two-characters"

from fastapi.testclient import TestClient

from app.database import Base, engine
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
            f"{API}/users", headers=admin, json={**new_user, "username": "weak", "email": "weak@example.test", "password": "alllowercase1!"}
        )
        assert weak.status_code == 422

        login = client.post(
            f"{API}/auth/login", json={"email": "lead.two@example.test", "password": "TempPass123!"}
        )
        assert login.status_code == 200

        user_id = body["id"]
        assert (
            client.post(f"{API}/users/{user_id}/reset-password", headers=agent, json={"password": "NewPass456!"}).status_code
            == 403
        )
        assert (
            client.post(f"{API}/users/{user_id}/reset-password", headers=admin, json={"password": "short"}).status_code
            == 422
        )
        assert (
            client.post(f"{API}/users/{user_id}/reset-password", headers=admin, json={"password": "NewPass456!"}).status_code
            == 204
        )
        assert (
            client.post(f"{API}/auth/login", json={"email": "lead.two@example.test", "password": "TempPass123!"}).status_code
            == 401
        )
        assert (
            client.post(f"{API}/auth/login", json={"email": "lead.two@example.test", "password": "NewPass456!"}).status_code
            == 200
        )

        assert client.delete(f"{API}/users/{user_id}", headers=admin).status_code == 204
        assert client.get(f"{API}/users/{user_id}", headers=admin).status_code == 404

        actions = {
            row["action"]
            for row in client.get(f"{API}/workspace/audit-logs?limit=100", headers=admin).json()["data"]
        }
        assert {"user.created", "user.password_reset", "user.deleted"} <= actions
