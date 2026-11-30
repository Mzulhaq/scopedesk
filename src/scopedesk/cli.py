"""Trusted local provisioning and loopback server commands."""

import argparse
import json
import os
import sys

import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from scopedesk.api import create_app
from scopedesk.store import Database, DomainError


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's normal diagnostic echoes supplied values, including DB passwords.
        self.exit(2, json.dumps({"error": "invalid_command_arguments"}) + "\n")


def main(argv=None) -> int:
    parser = SafeParser(prog="scopedesk")
    parser.add_argument(
        "--database-url", default=os.getenv("SCOPEDESK_DATABASE_URL", "sqlite:///scopedesk.db")
    )
    commands = parser.add_subparsers(dest="command", required=True)
    tenant = commands.add_parser("tenant-create")
    tenant.add_argument("name")
    key = commands.add_parser("key-issue")
    key.add_argument("tenant_id")
    key.add_argument("--role", choices=["viewer", "editor", "admin"], required=True)
    key.add_argument("--ttl", type=int, default=3600)
    revoke = commands.add_parser("key-revoke")
    revoke.add_argument("key_id")
    server = commands.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if args.command == "serve" and not 0 <= args.port <= 65535:
        parser.error("invalid port")
    db = None
    try:
        db = Database(args.database_url)
        db.initialize()
        if args.command == "serve":
            uvicorn.run(create_app(db), host=args.host, port=args.port, access_log=False)
            return 0
        if args.command == "tenant-create":
            result = db.create_tenant(args.name)
        elif args.command == "key-issue":
            result = db.issue_key(args.tenant_id, args.role, args.ttl)
        else:
            result = {"revoked": db.revoke_key(args.key_id)}
        print(json.dumps(result))
        return 0
    except DomainError as exc:
        print(json.dumps({"error": exc.code}), file=sys.stderr)
        return 1
    except (ValueError, SQLAlchemyError):
        print(json.dumps({"error": "database_configuration_or_operation_failed"}), file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.close()


if __name__ == "__main__":
    raise SystemExit(main())
