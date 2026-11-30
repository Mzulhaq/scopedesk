from uuid import UUID

import pytest
from sqlalchemy import select, update

from scopedesk import store
from scopedesk.store import DomainError


@pytest.fixture
def keys(db):
    tenant_id = db.create_tenant("Support")["id"]
    return {role: db.issue_key(tenant_id, role) for role in ("viewer", "editor", "admin")}


def test_ticket_lifecycle_records_actor_and_version_without_ticket_content(db):
    now = 10_000
    db.clock = lambda conn: now
    tenant_id = db.create_tenant("Support")["id"]
    viewer = db.issue_key(tenant_id, "viewer")
    editor = db.issue_key(tenant_id, "editor")
    admin = db.issue_key(tenant_id, "admin")

    ticket = db.create_ticket(editor["token"], "Inbound email", "Synthetic message body")
    ticket_id = ticket["id"]
    assert ticket == {
        "id": str(UUID(ticket_id)),
        "tenant_id": tenant_id,
        "title": "Inbound email",
        "body": "Synthetic message body",
        "status": "open",
        "version": 1,
        "created_at": 10_000,
        "updated_at": 10_000,
    }
    assert db.get_ticket(viewer["token"], ticket_id) == ticket

    now = 10_001
    replacement = db.replace_ticket(editor["token"], ticket_id, 1, "Updated", "", "closed")
    assert replacement == {
        **ticket,
        "title": "Updated",
        "body": "",
        "status": "closed",
        "version": 2,
        "updated_at": 10_001,
    }
    assert db.get_ticket(viewer["token"], ticket_id) == replacement

    now = 10_002
    assert db.delete_ticket(admin["token"], ticket_id, 2) is None
    with pytest.raises(DomainError) as error:
        db.get_ticket(viewer["token"], ticket_id)
    assert (error.value.status, error.value.code) == (404, "ticket_not_found")

    with db.engine.connect() as conn:
        audit_events = store.audit_events
        events = conn.execute(select(audit_events).order_by(audit_events.c.id)).mappings().all()
    assert len(events) == 3
    assert events[0]["id"] < events[1]["id"] < events[2]["id"]
    assert [dict(event) for event in events] == [
        {
            "id": event["id"],
            "tenant_id": tenant_id,
            "ticket_id": ticket_id,
            "actor_key_id": actor,
            "action": action,
            "version": version,
            "occurred_at": occurred_at,
        }
        for event, (actor, action, version, occurred_at) in zip(
            events,
            [
                (editor["id"], "created", 1, 10_000),
                (editor["id"], "updated", 2, 10_001),
                (admin["id"], "deleted", 2, 10_002),
            ],
            strict=True,
        )
    ]


