"""SQLAlchemy Core storage for ScopeDesk."""

import hashlib
import re
import secrets
from collections.abc import Callable
from unicodedata import category
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.exc import ArgumentError

SCHEMA_VERSION = 1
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
            or any(category(character) in ("Cc", "Cs") for character in name)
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
