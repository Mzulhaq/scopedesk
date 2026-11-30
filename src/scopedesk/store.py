"""SQLAlchemy Core storage for ScopeDesk."""

import hashlib
import re
import secrets
from collections.abc import Callable, Sequence
from unicodedata import category
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    and_,
    create_engine,
    delete,
    event,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.engine import URL, Connection, RowMapping, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.sql.expression import ColumnElement

SCHEMA_VERSION = 1
MAX_VERSION = 2_147_483_647
MAX_AUDIT_ID = 2_147_483_647
ROLES = frozenset(("viewer", "editor", "admin"))
TOKEN_PATTERN = re.compile(r"sd_[A-Za-z0-9_-]{43}")

metadata = MetaData()
schema_version = Table(
    "schema_version",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("version", Integer, nullable=False),
    CheckConstraint("id = 1", name="schema_version_singleton"),
)
tenants = Table(
    "tenants",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(80), nullable=False),
)
api_keys = Table(
    "api_keys",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("tenant_id", String(36), ForeignKey("tenants.id"), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("role", String(6), nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    Column("revoked_at", BigInteger),
    CheckConstraint("role IN ('viewer', 'editor', 'admin')", name="api_keys_valid_role"),
)
tickets = Table(
    "tickets",
    metadata,
    Column("tenant_id", String(36), ForeignKey("tenants.id"), primary_key=True),
    Column("id", String(36), primary_key=True),
    Column("title", String(120), nullable=False),
    Column("body", String(2000), nullable=False),
    Column("status", String(6), nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("updated_at", BigInteger, nullable=False),
    CheckConstraint("status IN ('open', 'closed')", name="tickets_valid_status"),
    CheckConstraint(f"version BETWEEN 1 AND {MAX_VERSION}", name="tickets_valid_version"),
)
audit_events = Table(
    "audit_events",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("tenant_id", String(36), ForeignKey("tenants.id"), nullable=False),
    Column("ticket_id", String(36), nullable=False),
    Column("actor_key_id", String(36), ForeignKey("api_keys.id"), nullable=False),
    Column("action", String(7), nullable=False),
    Column("version", Integer, nullable=False),
    Column("occurred_at", BigInteger, nullable=False),
    CheckConstraint("action IN ('created', 'updated', 'deleted')", name="audit_valid_action"),
)
Index("ix_audit_events_tenant_id_id", audit_events.c.tenant_id, audit_events.c.id)


class DomainError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def _canonical_uuid(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _has_unsafe_text(value: str, allowed_controls: str = "") -> bool:
    return any(
        category(character) in ("Cc", "Cs") and character not in allowed_controls
        for character in value
    )


def _validate_ticket_fields(title: str, body: str, status: str) -> None:
    if (
        not isinstance(title, str)
        or not 1 <= len(title) <= 120
        or not title.strip()
        or _has_unsafe_text(title)
        or not isinstance(body, str)
        or len(body) > 2000
        or _has_unsafe_text(body, allowed_controls="\n\t")
        or not isinstance(status, str)
        or status not in ("open", "closed")
    ):
        raise DomainError(422, "invalid_ticket")


def _validate_ticket_version(version: int) -> None:
    if type(version) is not int or not 1 <= version <= MAX_VERSION:
        raise DomainError(400, "invalid_version")


def _ticket_scope(tenant_id: str, ticket_id: str) -> ColumnElement[bool]:
    if not _canonical_uuid(ticket_id):
        raise DomainError(404, "ticket_not_found")
    return and_(tickets.c.tenant_id == tenant_id, tickets.c.id == ticket_id)


def _current_ticket_version(conn: Connection, scope: ColumnElement[bool]) -> int:
    version = conn.scalar(select(tickets.c.version).where(scope))
    if version is None:
        raise DomainError(404, "ticket_not_found")
    return version


def _record_ticket_event(
    conn: Connection,
    actor: dict[str, str],
    ticket_id: str,
    action: str,
    version: int,
    occurred_at: int,
) -> None:
    conn.execute(
        insert(audit_events).values(
            tenant_id=actor["tenant_id"],
            ticket_id=ticket_id,
            actor_key_id=actor["key_id"],
            action=action,
            version=version,
            occurred_at=occurred_at,
        )
    )


def _validate_page_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise DomainError(400, "invalid_limit")


def _page(rows: Sequence[RowMapping], limit: int) -> dict[str, object]:
    return {
        "items": [dict(row) for row in rows[:limit]],
        "next_after": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


class Database:
    def __init__(self, url: str | URL, clock: Callable[[Connection], int] | None = None):
        try:
            parsed = make_url(url)
        except (ArgumentError, ValueError):
            raise DomainError(400, "invalid_database_url") from None

        if parsed.drivername in ("sqlite", "sqlite+pysqlite"):
            if (
                not parsed.database
                or parsed.database == ":memory:"
                or parsed.database.startswith("file:")
                or parsed.query
                or parsed.host is not None
                or parsed.port is not None
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise DomainError(400, "invalid_database_url")
            connect_args = {"timeout": 5.0}
        elif parsed.drivername == "postgresql+psycopg":
            connect_args = {"options": "-c lock_timeout=5000"}
        else:
            raise DomainError(400, "invalid_database_url")

        self.engine = create_engine(parsed, connect_args=connect_args, hide_parameters=True)
        self.clock = clock

        if self.engine.dialect.name == "sqlite":

            @event.listens_for(self.engine, "connect")
            def enable_foreign_keys(dbapi_connection, _record):
                dbapi_connection.execute("PRAGMA foreign_keys = ON").close()

    def initialize(self) -> None:
        """Initialize an empty database or ensure the known schema is present."""
        with self.engine.begin() as conn:
            if conn.dialect.name == "sqlite":
                # SQLite's legacy transaction mode otherwise runs DDL outside the transaction.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            current_tables = set(inspect(conn).get_table_names())
            has_version = schema_version.name in current_tables
            if has_version:
                self._require_schema_version(conn)
            elif current_tables.intersection(metadata.tables):
                raise DomainError(503, "schema_unavailable")
            metadata.create_all(conn)
            if not has_version:
                conn.execute(insert(schema_version).values(id=1, version=SCHEMA_VERSION))

    def health(self) -> dict[str, str | int]:
        with self.engine.begin() as conn:
            self._require_schema_version(conn)
        return {"status": "ok", "schema_version": SCHEMA_VERSION}

    def close(self) -> None:
        self.engine.dispose()

    def create_tenant(self, name: str) -> dict[str, str]:
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 80
            or not name.strip()
            or _has_unsafe_text(name)
        ):
            raise DomainError(400, "invalid_tenant_name")

        tenant = {"id": str(uuid4()), "name": name}
        with self.engine.begin() as conn:
            self._require_schema_version(conn)
            conn.execute(insert(tenants).values(**tenant))
        return tenant

    def issue_key(self, tenant_id: str, role: str, ttl_seconds: int = 3600) -> dict[str, str | int]:
        if not _canonical_uuid(tenant_id):
            raise DomainError(400, "invalid_tenant_id")
        if not isinstance(role, str) or role not in ROLES:
            raise DomainError(400, "invalid_role")
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 86_400:
            raise DomainError(400, "invalid_ttl")

        token = f"sd_{secrets.token_urlsafe(32)}"
        with self.engine.begin() as conn:
            self._require_schema_version(conn)
            if conn.scalar(select(tenants.c.id).where(tenants.c.id == tenant_id)) is None:
                raise DomainError(404, "tenant_not_found")
            key = {
                "id": str(uuid4()),
                "tenant_id": tenant_id,
                "role": role,
                "expires_at": self._now(conn) + ttl_seconds,
            }
            conn.execute(insert(api_keys).values(**key, token_hash=_token_hash(token)))
        return {**key, "token": token}

    def revoke_key(self, key_id: str) -> bool:
        if not _canonical_uuid(key_id):
            return False

        with self.engine.begin() as conn:
            self._require_schema_version(conn)
            result = conn.execute(
                update(api_keys)
                .where(api_keys.c.id == key_id)
                .values(revoked_at=func.coalesce(api_keys.c.revoked_at, self._now(conn)))
            )
            return result.rowcount == 1

    def authenticate(self, token: str | None) -> dict[str, str]:
        with self.engine.begin() as conn:
            return self._authenticate(conn, token)

    def create_ticket(self, token: str, title: str, body: str = "") -> dict[str, str | int]:
        with self.engine.begin() as conn:
            actor = self._authenticate(conn, token)
            if actor["role"] not in ("editor", "admin"):
                raise DomainError(403, "forbidden")
            _validate_ticket_fields(title, body, "open")

            now = self._now(conn)
            ticket_id = str(uuid4())
            ticket = {
                "id": ticket_id,
                "tenant_id": actor["tenant_id"],
                "title": title,
                "body": body,
                "status": "open",
                "version": 1,
                "created_at": now,
                "updated_at": now,
            }
            conn.execute(insert(tickets).values(**ticket))
            _record_ticket_event(conn, actor, ticket_id, "created", 1, now)
            return ticket

    def get_ticket(self, token: str, ticket_id: str) -> dict[str, str | int]:
        with self.engine.begin() as conn:
            actor = self._authenticate(conn, token)
            scope = _ticket_scope(actor["tenant_id"], ticket_id)
            ticket = conn.execute(select(tickets).where(scope)).mappings().one_or_none()
            if ticket is None:
                raise DomainError(404, "ticket_not_found")
            return dict(ticket)

    def replace_ticket(
        self, token: str, ticket_id: str, version: int, title: str, body: str, status: str
    ) -> dict[str, str | int]:
        with self.engine.begin() as conn:
            actor = self._authenticate(conn, token)
            if actor["role"] not in ("editor", "admin"):
                raise DomainError(403, "forbidden")
            scope = _ticket_scope(actor["tenant_id"], ticket_id)
            _validate_ticket_version(version)
            _validate_ticket_fields(title, body, status)

            now = self._now(conn)
            replacement = (
                conn.execute(
                    update(tickets)
                    .where(scope, tickets.c.version == version, tickets.c.version < MAX_VERSION)
                    .values(
                        title=title,
                        body=body,
                        status=status,
                        version=tickets.c.version + 1,
                        updated_at=now,
                    )
                    .returning(tickets)
                )
                .mappings()
                .one_or_none()
            )
            if replacement is None:
                if _current_ticket_version(conn, scope) == version == MAX_VERSION:
                    raise DomainError(409, "version_exhausted")
                raise DomainError(412, "stale_version")

            _record_ticket_event(conn, actor, ticket_id, "updated", replacement["version"], now)
            return dict(replacement)

    def delete_ticket(self, token: str, ticket_id: str, version: int) -> None:
        with self.engine.begin() as conn:
            actor = self._authenticate(conn, token)
            if actor["role"] != "admin":
                raise DomainError(403, "forbidden")
            scope = _ticket_scope(actor["tenant_id"], ticket_id)
            _validate_ticket_version(version)

            deleted = conn.execute(
                delete(tickets).where(scope, tickets.c.version == version).returning(tickets.c.id)
            ).scalar_one_or_none()
            if deleted is None:
                _current_ticket_version(conn, scope)
                raise DomainError(412, "stale_version")

            _record_ticket_event(conn, actor, ticket_id, "deleted", version, self._now(conn))

    def list_tickets(
        self, token: str, limit: int = 20, after: str | None = None
    ) -> dict[str, object]:
        with self.engine.begin() as conn:
            actor = self._authenticate(conn, token)
            _validate_page_limit(limit)
            if after is not None and not _canonical_uuid(after):
                raise DomainError(400, "invalid_cursor")

            query = select(tickets).where(tickets.c.tenant_id == actor["tenant_id"])
            if after is not None:
                query = query.where(tickets.c.id > after)
            rows = conn.execute(query.order_by(tickets.c.id).limit(limit + 1)).mappings().all()
            return _page(rows, limit)

    def list_audit(self, token: str, limit: int = 20, after: int = 0) -> dict[str, object]:
        with self.engine.begin() as conn:
            actor = self._authenticate(conn, token)
            if actor["role"] != "admin":
                raise DomainError(403, "forbidden")
            _validate_page_limit(limit)
            if type(after) is not int or not 0 <= after <= MAX_AUDIT_ID:
                raise DomainError(400, "invalid_cursor")

            query = (
                select(audit_events)
                .where(audit_events.c.tenant_id == actor["tenant_id"], audit_events.c.id > after)
                .order_by(audit_events.c.id)
                .limit(limit + 1)
            )
            return _page(conn.execute(query).mappings().all(), limit)

    def _authenticate(self, conn: Connection, token: str | None) -> dict[str, str]:
        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            raise DomainError(401, "unauthorized")

        self._require_schema_version(conn)
        identity = (
            conn.execute(
                select(api_keys.c.tenant_id, api_keys.c.id.label("key_id"), api_keys.c.role).where(
                    api_keys.c.token_hash == _token_hash(token),
                    api_keys.c.revoked_at.is_(None),
                    api_keys.c.expires_at > self._now(conn),
                )
            )
            .mappings()
            .one_or_none()
        )
        if identity is None:
            raise DomainError(401, "unauthorized")
        return dict(identity)

    def _now(self, conn: Connection) -> int:
        if self.clock is not None:
            return self.clock(conn)
        if conn.dialect.name == "sqlite":
            return conn.scalar(text("SELECT CAST(strftime('%s', 'now') AS BIGINT)"))
        return conn.scalar(
            text("SELECT CAST(floor(EXTRACT(EPOCH FROM clock_timestamp())) AS BIGINT)")
        )

    def _require_schema_version(self, conn: Connection) -> None:
        if not inspect(conn).has_table(schema_version.name):
            raise DomainError(503, "schema_unavailable")
        version = conn.execute(select(schema_version.c.id, schema_version.c.version).limit(2))
        if version.all() != [(1, SCHEMA_VERSION)]:
            raise DomainError(503, "schema_unavailable")
