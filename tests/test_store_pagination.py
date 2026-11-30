import pytest

from scopedesk.store import DomainError


@pytest.fixture
def tenant_tokens(db):
    first_tenant = db.create_tenant("Support")["id"]
    second_tenant = db.create_tenant("Operations")["id"]
    return (
        db.issue_key(first_tenant, "admin")["token"],
        db.issue_key(first_tenant, "viewer")["token"],
        db.issue_key(second_tenant, "admin")["token"],
    )


def test_ticket_pages_return_only_authenticated_tenant_in_uuid_order(db, tenant_tokens):
    admin, viewer, foreign_admin = tenant_tokens
    own_tickets = [db.create_ticket(admin, f"Ticket {number}") for number in range(5)]
    foreign_ticket = db.create_ticket(foreign_admin, "Foreign ticket")
    ordered = sorted(own_tickets, key=lambda ticket: ticket["id"])

    first = db.list_tickets(viewer, limit=2)
    assert first == {"items": ordered[:2], "next_after": ordered[1]["id"]}
    second = db.list_tickets(viewer, limit=2, after=first["next_after"])
    assert second == {"items": ordered[2:4], "next_after": ordered[3]["id"]}
    assert db.list_tickets(viewer, limit=2, after=second["next_after"]) == {
        "items": ordered[4:],
        "next_after": None,
    }
    assert db.list_tickets(viewer, limit=5) == {"items": ordered, "next_after": None}

    foreign_cursor = foreign_ticket["id"]
    assert db.list_tickets(viewer, after=foreign_cursor) == {
        "items": [ticket for ticket in ordered if ticket["id"] > foreign_cursor],
        "next_after": None,
    }
    assert db.list_tickets(viewer, after="00000000-0000-0000-0000-000000000000") == {
        "items": ordered,
        "next_after": None,
    }
    assert db.list_tickets(viewer, after="ffffffff-ffff-ffff-ffff-ffffffffffff") == {
        "items": [],
        "next_after": None,
    }


def test_audit_pages_are_tenant_scoped_and_survive_ticket_deletion(db, tenant_tokens):
    admin, _, foreign_admin = tenant_tokens
    ticket_id = db.create_ticket(admin, "First tenant ticket")["id"]
    db.create_ticket(foreign_admin, "Foreign ticket")
    foreign_id = db.list_audit(foreign_admin)["items"][0]["id"]
    db.replace_ticket(admin, ticket_id, 1, "Updated", "", "closed")
    db.delete_ticket(admin, ticket_id, 2)

    first = db.list_audit(admin, limit=1)
    assert len(first["items"]) == 1
    created = first["items"][0]
    assert created["action"] == "created"
    assert created["id"] < foreign_id
    assert first["next_after"] == created["id"]

    next_page = db.list_audit(admin, after=first["next_after"], limit=2)
    assert next_page["next_after"] is None
    updated, deleted = next_page["items"]
    assert [updated["action"], deleted["action"]] == ["updated", "deleted"]
    assert created["id"] < foreign_id < updated["id"] < deleted["id"]
    assert {item["ticket_id"] for item in (created, updated, deleted)} == {ticket_id}
    assert db.list_audit(admin, after=foreign_id) == next_page
    assert db.list_audit(admin, after=deleted["id"]) == {"items": [], "next_after": None}


def test_audit_requires_admin_before_cursor_validation(db, tenant_tokens):
    _, viewer, _ = tenant_tokens
    for arguments in ({}, {"limit": 0, "after": "bad"}):
        with pytest.raises(DomainError) as error:
            db.list_audit(viewer, **arguments)
        assert (error.value.status, error.value.code) == (403, "forbidden")


@pytest.mark.parametrize("limit", [0, -1, 101, True, 1.0, "20", None])
def test_page_limit_must_be_an_integer_between_one_and_one_hundred(db, tenant_tokens, limit):
    admin, _, _ = tenant_tokens
    for operation in (db.list_tickets, db.list_audit):
        with pytest.raises(DomainError) as error:
            operation(admin, limit=limit)
        assert (error.value.status, error.value.code) == (400, "invalid_limit")


@pytest.mark.parametrize("cursor", ["", "bad", "A" * 36, "x" * 500, 1, False])
def test_ticket_cursor_must_be_a_canonical_uuid(db, tenant_tokens, cursor):
    _, viewer, _ = tenant_tokens
    with pytest.raises(DomainError) as error:
        db.list_tickets(viewer, after=cursor)
    assert (error.value.status, error.value.code) == (400, "invalid_cursor")


@pytest.mark.parametrize("cursor", [-1, True, 1.0, "1", None, 2_147_483_648])
def test_audit_cursor_must_be_a_nonnegative_32_bit_integer(db, tenant_tokens, cursor):
    admin, _, _ = tenant_tokens
    with pytest.raises(DomainError) as error:
        db.list_audit(admin, after=cursor)
    assert (error.value.status, error.value.code) == (400, "invalid_cursor")


def test_maximum_page_bounds_are_valid_for_empty_results(db, tenant_tokens):
    admin, _, _ = tenant_tokens
    assert db.list_tickets(admin, limit=100) == {"items": [], "next_after": None}
    assert db.list_audit(admin, limit=100, after=2_147_483_647) == {
        "items": [],
        "next_after": None,
    }
