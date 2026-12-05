import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["DEBUG"] = "True"
os.environ["CORS_ORIGINS"] = '["http://localhost:8080"]'
os.environ["SECRET_KEY"] = "local-test-key-that-is-at-least-thirty-two-characters"
os.environ["WEBHOOK_VERIFY_TOKEN"] = "local-webhook-verify"
os.environ["FACEBOOK_APP_SECRET"] = ""

from fastapi.testclient import TestClient

from app.database import Base, engine
from main import app
from tests.auth_helpers import register


def test_local_phase_one_api_flow():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as client:
        unauthenticated = client.get("/api/dms/auth/me")
        assert unauthenticated.status_code == 401

        anonymous = client.get("/api/dms/auth/public")
        assert anonymous.status_code == 200
        assert anonymous.json()["message"] == "Hello anonymous user"

        admin_id, admin_headers = register(
            client, "firstadmin", "admin@example.test", role="admin"
        )
        me = client.get("/api/dms/auth/me", headers=admin_headers)
        assert me.status_code == 200, me.text
        assert me.json()["emailID"] == "admin@example.test"
        assert me.json()["local_role"] == "admin"

        roles = client.get("/api/dms/auth/", headers=admin_headers)
        assert roles.status_code == 200
        assert "VAB" in roles.json() or "admin" in roles.json()

        agent_id, agent_headers = register(
            client, "agentone", "agent@example.test", role="agent"
        )
        assert client.get("/api/dms/users", headers=agent_headers).status_code == 403
        assert client.get("/api/dms/settings", headers=agent_headers).status_code == 403
        assert (
            client.get("/api/dms/users/me", headers=agent_headers).json()["username"]
            == "agentone"
        )
        updated_user = client.put(
            f"/api/dms/users/{agent_id}",
            headers=admin_headers,
            json={"first_name": "Updated"},
        )
        assert updated_user.status_code == 200
        assert updated_user.json()["first_name"] == "Updated"
        self_demotion = client.put(
            f"/api/dms/users/{admin_id}",
            headers=admin_headers,
            json={"role": "agent"},
        )
        assert self_demotion.status_code == 400

        platforms = client.get("/api/dms/platforms", headers=agent_headers)
        assert platforms.status_code == 200
        facebook = next(
            row for row in platforms.json()["data"] if row["name"] == "facebook"
        )

        connected = client.post(
            "/api/dms/platform-credentials",
            headers=admin_headers,
            json={
                "platform_id": facebook["id"],
                "business_account_id": "page-1",
                "business_account_name": "Test Page",
                "access_token": "do-not-return-or-store-plaintext",
            },
        )
        assert connected.status_code == 201, connected.text
        assert "access_token" not in connected.json()
        credential_id = connected.json()["id"]
        listed_credentials = client.get(
            "/api/dms/platform-credentials", headers=admin_headers
        )
        assert listed_credentials.status_code == 200
        assert "access_token" not in listed_credentials.json()["data"][0]
        paused_credential = client.put(
            f"/api/dms/platform-credentials/{credential_id}",
            headers=admin_headers,
            json={"is_active": False},
        )
        assert paused_credential.status_code == 200
        assert paused_credential.json()["sync_status"] == "paused"
        resumed_credential = client.put(
            f"/api/dms/platform-credentials/{credential_id}",
            headers=admin_headers,
            json={"is_active": True},
        )
        assert resumed_credential.status_code == 200
        assert resumed_credential.json()["sync_status"] == "active"

        interaction_response = client.post(
            "/api/dms/interactions",
            headers=agent_headers,
            json={
                "platform": "facebook",
                "platform_interaction_id": "comment-1",
                "platform_user_id": "customer-1",
                "customer_name": "Jane",
                "interaction_type": "comment",
                "content": "Can you help me?",
            },
        )
        assert interaction_response.status_code == 201, interaction_response.text
        interaction_id = interaction_response.json()["id"]
        filtered_interactions = client.get(
            "/api/dms/interactions?status=unprocessed&search=help&platform=facebook",
            headers=agent_headers,
        )
        assert filtered_interactions.status_code == 200
        assert filtered_interactions.json()["total"] == 1

        ticket_response = client.post(
            "/api/dms/tickets",
            headers=agent_headers,
            json={
                "primary_interaction_id": interaction_id,
                "subject": "Product question",
            },
        )
        assert ticket_response.status_code == 201, ticket_response.text
        ticket_id = ticket_response.json()["id"]
        ticket_update = client.put(
            f"/api/dms/tickets/{ticket_id}",
            headers=agent_headers,
            json={"priority": "high", "status": "in_progress", "tags": ["question"]},
        )
        assert ticket_update.status_code == 200, ticket_update.text
        assert ticket_update.json()["priority"] == "high"
        assert ticket_update.json()["status"] == "in_progress"
        ticket_detail = client.get(
            f"/api/dms/tickets/{ticket_id}", headers=agent_headers
        )
        assert ticket_detail.status_code == 200
        assert ticket_detail.json()["conversation"][0]["content"] == "Can you help me?"

        draft = client.post(
            "/api/dms/responses",
            headers=agent_headers,
            json={"ticket_id": ticket_id, "content": "Thanks for reaching out!"},
        )
        assert draft.status_code == 201, draft.text
        assert draft.json()["status"] == "draft"
        updated_draft = client.put(
            f"/api/dms/responses/{draft.json()['id']}",
            headers=agent_headers,
            json={"content": "Thanks for reaching out. We will help."},
        )
        assert updated_draft.status_code == 200, updated_draft.text
        ticket_responses = client.get(
            f"/api/dms/tickets/{ticket_id}/responses", headers=agent_headers
        )
        assert (
            ticket_responses.json()["data"][0]["content"]
            == "Thanks for reaching out. We will help."
        )

        customer_id = interaction_response.json()["id"]
        interaction_details = client.get(
            f"/api/dms/interactions/{customer_id}", headers=agent_headers
        )
        assert interaction_details.status_code == 200
        actual_customer_id = interaction_details.json()["customer"]["id"]
        customers = client.get("/api/dms/customers", headers=agent_headers)
        assert customers.status_code == 200
        assert customers.json()["data"][0]["total_interactions"] == 1
        assert (
            client.get(
                f"/api/dms/customers/{actual_customer_id}", headers=agent_headers
            ).status_code
            == 200
        )

        assert (
            client.get("/api/dms/dashboard/metrics", headers=agent_headers).status_code
            == 200
        )
        assert (
            client.get(
                "/api/dms/analytics/platforms?date_from=2026-01-01&date_to=2026-12-31",
                headers=agent_headers,
            ).status_code
            == 200
        )
        updated_settings = client.put(
            "/api/dms/settings",
            headers=admin_headers,
            json={"auto_create_tickets": False, "platform_sync_interval_minutes": 10},
        )
        assert updated_settings.status_code == 200, updated_settings.text
        assert updated_settings.json()["data"]["auto_create_tickets"] is False
        assert client.get("/api/dms/users", headers=admin_headers).json()["total"] == 2

        webhook = client.post(
            "/webhooks/social-media/facebook",
            json={
                "entry": [
                    {
                        "id": "page-1",
                        "changes": [
                            {
                                "field": "feed",
                                "value": {
                                    "comment_id": "comment-from-webhook",
                                    "from": {
                                        "id": "customer-2",
                                        "name": "Webhook User",
                                    },
                                    "message": "A webhook comment",
                                },
                            }
                        ],
                    }
                ]
            },
        )
        assert webhook.status_code == 200, webhook.text
        assert webhook.json()["captured"] == 1
        verification = client.get(
            "/webhooks/social-media/facebook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "local-webhook-verify",
                "hub.challenge": "12345",
            },
        )
        assert verification.status_code == 200
        assert verification.text == "12345"

        schema = client.get("/api/openapi.json").json()
        required_paths = {
            "/api/dms/auth/me",
            "/api/dms/auth/",
            "/api/dms/auth/public",
            "/api/dms/users/{user_id}",
            "/api/dms/platform-credentials",
            "/api/dms/interactions",
            "/api/dms/tickets/{ticket_id}/resolve",
            "/api/dms/responses/{response_id}/send",
            "/api/dms/customers/{customer_id}",
            "/api/dms/dashboard/metrics",
            "/api/dms/analytics/platforms",
            "/api/dms/settings",
            "/webhooks/social-media/{platform}",
        }
        assert required_paths.issubset(schema["paths"])

        # Missing service grant is rejected (authorization).
        from app.security import mint_gateway_token

        bad_token = mint_gateway_token(
            email="noservice@example.test",
            roles=["CRM"],
            lobs_and_locations=["*"],
            local_role="admin",
        )
        assert (
            client.get(
                "/api/dms/users/me",
                headers={"Authorization": f"Bearer {bad_token}"},
            ).status_code
            == 403
        )

        # Invalid token structure → 401
        assert (
            client.get(
                "/api/dms/users/me",
                headers={"Authorization": "Bearer not-a-jwt"},
            ).status_code
            == 401
        )
