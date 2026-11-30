"""Run a synthetic ScopeDesk scenario over a real loopback HTTP server."""

import json
import socket
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from functools import partial
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import monotonic, sleep
from urllib.parse import urlencode

import uvicorn
from sqlalchemy.engine import URL

from scopedesk.api import create_app
from scopedesk.store import Database, DomainError

LOOPBACK = "127.0.0.1"
TICKETS = "/v1/tickets"
AUDIT = "/v1/audit"
TIMEOUT = 5


def _verify(condition, detail):
    if not condition:
        raise RuntimeError(detail)


@contextmanager
def _running_server(db):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((LOOPBACK, 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(db),
                host=LOOPBACK,
                port=0,
                access_log=False,
                log_level="critical",
                http="h11",
                ws="none",
                timeout_graceful_shutdown=2,
            )
        )
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + TIMEOUT
            while not server.started:
                _verify(worker.is_alive() and monotonic() < deadline, "HTTP startup failed")
                sleep(0.02)
            yield port
        finally:
            server.should_exit = True
            worker.join(TIMEOUT)
            if worker.is_alive():
                server.force_exit = True
                worker.join(1)
            _verify(not worker.is_alive(), "HTTP shutdown timed out")


def _request(port, method, path, token=None, *, expected=None, payload=None, etag=None):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    if etag is not None:
        headers["If-Match"] = etag

    # HTTPConnection goes straight to this address and follows neither proxies nor redirects.
    with closing(HTTPConnection(LOOPBACK, port, timeout=TIMEOUT)) as connection:
        connection.request(method, path, body=body, headers=headers)
        with connection.getresponse() as response:
            status = response.status
            if expected is not None:
                _verify(status == expected, f"{method} returned HTTP {status}, expected {expected}")
            data = response.read()
            return status, json.loads(data) if data else None, response.getheader("ETag")


def _parallel_updates(request, path, editor):
    count = 8
    barrier = Barrier(count, timeout=TIMEOUT)

    def update(number):
        barrier.wait()
        payload = {"title": f"Synthetic update {number}", "body": "", "status": "closed"}
        return request("PUT", path, editor, payload=payload, etag='"1"')

    with ThreadPoolExecutor(max_workers=count) as executor:
        results = list(executor.map(update, range(count)))

    statuses = Counter(status for status, _, _ in results)
    _verify(statuses == {200: 1, 412: 7}, "Concurrent updates returned unexpected status counts")
    _, winner, etag = next(result for result in results if result[0] == 200)
    _verify(winner["version"] == 2 and etag == '"2"', "Winning update version was incorrect")
    _verify(
        all(body == {"error": "stale_version"} for status, body, _ in results if status == 412),
        "Stale updates returned unexpected errors",
    )
    return statuses, winner


def _wait_for_expiry(db, token):
    deadline = monotonic() + TIMEOUT
    while monotonic() < deadline:
        try:
            db.authenticate(token)
        except DomainError as error:
            if (error.status, error.code) == (401, "unauthorized"):
                return
            raise
        sleep(0.05)
    raise RuntimeError("Short-lived key remained active")


