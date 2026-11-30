from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event, select

from scopedesk.store import Database, DomainError, audit_events, tickets


def test_concurrent_replacement_accepts_only_one_writer_at_the_same_version(db):
    tenant_id = db.create_tenant("Support")["id"]
    token = db.issue_key(tenant_id, "editor")["token"]
    ticket_id = db.create_ticket(token, "Original")["id"]
    barrier = Barrier(8, timeout=10)

    def replace(number):
        peer = Database(db.engine.url)
        try:
            barrier.wait()
            return peer.replace_ticket(token, ticket_id, 1, f"Writer {number}", "", "open")
        except DomainError as error:
            return error.status, error.code
        finally:
            peer.close()

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(replace, range(8)))

    winners = [result for result in results if isinstance(result, dict)]
    assert len(winners) == 1
    assert results.count((412, "stale_version")) == 7
    assert winners[0]["version"] == 2
    assert db.get_ticket(token, ticket_id) == winners[0]
    with db.engine.connect() as conn:
        events = conn.execute(
            select(audit_events.c.action, audit_events.c.version).order_by(audit_events.c.id)
        ).all()
    assert events == [("created", 1), ("updated", 2)]


@pytest.mark.parametrize("mutation", ["create", "replace", "delete"])
def test_failed_audit_insert_rolls_back_ticket_mutation(db, mutation):
    tenant_id = db.create_tenant("Support")["id"]
    token = db.issue_key(tenant_id, "admin")["token"]
    original = db.create_ticket(token, "Original")

    def fail_audit_insert(_conn, _cursor, _statement, _params, context, _executemany):
        compiled = context.compiled
        if compiled is not None and compiled.isinsert and compiled.statement.table is audit_events:
            raise RuntimeError("synthetic audit insert failure")

    event.listen(db.engine, "before_cursor_execute", fail_audit_insert)
    try:
        with pytest.raises(RuntimeError, match="synthetic audit insert failure"):
            if mutation == "create":
                db.create_ticket(token, "New ticket")
            elif mutation == "replace":
                db.replace_ticket(token, original["id"], 1, "Overwrite", "", "closed")
            else:
                db.delete_ticket(token, original["id"], 1)
    finally:
        event.remove(db.engine, "before_cursor_execute", fail_audit_insert)

    assert db.get_ticket(token, original["id"]) == original
    with db.engine.connect() as conn:
        assert conn.scalars(select(tickets.c.id)).all() == [original["id"]]
        events = conn.execute(select(audit_events.c.action, audit_events.c.version)).all()
    assert events == [("created", 1)]
