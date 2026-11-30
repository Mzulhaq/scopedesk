# ScopeDesk design and implementation plan

Selected November 30, 2026 for a Python/backend portfolio. The user delegated the idea and stack. ScopeDesk adds tenant isolation and role authorization to existing reliability, data, retrieval, ML and transaction projects.

## Contract

A compact support-ticket API uses operator-issued opaque API keys, each bound to exactly one tenant and an immutable role: viewer (read), editor (read/create/update), admin (all plus delete and audit read). Tenant identity always comes from the authenticated key, never a body field or caller-supplied tenant header. API keys are generated with 32 random bytes, stored only as SHA-256 digests, expire after 1–86,400 seconds, and can be revoked through the trusted local CLI. Plaintext tokens are returned once on issuance. These are machine credentials, not user passwords or an OAuth implementation.

Python 3.11/3.13, FastAPI, SQLAlchemy Core, file SQLite by default, optional PostgreSQL 17, pytest, Ruff and GitHub Actions. No paid services, external data, UI, model, signup/login, notification delivery or production deployment. Only synthetic demo tickets. Operator CLI access implies trusted database access.

Tables: version marker, tenants, API keys, tickets, audit events. Tenant UUID plus ticket UUID scopes every lookup/mutation. Schema initialization is single-operator; unknown schema versions fail closed. Keys expire using whole epoch-second database time: nominal TTL can be up to one second shorter than wall-clock elapsed time. A request authorized before expiry or revocation may finish; subsequent authentication must fail. No authentication cache.

Ticket fields: UUID id, tenant_id, title (1–120 nonblank characters), body (0–2,000 characters), status (`open`/`closed`), positive integer version, database timestamps. No mass assignment: API accepts only title/body on create, and title/body/status on replacement. Reads/writes from another tenant return the same 404 as a missing ticket, without contents. Insufficient role returns 403 before object lookup. Missing/invalid/expired/revoked tokens share a generic 401.

Updates and deletes require a strong If-Match version tag (`"1"` etc.); absent 428, invalid 400, stale 412. Update/delete SQL predicates include tenant, ticket ID and version. Audit metadata (tenant, ticket, key ID, action, version, time; no body or token) commits in the same transaction. A failed audit insert must roll back the mutation. Audit is admin-only and tenant-scoped; records survive ticket deletion.

Lists use bounded keyset pagination: ticket UUID ascending, `after` UUID and limit 1–100 (default 20). Cursor is a position, not authority: forged or foreign UUIDs cannot remove the tenant predicate. No snapshot across pages and no guarantee newly inserted smaller UUIDs appear. Audit lists use increasing integer ID cursor with tenant predicate; PostgreSQL sequence allocation can precede commit, so late lower-ID commits may be missed after advancing. Neither list is a lossless change feed. Read results never expose key hashes or secrets.

HTTP: Authorization: Bearer token only, single header, bounded token syntax. Strict JSON objects; no unknown/duplicate fields, booleans masquerading as integers, nonfinite values or malformed UTF-8. Streamed request bodies limited to 16 KiB. Generic database errors, no SQL/credentials in responses, Cache-Control: no-store, access logs disabled in provided CLI. Loopback bind by default. This teaching service is not a security certification: no TLS termination, rate limiting, human identity, database row-level security or production hardening.

## Five real development milestones

1. Runnable foundation: schema, tenant/key CLI, hashed/expiring/revocable keys, health/whoami, auth tests and minimal SQLite/PostgreSQL CI. Push only after local checks and privacy scan.
2. Core ticket lifecycle: scoped reads/writes, role matrix, atomic audit, ETags; test cross-tenant access, mass assignment and conflict handling before implementation. Push tested increment.
3. Pagination and failure cases: bounded tenant-scoped ticket/audit lists, competing updates across independent connections, revoked/expired HTTP keys, rollback injection and malformed requests. Review and push.
4. Real loopback HTTP demo, clean wheel/source distribution, nonroot network-disabled Docker CI, Windows CI, architecture/interview guide and measured validation. Independent review; fix real findings, push.
5. Record verified CI evidence, clear in-progress status, push and verify exact final commit. Mark local weekly ledger complete only after all checks pass.

## File ownership and checks

- `src/scopedesk/store.py`, `tests/test_store*.py`, `tests/conftest.py`: SQL, authorization and persistence; database worker. Public interfaces: `Database(url, clock=None)`, `.initialize()`, `.health()`, `.close()`, `.create_tenant(name)`, `.issue_key(tenant_id, role, ttl_seconds=3600)`, `.revoke_key(key_id)`, `.authenticate(token)`; later ticket operations take raw token and authenticate in their transaction.
- `src/scopedesk/api.py`, `cli.py`, `tests/test_api*.py`, `test_cli.py`: controller owns HTTP/CLI integration.
- `scripts/demo.py`, packaging and CI: controller. Documentation reviewer owns only assigned docs after source interfaces settle.

For each feature: write focused failing behavior tests, run them, implement, run full suite and Ruff, inspect diff, scan staged files, commit/push and record actual evidence. Separate directories/repos isolate work; prior projects are read-only. Review focuses on tenant predicate omissions, secret leakage, revocation/expiry boundaries, stale writes, and audit atomicity. Direct database tampering is outside the application trust boundary.

References: [OWASP object authorization](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/), [Python secrets](https://docs.python.org/3/library/secrets.html). This is an original teaching implementation with substantial AI assistance, not a claim of independent authorship or production usage.
