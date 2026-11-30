# ScopeDesk

**In progress — pagination and failure-case milestone.** A tenant-isolated support-ticket API built to demonstrate authorization boundaries and auditable SQL mutations. See [design and milestone plan](docs/design.md) for implemented and planned scope.

This milestone provides a versioned database, tenant/key provisioning, expiry/revocation, authenticated identity, tenant-scoped ticket CRUD and paginated audit metadata. Tests exercise contention and rollback. The full executable demo, clean distribution verification and container checks are planned next.

Requires Python 3.11 or 3.13:

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m pip check
scopedesk tenant-create demo
scopedesk key-issue TENANT_UUID --role viewer --ttl 3600
scopedesk serve
```

Key issuance prints a new token once; keep it private. Use `Authorization: Bearer TOKEN` for `GET /v1/whoami`; `GET /health` checks the database. The trusted local operator can run `scopedesk key-revoke KEY_UUID`. Default database is `sqlite:///scopedesk.db`; set `SCOPEDESK_DATABASE_URL` or pass `--database-url` before the subcommand. `.env.example` is a placeholder guide and is not loaded automatically. Server binds loopback; do not expose it publicly without additional controls.

Prefer an environment variable populated by your secret manager for a real database password: command-line arguments can appear in shell history or process listings. ScopeDesk redacts parser and database diagnostics, but cannot protect those external surfaces. Key expiry uses whole epoch seconds; a nominal TTL can be up to one second shorter than wall-clock elapsed time. Requests already authorized may finish after expiry or revocation.

```bash
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
```

Tests use temporary SQLite databases. Optional `TEST_DATABASE_URL` must point to a **dedicated disposable PostgreSQL database**: fixtures drop the test tables. No customer data is required. AI assistance is used for design, code, tests, documentation and review; review and understand the implementation before describing your own contributions.

## Ticket API

Every request uses a single `Authorization: Bearer TOKEN` header. The key determines tenant identity and role; body fields and tenant headers cannot override it. Invalid, expired and revoked credentials return the same 401 response. Tokens and hashes are never returned by the HTTP API.

| Role | Read | Create / replace | Delete | Audit read |
| --- | --- | --- | --- | --- |
| viewer | yes | no | no | no |
| editor | yes | yes | no | no |
| admin | yes | yes | yes | yes |

`POST /v1/tickets` accepts `{"title":"Synthetic printer issue","body":"Demo only"}` (body defaults to empty). It returns 201, the ticket, and `ETag: "1"`. `GET /v1/tickets/{id}` returns a ticket with its current ETag. A ticket has title, body, status, version and database timestamps. Title is 1–120 nonblank characters; body is at most 2,000 characters, with newline/tab allowed. No extra fields are accepted.

`PUT /v1/tickets/{id}` requires the complete replacement `{"title":"Resolved","body":"Synthetic fix","status":"closed"}` and `If-Match: "1"`. Status is `open` or `closed`. Success increments version and returns the new ETag. `DELETE /v1/tickets/{id}` also requires If-Match and returns 204. Missing precondition is 428; malformed, wildcard or weak tags are 400; stale versions are 412. A version exhausted at 2,147,483,647 cannot be updated (409), but can be deleted. The token's tenant, ticket ID and expected version are all in the SQL mutation predicate.

Wrong-tenant and missing ticket IDs return identical 404 bodies. A role denied the operation receives 403 before object lookup. Authorization is enforced in storage methods as well as HTTP routes. Request bodies are streamed with a 16 KiB cap; malformed JSON, duplicate keys and nonfinite numbers are rejected. Strict field checks prevent caller-supplied ownership, role or version changes.

Each successful create/update/delete inserts metadata into the audit table in the same transaction: tenant, ticket, actor key ID, action, version and time. Ticket content, raw credentials and hashes are excluded. Deleting a ticket retains its audit records. These records are application-controlled history, not tamper-proof evidence against a database administrator. HTTP database failures return generic 503 errors. Responses are marked `Cache-Control: no-store`.

## Browse tickets and audit records

`GET /v1/tickets?limit=20&after=UUID` returns `{"items":[...],"next_after":null}` or a cursor for the next page. `after` is optional; IDs sort ascending. `GET /v1/audit?limit=20&after=0` uses integer event IDs and requires an admin key. Both support limits 1–100, reject duplicate/unknown query parameters, and retain the tenant predicate when the cursor is forged or belongs to another tenant. Cursors are positions, not access credentials.

Each page is a separate query against current data. There is no cross-page snapshot: newly inserted smaller ticket UUIDs may be missed. PostgreSQL can allocate audit IDs that commit out of order, so an event with a lower ID may become visible after a later page has already advanced past it. Audit pagination is for browsing retained history, **not a lossless change feed**. Keys and records have no automatic pruning policy.

The concurrency test starts eight writers using independent database engines against the same version. Exactly one update succeeds, seven receive stale-version conflicts, and only the winning mutation adds an audit event. Fault injection verifies create, update and delete roll back completely when audit insertion fails. These are fixed correctness checks, not throughput benchmarks.
