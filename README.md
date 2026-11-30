# ScopeDesk

ScopeDesk is a tenant-isolated support-ticket API built to demonstrate authorization boundaries and auditable SQL mutations. **Verified:** 152 tests, 97% package statement coverage, a real HTTP demo, clean wheel installation, and CI covering SQLite, PostgreSQL, Windows and Docker. See [validation evidence](docs/validation.md) for scope and results, and the [design and milestone plan](docs/design.md) for the implementation sequence.

It provides tenant/key provisioning, expiry/revocation, tenant-scoped ticket CRUD and paginated audit metadata. Tests exercise role permissions, cross-tenant requests, contention and rollback. It is a local teaching service using synthetic tickets; no paid services, private data or AI model is required.

## Setup and executable demo

Requires Python 3.11 or 3.13:

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m pip check
python scripts/demo.py
```

The demo creates a temporary SQLite database and a real loopback HTTP server. It exercises two tenants, the role matrix, cross-tenant requests, concurrent versioned updates, paginated reads, deletion, key replacement and real database-clock expiry. It prints scenario counts without API tokens, stops the server and removes its temporary data. The demo has no external network dependencies after installation. These are correctness scenarios, not throughput benchmarks.

For persistent local exploration, open a separate terminal to run the server:

```bash
scopedesk tenant-create demo
scopedesk key-issue TENANT_UUID --role viewer --ttl 3600
scopedesk serve
```

Replace `TENANT_UUID` with the ID printed by tenant creation. Use `editor` or `admin` when you need write privileges. With a privately stored token, send a POST request using [examples/create-ticket.json](examples/create-ticket.json), then replace it using [examples/replace-ticket.json](examples/replace-ticket.json) and its current ETag. Route metadata is available at `http://127.0.0.1:8000/docs`; the manually streamed parser enforces limits, so Swagger does not generate request-body forms.

If PowerShell activation is restricted, invoke `.\.venv\Scripts\python.exe` and `.\.venv\Scripts\scopedesk.exe` directly. On Linux/macOS use `.venv/bin/python` and `.venv/bin/scopedesk` instead.

Key issuance prints a new token once; keep it private. Use `Authorization: Bearer TOKEN` for `GET /v1/whoami`; `GET /health` checks the database. The trusted local operator can run `scopedesk key-revoke KEY_UUID`. Default database is `sqlite:///scopedesk.db`; set `SCOPEDESK_DATABASE_URL` or pass `--database-url` before the subcommand. `.env.example` is a placeholder guide and is not loaded automatically. Server binds loopback; do not expose it publicly without additional controls.

Prefer an environment variable populated by your secret manager for a real database password: command-line arguments can appear in shell history or process listings. ScopeDesk redacts parser and database diagnostics, but cannot protect those external surfaces. Key expiry uses whole epoch seconds; a nominal TTL can be up to one second shorter than wall-clock elapsed time. Requests already authorized may finish after expiry or revocation.

```bash
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m build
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

## Architecture and decisions

```mermaid
flowchart LR
    B[Bearer key] --> H[SHA-256 digest lookup]
    H --> I[Stored tenant and immutable role]
    I --> V[Bounded validated request]
    V --> S[Tenant and version SQL predicates]
    S --> T[Ticket mutation plus audit insert]
    T --> C[One transaction commit]
    O[Trusted local operator] --> K[Issue or revoke expiring keys]
    K --> H
```

API keys contain 32 cryptographically random bytes; only their SHA-256 digests are persisted. The low cost of hashing is appropriate for these high-entropy machine credentials, not human passwords. The [Python secrets documentation](https://docs.python.org/3/library/secrets.html) explains secure token generation. UUIDs identify tickets but are not authorization: the SQL predicate must still include the tenant, as discussed in [OWASP object authorization guidance](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/).

SQLite keeps local setup small and serializes writes; PostgreSQL exercises the same predicates and transactions with row-level write contention. No application mutex coordinates writers. Conditional updates prevent silently overwriting a newer version. Creation is not idempotent: retrying a lost POST response can create another ticket. Reload a ticket after a stale-write response before deciding whether to replace it.

Provision a replacement key, switch your client, then revoke the old key. This is an operator procedure, not an atomic rotation endpoint. Requests authorize against database state on each call, without a credential cache. The operator CLI and direct database administrators are trusted; API roles do not limit their privileges.

## Packaging and containers

```bash
docker build -t scopedesk .
docker run --rm --network none scopedesk
```

The image uses nonroot UID 10001 and runs the temporary HTTP demo by default. Container verification runs in GitHub Actions; Docker is optional locally. Runtime dependencies are pinned in `requirements-runtime.lock`; `requirements.lock` adds development tooling. The wheel contains the application/CLI. The source distribution also includes demo scripts, tests, examples and documentation. CI runs SQLite on Python 3.11/3.13, PostgreSQL 17 on Python 3.11, Windows, and the network-disabled Docker demo. See [validation evidence](docs/validation.md) for actual results.

## Limitations and learning

- This is a local educational API, not a production security certification. There is no TLS termination, rate limiting, user login, OAuth, per-person membership, or PostgreSQL row-level security. Keep it on loopback unless you implement the necessary deployment controls.
- Audit records cover successful ticket mutations, not every access denial, key operation or administrator action. They exclude ticket contents but expose a global integer event sequence; gaps may reveal aggregate activity. Browsing is not a lossless event stream. Retention and cleanup are not implemented; the supported audit cursor range is 0–2,147,483,647.
- Token issuance prints the token once. Responses and application logs cannot protect tokens copied into terminal history, URLs, shell tracing or external infrastructure logs. Use the Authorization header; never a URL query token. The supplied server disables access logging.
- Initialize a new database with one operator before starting multiple servers. Unknown schema versions fail closed; there is no migration framework or simultaneous-initialization guarantee. Connection/transaction failures are surfaced as errors; there is no transparent replay of ambiguous mutations.
- There are no attachments, email delivery, full-text search, multi-ticket transactions or personal information requirements. Use synthetic ticket data for the demo.

The [interview guide](docs/interview-guide.md) includes a walkthrough, answer notes, two draft resume bullets and a hands-on status-filter exercise. [Career fit](docs/career-fit.md) maps demonstrated skills to employer postings without claiming hiring outcomes. Substantial AI assistance contributed to design, implementation, tests, documentation and review. Review and understand the work before describing your own contribution. No production usage, employment experience, performance benchmark or business impact is claimed. Code and synthetic examples are MIT licensed.
