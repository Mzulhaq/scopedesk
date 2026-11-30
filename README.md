# ScopeDesk

**In progress — credential foundation milestone.** A tenant-isolated support-ticket API built to demonstrate authorization boundaries and auditable SQL mutations. See [design and milestone plan](docs/design.md) for implemented and planned scope.

This milestone provides a versioned database, tenant/key provisioning, expiry/revocation, and authenticated identity. Ticket CRUD, pagination, audit history and the full demo are planned for later milestones.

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