def test_other_tenant_ticket_has_same_result_as_missing_ticket(db, keys):
    token = keys["admin"]["token"]
    foreign_tenant = db.create_tenant("Operations")["id"]
    foreign_token = db.issue_key(foreign_tenant, "admin")["token"]
    foreign_ticket = db.create_ticket(foreign_token, "Private")

    for ticket_id in (foreign_ticket["id"], "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "bad"):
        for operation, arguments in (
            (db.get_ticket, ()),
            (db.replace_ticket, (1, "Overwrite", "", "closed")),
            (db.delete_ticket, (1,)),
        ):
            with pytest.raises(DomainError) as error:
                operation(token, ticket_id, *arguments)
            assert (error.value.status, error.value.code) == (404, "ticket_not_found")

    assert db.get_ticket(foreign_token, foreign_ticket["id"]) == foreign_ticket


@pytest.mark.parametrize(
    ("operation", "role", "arguments"),
    [
        ("create_ticket", "viewer", ("Title",)),
        ("replace_ticket", "viewer", ("bad-id", 1, "Title", "", "open")),
        ("delete_ticket", "viewer", ("bad-id", 1)),
        ("delete_ticket", "editor", ("bad-id", 1)),
    ],
)
def test_role_is_checked_before_ticket_lookup(db, keys, operation, role, arguments):
    with pytest.raises(DomainError) as error:
        getattr(db, operation)(keys[role]["token"], *arguments)
    assert (error.value.status, error.value.code) == (403, "forbidden")


def test_stale_mutations_leave_ticket_and_audit_unchanged(db, keys):
    token = keys["admin"]["token"]
    ticket = db.create_ticket(token, "Original")
    ticket_id = ticket["id"]
    replacement = db.replace_ticket(token, ticket_id, 1, "Updated", "", "open")

    for operation, arguments in (
        (db.replace_ticket, (1, "Stale", "", "closed")),
        (db.delete_ticket, (1,)),
    ):
        with pytest.raises(DomainError) as error:
            operation(token, ticket_id, *arguments)
        assert (error.value.status, error.value.code) == (412, "stale_version")

    assert db.get_ticket(token, ticket_id) == replacement
    with db.engine.connect() as conn:
        events = store.audit_events
        assert conn.scalars(select(events.c.version).order_by(events.c.id)).all() == [1, 2]


@pytest.mark.parametrize("version", [True, 1.0, "1", 0, -1, 2_147_483_648])
def test_invalid_mutation_versions_are_rejected(db, keys, version):
    token = keys["admin"]["token"]
    ticket_id = db.create_ticket(token, "Title")["id"]
    for operation, arguments in (
        (db.replace_ticket, ("Updated", "", "open")),
        (db.delete_ticket, ()),
    ):
        with pytest.raises(DomainError) as error:
            operation(token, ticket_id, version, *arguments)
        assert (error.value.status, error.value.code) == (400, "invalid_version")


def test_maximum_ticket_version_can_still_be_deleted(db, keys):
    token = keys["admin"]["token"]
    ticket_id = db.create_ticket(token, "Title")["id"]
    with db.engine.begin() as conn:
        conn.execute(
            update(store.tickets)
            .where(store.tickets.c.id == ticket_id)
            .values(version=2_147_483_647)
        )

    with pytest.raises(DomainError) as error:
        db.replace_ticket(token, ticket_id, 2_147_483_647, "Updated", "", "open")
    assert (error.value.status, error.value.code) == (409, "version_exhausted")
    assert db.get_ticket(token, ticket_id)["version"] == 2_147_483_647
    assert db.delete_ticket(token, ticket_id, 2_147_483_647) is None


@pytest.mark.parametrize(
    ("title", "body"),
    [
        ("", ""),
        ("  ", ""),
        ("x" * 121, ""),
        (True, ""),
        ("Bad\nTitle", ""),
        ("Bad\ud800Title", ""),
        ("Title", "x" * 2_001),
        ("Title", None),
        ("Title", "character\x00"),
        ("Title", "character\ud800"),
    ],
)
def test_create_and_replace_validate_ticket_text(db, keys, title, body):
    token = keys["editor"]["token"]
    ticket_id = db.create_ticket(token, "Safe title")["id"]
    for operation, arguments in (
        (db.create_ticket, (title, body)),
        (db.replace_ticket, (ticket_id, 1, title, body, "open")),
    ):
        with pytest.raises(DomainError) as error:
            operation(token, *arguments)
        assert (error.value.status, error.value.code) == (422, "invalid_ticket")


def test_ticket_text_preserves_unicode_and_body_whitespace_at_limits(db, keys):
    title = "進" * 120
    body = "\n\t" + "é" * 1_998
    result = db.create_ticket(keys["editor"]["token"], title, body)
    assert (result["title"], result["body"]) == (title, body)


@pytest.mark.parametrize("status", ["pending", "Closed", None, []])
def test_replace_rejects_invalid_status(db, keys, status):
    token = keys["editor"]["token"]
    ticket_id = db.create_ticket(token, "Title")["id"]
    with pytest.raises(DomainError) as error:
        db.replace_ticket(token, ticket_id, 1, "Updated", "", status)
    assert (error.value.status, error.value.code) == (422, "invalid_ticket")


def test_ticket_operations_recheck_revocation(db, keys):
    admin = keys["admin"]
    token = admin["token"]
    ticket_id = db.create_ticket(token, "Title")["id"]
    db.revoke_key(admin["id"])
    for operation, arguments in (
        (db.create_ticket, ("Title",)),
        (db.get_ticket, (ticket_id,)),
        (db.replace_ticket, (ticket_id, 1, "Updated", "", "open")),
        (db.delete_ticket, (ticket_id, 1)),
    ):
        with pytest.raises(DomainError) as error:
            operation(token, *arguments)
        assert (error.value.status, error.value.code) == (401, "unauthorized")
