import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from scopedesk.api import create_app
from scopedesk.store import audit_events, tickets


def provision(db, role="admin"):
    tenant = db.create_tenant("synthetic")
    key = db.issue_key(tenant["id"], role)
    return key["token"], {"Authorization": f"Bearer {key['token']}"}


def test_paginated_http_lists_and_audit_isolation(db):
    token, auth = provision(db)
    other, outsider = provision(db)
    owned = [db.create_ticket(token, f"Synthetic {i}") for i in range(3)]
    foreign = db.create_ticket(other, "Foreign synthetic marker")
    with TestClient(create_app(db)) as client:
        page = client.get("/v1/tickets?limit=2", headers=auth)
        assert page.status_code == 200
        first = page.json()
        second = client.get(
            "/v1/tickets", params={"limit": 2, "after": first["next_after"]}, headers=auth
        ).json()
        assert {x["id"] for x in first["items"] + second["items"]} == {x["id"] for x in owned}
        assert second["next_after"] is None
        forged = client.get("/v1/tickets", params={"after": foreign["id"]}, headers=auth).json()
        assert all(x["tenant_id"] == owned[0]["tenant_id"] for x in forged["items"])
        audit = client.get("/v1/audit?limit=2", headers=auth).json()
        assert len(audit["items"]) == 2
        rest = client.get("/v1/audit", params={"after": audit["next_after"]}, headers=auth).json()
        assert len(rest["items"]) == 1
        assert all(x["tenant_id"] == owned[0]["tenant_id"] for x in audit["items"] + rest["items"])
        assert len(client.get("/v1/audit", headers=outsider).json()["items"]) == 1


@pytest.mark.parametrize("role", ["viewer", "editor"])
def test_audit_is_admin_only(db, role):
    _, auth = provision(db, role)
    with TestClient(create_app(db)) as client:
        assert client.get("/v1/audit", headers=auth).status_code == 403
        assert client.get("/v1/tickets", headers=auth).status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "/v1/tickets?limit=0",
        "/v1/tickets?limit=101",
        "/v1/tickets?limit=01",
        "/v1/tickets?limit=2&limit=3",
        "/v1/tickets?tenant_id=other",
        "/v1/tickets?after=wrong",
        "/v1/audit?after=-1",
        "/v1/audit?after=2147483648",
        "/v1/audit?after=1.0",
    ],
)
def test_bad_query_parameters(db, path):
    _, auth = provision(db)
    with TestClient(create_app(db)) as client:
        assert client.get(path, headers=auth).status_code == 400


def test_expired_http_key_and_header_cannot_change_tenant(db):
    db.clock = lambda conn: 100
    tenant = db.create_tenant("synthetic")
    key = db.issue_key(tenant["id"], "viewer", ttl_seconds=1)
    auth = {"Authorization": f"Bearer {key['token']}", "X-Tenant-ID": "other"}
    with TestClient(create_app(db)) as client:
        assert client.get("/v1/whoami", headers=auth).json()["tenant_id"] == tenant["id"]
        db.clock = lambda conn: 101
        response = client.get("/v1/tickets", headers=auth)
        assert response.status_code == 401
        assert response.json() == {"error": "unauthorized"}


@pytest.mark.parametrize("operation", ["post", "put", "delete"])
def test_audit_failure_is_sanitized_and_rolls_back(db, operation):
    token, auth = provision(db)
    ticket = db.create_ticket(token, "Original synthetic ticket")

    def fail_audit(conn, cursor, statement, parameters, context, executemany):
        if statement.lower().startswith("insert into audit_events"):
            raise OperationalError("SYNTHETIC_SQL_SECRET", {}, Exception("SYNTHETIC_DB_SECRET"))

    event.listen(db.engine, "before_cursor_execute", fail_audit)
    try:
        with TestClient(create_app(db)) as client:
            path = "/v1/tickets" if operation == "post" else f"/v1/tickets/{ticket['id']}"
            kwargs = {"headers": {**auth, "If-Match": '"1"'}}
            if operation != "delete":
                kwargs["json"] = {"title": "Changed", "body": ""}
                if operation == "put":
                    kwargs["json"]["status"] = "closed"
            response = client.request(operation, path, **kwargs)
            assert response.status_code == 503
            assert response.json() == {"error": "database_unavailable"}
            assert "SECRET" not in response.text
            assert response.headers["cache-control"] == "no-store"
    finally:
        event.remove(db.engine, "before_cursor_execute", fail_audit)
    assert db.get_ticket(token, ticket["id"]) == ticket
    with db.engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(tickets)) == 1
        assert conn.scalar(select(func.count()).select_from(audit_events)) == 1


def test_streaming_body_limit_without_content_length(db):
    _, auth = provision(db)
    with TestClient(create_app(db)) as client:
        response = client.post(
            "/v1/tickets",
            headers={**auth, "Content-Type": "application/json"},
            content=iter([b" " * 8192, b" " * 8193]),
        )
        assert response.status_code == 413


def test_duplicate_if_match_and_surrogate_text(db):
    token, auth = provision(db)
    ticket = db.create_ticket(token, "Synthetic")
    with TestClient(create_app(db)) as client:
        response = client.delete(
            f"/v1/tickets/{ticket['id']}",
            headers=[*auth.items(), ("If-Match", '"1"'), ("If-Match", '"1"')],
        )
        assert response.status_code == 400
        response = client.post(
            "/v1/tickets",
            headers={**auth, "Content-Type": "application/json"},
            content=b'{"title":"\\ud800"}',
        )
        assert response.status_code == 422
