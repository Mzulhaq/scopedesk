# ScopeDesk interview guide

## Walkthrough

1. Describe the problem. Multiple tenants share a support-ticket API and database. Every operation must use the tenant and permissions of the authenticated caller.
2. Provision two synthetic tenants and issue keys through the local CLI. Send each key in `Authorization: Bearer TOKEN`. Use a viewer to read, an editor to create and replace, and an admin to delete and read audit history. Each key grants access within one tenant.
3. Create a ticket and read it back with its `ETag`. Replace it using that value in `If-Match`. Repeat the request with the old tag to get `412`, then show that an authorized key for the other tenant receives the same `404` as for an unknown ticket.
4. Explain how SQLAlchemy Core updates the ticket and writes audit metadata in one transaction. Show the matching audit entry, and explain how the ticket mutation rolls back if the insert fails.

ScopeDesk is an educational implementation. Its authorization guarantees assume a trusted operator and database. Use the [README](../README.md) for runnable commands and the [design](design.md) for the full contract.

## Interview questions

1. **Why put the tenant in the SQL predicate when ticket IDs are UUIDs?** UUIDs identify objects. The key supplies the authorized tenant, so an object lookup or mutation must match both tenant ID and ticket ID. A wrong-tenant ID and an unknown ID produce the same `404`.
2. **Where are role permissions enforced?** The stored key binds the caller to a tenant and role. Storage methods check permissions before looking up a ticket for a restricted operation. Viewers read, editors can also create and replace, and admins can also delete and read audit history. An invalid credential yields `401`, while an authenticated key with insufficient permission yields `403` on a well-formed request.
3. **Why use SHA-256 for these API keys?** A key starts with 32 cryptographically random bytes. Its high entropy makes guessing from the stored digest impractical. The opaque token is shown once on issuance, and authentication looks up its digest. Human-chosen passwords have much lower entropy and call for a salted, deliberately expensive password hash.
4. **When do expiry and revocation take effect?** Authentication checks the stored key on every authenticated request. Expiry uses database time at whole-second precision. Operations authorized before the key expires or its revocation commits may finish. A later authentication rejects the expired or revoked key.
5. **How does `If-Match` prevent a lost update?** The strong ETag represents the current ticket version. The update or delete compares the supplied version in the same SQL statement that applies the change, alongside tenant and ticket ID. A successful replacement increments the version, so a second replacement using the old tag returns `412` if the ticket still exists. A missing tag returns `428` and a malformed tag returns `400`.
6. **What does an audit event capture?** Each successful ticket change writes tenant ID, ticket ID, actor key ID, action, version, and time. Ticket content, raw credentials, and key digests stay out of the audit record. The transaction commits both writes together, and the audit record survives ticket deletion.
7. **What does keyset pagination guarantee?** Ticket pages use an ascending UUID order, an `after` cursor, and a bounded page size. The tenant predicate applies to every page, regardless of the cursor value. Audit pages use increasing event IDs and the same tenant restriction. Each request reads current data, so a ticket inserted with an ID before the cursor can be missed during a multi-page walk. PostgreSQL audit sequence IDs can also commit out of order, so audit pagination is browsing, not a lossless change feed.

## Practice exercise

Extend ticket listing with an optional `status` filter that accepts `open` or `closed`. Apply the filter alongside the authenticated tenant and cursor predicates. Use fixtures with both statuses in two tenants. Check that filtered pages contain only matching tickets from the caller’s tenant, including when `after` is a made-up UUID or a UUID from the other tenant. Check that an unsupported status is rejected and that omitting the filter preserves existing pagination behavior.

## Draft résumé bullets

Use these as drafts. Review and understand the AI-assisted implementation first, then rewrite each bullet to reflect your own contributions and the behavior you verified.

- Developed a Python and FastAPI support-ticket API with tenant-scoped SQL queries, role-based permissions, and expiring, revocable API keys.
- Implemented conditional ticket updates and deletes with versioned ETags and transactional audit history using SQLAlchemy Core.
