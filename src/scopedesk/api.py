"""HTTP boundary. Tenant identity is derived exclusively from the bearer key."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from scopedesk.store import Database, DomainError


def bearer(request: Request) -> str:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise DomainError(401, "unauthorized")
    parts = headers[0].split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) != 46:
        raise DomainError(401, "unauthorized")
    return parts[1]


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

    return app
