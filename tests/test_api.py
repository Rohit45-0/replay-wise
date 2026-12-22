def test_health_reports_database_readiness(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_product_contract_never_claims_to_send_email(client):
    response = client.get("/v1/product")

    assert response.status_code == 200
    assert response.json()["automatic_sending"] is False
    assert response.json()["drafts_require_human_send"] is True
    assert response.json()["live_provider_integrations"] is False


def test_development_onboarding_records_workspace_connection_and_preferences(client):
    workspace_response = client.post(
        "/v1/development/workspaces",
        json={"name": "Acme Advisory", "owner_email": "owner@acme.example.com"},
    )
    assert workspace_response.status_code == 201
    workspace = workspace_response.json()

    connection_response = client.post(
        f"/v1/development/workspaces/{workspace['id']}/mailbox-connections",
        json={"provider": "outlook", "mailbox_email": "inbox@acme.example.com"},
    )
    assert connection_response.status_code == 201
    connection = connection_response.json()
    assert connection["authorization_state"] == "pending"
    assert connection["monitoring_state"] == "inactive"

    preferences_response = client.put(
        f"/v1/development/workspaces/{workspace['id']}/preferences",
        json={
            "reply_tone": "concise and professional",
            "signature": "Regards,\\nAcme Advisory",
            "automatic_drafts_enabled": True,
            "hold_high_risk_messages": True,
        },
    )
    assert preferences_response.status_code == 200
    preferences = preferences_response.json()
    assert preferences["automatic_drafts_enabled"] is True
    assert preferences["hold_high_risk_messages"] is True


def test_duplicate_mailbox_is_rejected(client):
    workspace = client.post(
        "/v1/development/workspaces",
        json={"name": "Acme", "owner_email": "owner@acme.example.com"},
    ).json()
    endpoint = f"/v1/development/workspaces/{workspace['id']}/mailbox-connections"

    first = client.post(endpoint, json={"provider": "gmail", "mailbox_email": "inbox@acme.example.com"})
    duplicate = client.post(endpoint, json={"provider": "gmail", "mailbox_email": "inbox@acme.example.com"})

    assert first.status_code == 201
    assert duplicate.status_code == 409


def test_development_routes_are_not_exposed_in_production(tmp_path):
    from fastapi.testclient import TestClient

    from replywise.config import Settings
    from replywise.main import create_app

    database_path = tmp_path / "replywise-production-test.sqlite3"
    settings = Settings(
        environment="production",
        database_url=f"sqlite:///{database_path.as_posix()}",
        cors_origins=["https://replywise.site"],
    )

    with TestClient(create_app(settings)) as production_client:
        response = production_client.post(
            "/v1/development/workspaces",
            json={"name": "Acme", "owner_email": "owner@acme.example.com"},
        )

    assert response.status_code == 404