def _exercise_http(db, port):
    request = partial(_request, port)
    _, health, _ = request("GET", "/health", expected=200)
    _verify(health == {"status": "ok", "schema_version": 1}, "Unexpected health response")

    tenant_a = db.create_tenant("Synthetic Support A")["id"]
    tenant_b = db.create_tenant("Synthetic Support B")["id"]
    admin_a = db.issue_key(tenant_a, "admin")["token"]
    admin_b = db.issue_key(tenant_b, "admin")["token"]
    editor_a = db.issue_key(tenant_a, "editor")["token"]
    viewer = db.issue_key(tenant_a, "viewer")
    viewer_a = viewer["token"]

    def create_tickets(token, label, count):
        result = []
        for number in range(count):
            _, ticket, etag = request(
                "POST", TICKETS, token, expected=201, payload={"title": f"{label} ticket {number}"}
            )
            _verify(ticket["version"] == 1 and etag == '"1"', "Unexpected initial ticket version")
            result.append(ticket)
        return result

    tickets_a = create_tickets(admin_a, "Synthetic A", 5)
    tickets_b = create_tickets(admin_b, "Synthetic B", 2)
    path = f"{TICKETS}/{tickets_a[0]['id']}"
    _, visible, _ = request("GET", path, viewer_a, expected=200)
    _verify(visible == tickets_a[0], "Viewer received an unexpected ticket")

    denials = [
        request("POST", TICKETS, viewer_a, expected=403, payload={"title": "Blocked"}),
        request("DELETE", path, editor_a, expected=403, etag='"1"'),
        request("GET", AUDIT, viewer_a, expected=403),
    ]
    _verify(
        all(data == {"error": "forbidden"} for _, data, _ in denials),
        "Role denials returned unexpected errors",
    )
    cross_tenant = [
        request("GET", path, admin_b, expected=404),
        request(
            "PUT",
            path,
            admin_b,
            expected=404,
            etag='"1"',
            payload={"title": "Blocked", "body": "", "status": "open"},
        ),
        request("DELETE", path, admin_b, expected=404, etag='"1"'),
    ]
    _verify(
        all(data == {"error": "ticket_not_found"} for _, data, _ in cross_tenant),
        "Cross-tenant requests returned unexpected errors",
    )

    statuses, winner = _parallel_updates(request, path, editor_a)
    _, current, etag = request("GET", path, viewer_a, expected=200)
    _verify(current == winner and etag == '"2"', "Read did not return the winning update")
    deleted_id = tickets_a[-1]["id"]
    request("DELETE", f"{TICKETS}/{deleted_id}", admin_a, expected=204, etag='"1"')

    _, first, _ = request("GET", f"{TICKETS}?limit=2", viewer_a, expected=200)
    _verify(first["next_after"] is not None, "First ticket page lacked a cursor")
    query = urlencode({"limit": 2, "after": first["next_after"]})
    _, second, _ = request("GET", f"{TICKETS}?{query}", viewer_a, expected=200)
    remaining = first["items"] + second["items"]
    _verify(
        len(first["items"]) == len(second["items"]) == 2
        and first["next_after"] == first["items"][-1]["id"]
        and second["next_after"] is None
        and all(ticket["tenant_id"] == tenant_a for ticket in remaining)
        and {ticket["id"] for ticket in remaining} == {ticket["id"] for ticket in tickets_a[:-1]},
        "Ticket pages contained unexpected results",
    )

    _, audit_a, _ = request("GET", AUDIT, admin_a, expected=200)
    _, audit_b, _ = request("GET", AUDIT, admin_b, expected=200)
    events_a, events_b = audit_a["items"], audit_b["items"]
    _verify(
        Counter(event["action"] for event in events_a) == {"created": 5, "updated": 1, "deleted": 1}
        and all(event["tenant_id"] == tenant_a for event in events_a)
        and any(
            event["action"] == "deleted" and event["ticket_id"] == deleted_id for event in events_a
        )
        and audit_a["next_after"] is None,
        "First tenant audit contained unexpected results",
    )
    _verify(
        len(events_b) == 2
        and all(
            event["tenant_id"] == tenant_b and event["action"] == "created" for event in events_b
        )
        and {event["ticket_id"] for event in events_b} == {ticket["id"] for ticket in tickets_b}
        and audit_b["next_after"] is None,
        "Second tenant audit contained unexpected results",
    )

    _verify(db.revoke_key(viewer["id"]), "Viewer key revocation failed")
    _, revoked, _ = request("GET", path, viewer_a, expected=401)
    replacement = db.issue_key(tenant_a, "viewer")["token"]
    _, restored, _ = request("GET", path, replacement, expected=200)
    _verify(restored == winner, "Replacement key did not restore access")
    short_lived = db.issue_key(tenant_a, "viewer", ttl_seconds=1)["token"]
    _wait_for_expiry(db, short_lived)
    _, expired, _ = request("GET", path, short_lived, expected=401)
    _verify(
        revoked == expired == {"error": "unauthorized"}, "Key failures returned unexpected errors"
    )

    return {
        "tickets_created": len(tickets_a) + len(tickets_b),
        "viewer_reads_allowed": 1,
        "role_denials": len(denials),
        "cross_tenant_not_found": len(cross_tenant),
        "concurrent_updates_applied": statuses[200],
        "stale_updates_rejected": statuses[412],
        "tickets_deleted": 1,
        "tenant_a_ticket_pages": 2,
        "tenant_a_tickets_remaining": len(remaining),
        "tenant_a_audit_events": len(events_a),
        "tenant_b_audit_events": len(events_b),
        "revoked_key_rejections": 1,
        "replacement_key_reads_allowed": 1,
        "expired_key_rejections": 1,
    }


def run_demo() -> dict[str, int]:
    with TemporaryDirectory(prefix="scopedesk-demo-") as directory:
        db = Database(URL.create("sqlite", database=str(Path(directory) / "demo.db")))
        try:
            db.initialize()
            with _running_server(db) as port:
                return _exercise_http(db, port)
        finally:
            db.close()


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2, sort_keys=True))
