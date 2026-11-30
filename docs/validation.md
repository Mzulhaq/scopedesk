# Validation evidence

## Local checks — November 30, 2026

Windows, Python 3.11.9. Commands run from the repository root using the project virtual environment. The milestone ledger retains each actual push time and commit. Git history reflects incremental implementation and review fixes.

| Command / check | Observed result |
| --- | --- |
| `python -m pytest --cov=scopedesk --cov-report=term-missing -q` | 152 passed; 97% parent-process package statement coverage (403 statements, 12 missed) |
| `python -m ruff check .` / `python -m ruff format --check .` | Passed |
| `python -m pip check` after documented locked setup | No broken requirements |
| CLI plus loopback HTTP smoke | Tenant creation, key issuance and identity succeeded; revocation changed the next request to generic 401 |
| `python scripts/demo.py` | Actual loopback HTTP scenario passed; numeric results below; no credentials printed |
| `python -m build` | Built source distribution and platform-independent wheel |
| New environment: `python -m pip install -r requirements-runtime.lock`, then `python -m pip install --no-deps dist/scopedesk-0.1.0-py3-none-any.whl` | Clean installation passed; package import confirmed from that environment rather than editable source |
| Clean environment `python -m pip check` and `python scripts/demo.py` | No broken requirements; demo produced the same counts |
| Clean-wheel CLI and checked-in JSON examples | Help/entry point, provisioning, server startup, ticket creation and conditional replacement passed; revocation rejected the next request |
| Independent code/documentation review | No remaining material findings; separate demo run confirmed temporary-file cleanup |
| Publication review | 32 tracked/staged files scanned; no credential or private-path patterns found; all examples synthetic |

The store contention test starts eight writers with separate database engines/connections, all using version 1. One update succeeds, seven return 412, final version is 2, and audit history contains exactly creation plus the winning update. Audit-insert failure tests for create, replace and delete preserve both original ticket and event state. HTTP injection checks also verify generic 503 responses without synthetic SQL/credential text. These are correctness scenarios, not throughput or production measurements.

The role matrix, foreign/missing IDs, cross-tenant cursors, mass-assignment attempts, strict JSON, streamed body limit, expiry/revocation and CLI redaction are tested. No penetration-test or security-certification claim is made. Coverage includes application code in the test process; separate CLI execution is not merged into it.

## Reproduced HTTP demo counts

| Scenario | Observed result |
| --- | --- |
| Synthetic tickets created | 7 across 2 tenants |
| Viewer read / role denials | 1 allowed read; 3 denied writes/audit requests |
| Cross-tenant get / replace / delete | 3 identical `ticket_not_found` 404 responses |
| Eight competing HTTP replacements | 1 accepted, 7 stale-version conflicts |
| Ticket deletion and tenant A pagination | 1 deleted; 4 remaining tenant A tickets over 2 pages |
| Tenant-scoped audit history | 7 events for tenant A, 2 for tenant B |
| Credential lifecycle | 1 revoked-key 401, 1 replacement-key read, 1 expired-key 401 |

The demo waits for the actual SQLite database-clock expiry; no fake clock or external service is used. It closes the server and engine before deleting its temporary database. Tokens remain in memory for this synthetic run and are not included in the output. An additional forced-failure cleanup probe also closed the listener and removed the temporary database.

## Remote checks

All three SQLite/PostgreSQL jobs passed in [pagination milestone run 46437895960](https://github.com/Mzulhaq/scopedesk/actions/runs/46437895960), commit `44a593f8e69ecc499077e4afc0bbc75fe4e02e90`. This exercises Python 3.11/3.13 on Linux and PostgreSQL 17 integration on Python 3.11. Earlier credential and lifecycle increments also passed their workflows.

All five jobs in [implementation run 46438936981](https://github.com/Mzulhaq/scopedesk/actions/runs/46438936981) passed at commit `9cec86daec4384a9c55c03e11dbf9f6cbfdf7769`:

| Job | Verified checks |
| --- | --- |
| Python 3.11 / SQLite, Linux | Locked installation, dependency consistency, Ruff, tests with coverage, real HTTP demo, source/wheel build |
| Python 3.13 / SQLite, Linux | Same checks on Python 3.13 |
| Python 3.11 / PostgreSQL 17, Linux | Same checks; database tests use PostgreSQL, standalone demo uses SQLite |
| Python 3.11 / Windows | Locked installation, tests and real HTTP demo |
| Container | `docker build -t scopedesk .` and `docker run --rm --network none scopedesk` |

Docker is not installed on the local workstation; GitHub Actions verified the build and nonroot, network-disabled HTTP demo. These results establish the named scenarios and environments, not production reliability or security certification. Subsequent documentation commits run the same [CI workflow](https://github.com/Mzulhaq/scopedesk/actions/workflows/ci.yml). The local portfolio ledger verifies the final published commit and workflow before marking the week complete.
