import hashlib
import re
from uuid import UUID

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from scopedesk.store import Database, DomainError, api_keys, schema_version


def test_initialization_can_be_repeated(db):
    assert db.health() == {"status": "ok", "schema_version": 1}
    db.initialize()
    assert db.health() == {"status": "ok", "schema_version": 1}


def test_unknown_schema_version_fails_closed(db):
    tenant = db.create_tenant("Support")
    key = db.issue_key(tenant["id"], "viewer")
    with db.engine.begin() as conn:
        conn.execute(update(schema_version).values(version=99))

    for operation in (db.health, db.initialize):
        with pytest.raises(DomainError) as error:
            operation()
        assert (error.value.status, error.value.code) == (503, "schema_unavailable")
    with pytest.raises(DomainError) as error:
        db.authenticate(key["token"])
    assert (error.value.status, error.value.code) == (503, "schema_unavailable")

    with db.engine.connect() as conn:
        assert conn.scalar(select(schema_version.c.version)) == 99


def test_uninitialized_database_is_unhealthy(tmp_path):
    database = Database(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    try:
        with pytest.raises(DomainError) as error:
            database.health()
        assert (error.value.status, error.value.code) == (503, "schema_unavailable")
    finally:
        database.close()


@pytest.mark.parametrize(
    "url",
    [
        "sqlite://",
        "sqlite:///:memory:",
        "sqlite:///file:memdb",
        "sqlite:///scopedesk.db?mode=ro",
        "postgresql://localhost/scopedesk",
        "unknown://localhost/scopedesk",
    ],
)
def test_invalid_database_urls_are_rejected(url):
    with pytest.raises(DomainError) as error:
        Database(url)
    assert (error.value.status, error.value.code) == (400, "invalid_database_url")


def test_issued_token_is_persisted_as_digest_and_authenticates(db):
    tenant = db.create_tenant("Support Team")
    key = db.issue_key(tenant["id"], "editor")

    assert tenant == {"id": str(UUID(tenant["id"])), "name": "Support Team"}
    assert set(key) == {"id", "token", "tenant_id", "role", "expires_at"}
    assert key["id"] == str(UUID(key["id"]))
    assert re.fullmatch(r"sd_[A-Za-z0-9_-]{43}", key["token"])
    expected_digest = hashlib.sha256(key["token"].encode("ascii")).hexdigest()
    with db.engine.connect() as conn:
        row = conn.execute(select(api_keys)).mappings().one()
    assert expected_digest in row.values()
    assert key["token"] not in row.values()
    assert db.authenticate(key["token"]) == {
        "tenant_id": tenant["id"],
        "key_id": key["id"],
        "role": "editor",
    }


def test_authentication_rejects_exact_expiration_boundary(db):
    now = 10_000
    db.clock = lambda conn: now
    tenant = db.create_tenant("Support")
    key = db.issue_key(tenant["id"], "viewer", ttl_seconds=10)
    assert key["expires_at"] == 10_010

    now = 10_009
    assert db.authenticate(key["token"])["key_id"] == key["id"]
    now = 10_010
    with pytest.raises(DomainError) as error:
        db.authenticate(key["token"])
    assert (error.value.status, error.value.code) == (401, "unauthorized")


def test_unknown_malformed_and_revoked_tokens_share_unauthorized_error(db):
    tenant = db.create_tenant("Support")
    key = db.issue_key(tenant["id"], "admin")
    assert db.revoke_key(key["id"]) is True
    assert db.revoke_key(key["id"]) is True
    assert db.revoke_key("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee") is False
    assert db.revoke_key("invalid") is False

    for token in (None, "", "sd_" + "x" * 43, "sd_" + "é" * 43, key["token"] + "\n", key["token"]):
        with pytest.raises(DomainError) as error:
            db.authenticate(token)
        assert (error.value.status, error.value.code) == (401, "unauthorized")


@pytest.mark.parametrize("name", [None, "", " \t", "a" * 81, "abc\x00", "abc\x7f", "abc\x85"])
def test_invalid_tenant_names_are_rejected(db, name):
    with pytest.raises(DomainError) as error:
        db.create_tenant(name)
    assert (error.value.status, error.value.code) == (400, "invalid_tenant_name")


@pytest.mark.parametrize("ttl", [True, 1.0, "30", 0, -1, 86_401])
def test_invalid_ttls_are_rejected(db, ttl):
    tenant = db.create_tenant("Support")
    with pytest.raises(DomainError) as error:
        db.issue_key(tenant["id"], "viewer", ttl_seconds=ttl)
    assert (error.value.status, error.value.code) == (400, "invalid_ttl")


@pytest.mark.parametrize("role", [None, "Viewer", "owner", []])
def test_invalid_roles_are_rejected(db, role):
    tenant = db.create_tenant("Support")
    with pytest.raises(DomainError) as error:
        db.issue_key(tenant["id"], role)
    assert (error.value.status, error.value.code) == (400, "invalid_role")


@pytest.mark.parametrize(
    "tenant_id", ["invalid", "AAAAAAAA-BBBB-4CCC-8DDD-EEEEEEEEEEEE", "a" * 500]
)
def test_noncanonical_tenant_ids_are_rejected(db, tenant_id):
    with pytest.raises(DomainError) as error:
        db.issue_key(tenant_id, "viewer")
    assert (error.value.status, error.value.code) == (400, "invalid_tenant_id")


def test_unknown_tenant_cannot_receive_a_key(db):
    with pytest.raises(DomainError) as error:
        db.issue_key("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", "viewer")
    assert (error.value.status, error.value.code) == (404, "tenant_not_found")


def test_credentials_persist_across_database_instances(db):
    db.clock = lambda conn: 10_000
    tenant = db.create_tenant("Support")
    active = db.issue_key(tenant["id"], "viewer", ttl_seconds=1)
    revoked = db.issue_key(tenant["id"], "admin", ttl_seconds=86_400)
    db.revoke_key(revoked["id"])

    reopened = Database(db.engine.url, clock=db.clock)
    try:
        reopened.initialize()
        assert reopened.authenticate(active["token"])["tenant_id"] == tenant["id"]
        with pytest.raises(DomainError) as error:
            reopened.authenticate(revoked["token"])
        assert (error.value.status, error.value.code) == (401, "unauthorized")
    finally:
        reopened.close()


def test_foreign_keys_are_enforced(db):
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        conn.execute(
            insert(api_keys).values(
                id="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                tenant_id="11111111-2222-4333-8444-555555555555",
                token_hash="a" * 64,
                role="viewer",
                expires_at=10_000,
            )
        )
