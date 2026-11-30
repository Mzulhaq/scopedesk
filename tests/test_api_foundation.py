import pytest
from fastapi.testclient import TestClient

from scopedesk.api import create_app


def test_health_and_identity(db):
    tenant = db.create_tenant("demo")
    key = db.issue_key(tenant["id"], "viewer")
    with TestClient(create_app(db)) as client:
        assert client.get("/health").json()["status"] == "ok"
        response = client.get("/v1/whoami", headers={"Authorization": f"Bearer {key['token']}"})
        assert response.status_code == 200
        assert response.json() == {"tenant_id": tenant["id"], "key_id": key["id"], "role": "viewer"}
        assert response.headers["cache-control"] == "no-store"
        assert key["token"] not in response.text


@pytest.mark.parametrize("authorization", [None, "", "Basic secret", "Bearer wrong", "Bearer x y"])
def test_auth_failure_is_generic(db, authorization):
    with TestClient(create_app(db)) as client:
        headers = {} if authorization is None else {"Authorization": authorization}
        response = client.get("/v1/whoami", headers=headers)
        assert response.status_code == 401
        assert response.json() == {"error": "unauthorized"}
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["cache-control"] == "no-store"


def test_duplicate_auth_headers_rejected(db):
    key = db.issue_key(db.create_tenant("demo")["id"], "viewer")
    with TestClient(create_app(db)) as client:
        response = client.get(
            "/v1/whoami",
            headers=[
                ("Authorization", f"Bearer {key['token']}"),
                ("Authorization", f"Bearer {key['token']}"),
            ],
        )
        assert response.status_code == 401


def test_revocation_affects_next_request(db):
    key = db.issue_key(db.create_tenant("demo")["id"], "viewer")
    with TestClient(create_app(db)) as client:
        headers = {"Authorization": f"Bearer {key['token']}"}
        assert client.get("/v1/whoami", headers=headers).status_code == 200
        db.revoke_key(key["id"])
        response = client.get("/v1/whoami", headers=headers)
        assert response.status_code == 401
        assert response.json() == {"error": "unauthorized"}
