from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from scopedesk.api import create_app


@pytest.fixture
def client(db):
    with TestClient(create_app(db)) as client:
        yield client


def headers(db, role="admin", tenant=None):
    tenant = tenant or db.create_tenant("synthetic")
    key = db.issue_key(tenant["id"], role)
    return {"Authorization": f"Bearer {key['token']}"}


def test_lifecycle_and_etags(client, db):
    auth = headers(db)
    response = client.post("/v1/tickets", headers=auth, json={"title": "Printer offline"})
    assert response.status_code == 201
    assert response.headers["etag"] == '"1"'
    ticket = response.json()
    path = f"/v1/tickets/{ticket['id']}"
    assert client.get(path, headers=auth).json()["title"] == "Printer offline"
    response = client.put(
        path,
        headers={**auth, "If-Match": '"1"'},
        json={"title": "Printer online", "body": "Synthetic resolution", "status": "closed"},
    )
    assert response.status_code == 200
    assert response.headers["etag"] == '"2"'
    assert response.json()["status"] == "closed"
    assert client.delete(path, headers={**auth, "If-Match": '"1"'}).status_code == 412
    assert client.delete(path, headers={**auth, "If-Match": '"2"'}).status_code == 204
    assert client.get(path, headers=auth).status_code == 404


@pytest.mark.parametrize("role", ["viewer", "editor", "admin"])
def test_role_matrix(client, db, role):
    tenant = db.create_tenant("role-demo")
    auth = headers(db, role, tenant)
    owner = headers(db, "admin", tenant)
    ticket = client.post("/v1/tickets", headers=owner, json={"title": "Synthetic"}).json()
    path = f"/v1/tickets/{ticket['id']}"
    assert client.get(path, headers=auth).status_code == 200
    assert client.post("/v1/tickets", headers=auth, json={"title": "New"}).status_code == (
        403 if role == "viewer" else 201
    )
    edit = client.put(
        path,
        headers={**auth, "If-Match": '"1"'},
        json={"title": "Changed", "body": "", "status": "open"},
    )
    assert edit.status_code == (403 if role == "viewer" else 200)
    version = 1 if role == "viewer" else 2
    assert client.delete(path, headers={**auth, "If-Match": f'"{version}"'}).status_code == (
        204 if role == "admin" else 403
    )


@pytest.mark.parametrize("method", ["get", "put", "delete"])
def test_other_tenant_indistinguishable_from_missing(client, db, method):
    owner, outsider = headers(db), headers(db)
    ticket = client.post(
        "/v1/tickets", headers=owner, json={"title": "Private synthetic marker"}
    ).json()

    def request(identifier):
        kwargs = {"headers": {**outsider, "If-Match": '"1"'}}
        if method == "put":
            kwargs["json"] = {"title": "Changed", "body": "", "status": "open"}
        return client.request(method, f"/v1/tickets/{identifier}", **kwargs)

    foreign, missing = request(ticket["id"]), request(str(uuid4()))
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == {"error": "ticket_not_found"}
    assert "Private synthetic marker" not in foreign.text
    assert client.get(f"/v1/tickets/{ticket['id']}", headers=owner).json()["version"] == 1


@pytest.mark.parametrize(
    "tag,code",
    [
        (None, 428),
        ('W/"1"', 400),
        ('"0"', 400),
        ('"01"', 400),
        ("1", 400),
        ("*", 400),
        ('"1","2"', 400),
    ],
)
def test_if_match_contract(client, db, tag, code):
    auth = headers(db)
    ticket = client.post("/v1/tickets", headers=auth, json={"title": "Synthetic"}).json()
    if tag is not None:
        auth["If-Match"] = tag
    assert client.delete(f"/v1/tickets/{ticket['id']}", headers=auth).status_code == code


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "x", "tenant_id": str(uuid4())},
        {"title": "x", "version": 90},
        {"title": "x", "role": "admin"},
        {"title": True},
        {"title": " "},
        {"title": "x", "body": None},
    ],
)
def test_create_rejects_mass_assignment_and_bad_fields(client, db, payload):
    assert client.post("/v1/tickets", headers=headers(db), json=payload).status_code == 422


@pytest.mark.parametrize("body", [b'{"title":"a","title":"b"}', b'{"title":NaN}', b"\xff", b"{"])
def test_malformed_json(client, db, body):
    response = client.post(
        "/v1/tickets", headers={**headers(db), "Content-Type": "application/json"}, content=body
    )
    assert response.status_code == 400
    assert response.json() == {"error": "invalid_json"}


def test_body_limit_and_media_type(client, db):
    auth = headers(db)
    assert client.post("/v1/tickets", headers=auth, content="x").status_code == 415
    assert (
        client.post(
            "/v1/tickets",
            headers={**auth, "Content-Type": "application/json"},
            content=b" " * 16385,
        ).status_code
        == 413
    )


def test_unauthenticated_cannot_create(client):
    assert client.post("/v1/tickets", json={"title": "x"}).status_code == 401
