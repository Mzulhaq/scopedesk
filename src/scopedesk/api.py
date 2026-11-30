"""HTTP boundary. Tenant identity is derived exclusively from the bearer key."""

import json
import re

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from scopedesk.store import Database, DomainError


def bearer(request: Request) -> str:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise DomainError(401, "unauthorized")
    parts = headers[0].split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) != 46:
        raise DomainError(401, "unauthorized")
    return parts[1]


def version_tag(request: Request) -> int:
    values = request.headers.getlist("if-match")
    if not values:
        raise DomainError(428, "if_match_required")
    if len(values) != 1 or not re.fullmatch(r'"[1-9][0-9]{0,9}"', values[0]):
        raise DomainError(400, "invalid_if_match")
    version = int(values[0][1:-1])
    if version > 2_147_483_647:
        raise DomainError(400, "invalid_if_match")
    return version


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("nonfinite number")


async def ticket_body(request: Request, replace=False) -> dict:
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
        raise DomainError(415, "json_required")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 16_384:
            raise DomainError(413, "body_too_large")
        data.extend(chunk)
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant
        )
    except (ValueError, UnicodeError, RecursionError):
        raise DomainError(400, "invalid_json") from None
    allowed = {"title", "body", "status"} if replace else {"title", "body"}
    required = allowed if replace else {"title"}
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - allowed:
        raise DomainError(422, "invalid_ticket")
    return value


def ticket_response(ticket: dict, status=200) -> JSONResponse:
    return JSONResponse(ticket, status_code=status, headers={"ETag": f'"{ticket["version"]}"'})


def page_parameters(request: Request, audit=False) -> tuple[int, str | int | None]:
    pairs = request.query_params.multi_items()
    if any(key not in {"limit", "after"} for key, _ in pairs) or len(pairs) != len(dict(pairs)):
        raise DomainError(400, "invalid_query")
    limit = request.query_params.get("limit", "20")
    if not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > 100:
        raise DomainError(400, "invalid_limit")
    after = request.query_params.get("after")
    if audit:
        after = "0" if after is None else after
        if not re.fullmatch(r"0|[1-9][0-9]{0,9}", after) or int(after) > 2_147_483_647:
            raise DomainError(400, "invalid_cursor")
        after = int(after)
    return int(limit), after


def create_app(db: Database) -> FastAPI:
    app = FastAPI(title="ScopeDesk", version="0.1.0")

    @app.middleware("http")
    async def no_store(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(DomainError)
    async def domain_error(request, exc):
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else {}
        return JSONResponse({"error": exc.code}, status_code=exc.status, headers=headers)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, exc):
        return JSONResponse({"error": "database_unavailable"}, status_code=503)

    @app.get("/health")
    def health():
        return db.health()

    @app.get("/v1/whoami")
    def whoami(request: Request):
        return db.authenticate(bearer(request))

    async def authorize(request, roles):
        token = bearer(request)
        identity = await run_in_threadpool(db.authenticate, token)
        if identity["role"] not in roles:
            raise DomainError(403, "forbidden")
        return token

    @app.post("/v1/tickets")
    async def create_ticket(request: Request):
        token = await authorize(request, {"editor", "admin"})
        payload = await ticket_body(request)
        ticket = await run_in_threadpool(db.create_ticket, token, **payload)
        return ticket_response(ticket, 201)

    @app.get("/v1/tickets")
    def list_tickets(request: Request):
        token = bearer(request)
        db.authenticate(token)
        limit, after = page_parameters(request)
        return db.list_tickets(token, limit, after)

    @app.get("/v1/audit")
    def list_audit(request: Request):
        token = bearer(request)
        if db.authenticate(token)["role"] != "admin":
            raise DomainError(403, "forbidden")
        limit, after = page_parameters(request, audit=True)
        return db.list_audit(token, limit, after)

    @app.get("/v1/tickets/{ticket_id}")
    def get_ticket(ticket_id: str, request: Request):
        return ticket_response(db.get_ticket(bearer(request), ticket_id))

    @app.put("/v1/tickets/{ticket_id}")
    async def replace_ticket(ticket_id: str, request: Request):
        token = await authorize(request, {"editor", "admin"})
        version = version_tag(request)
        payload = await ticket_body(request, replace=True)
        ticket = await run_in_threadpool(db.replace_ticket, token, ticket_id, version, **payload)
        return ticket_response(ticket)

    @app.delete("/v1/tickets/{ticket_id}")
    async def delete_ticket(ticket_id: str, request: Request):
        token = await authorize(request, {"admin"})
        version = version_tag(request)
        await run_in_threadpool(db.delete_ticket, token, ticket_id, version)
        return Response(status_code=204)

    return app
