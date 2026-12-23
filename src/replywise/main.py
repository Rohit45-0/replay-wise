from collections.abc import Generator
from contextlib import asynccontextmanager
from uuid import UUID
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from . import billing, calendar, enterprise, gmail_auth, identity, outlook, workspace
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from replywise.config import Settings, get_settings
from replywise.database import Database
from replywise.models import MailboxConnection, Workspace, WorkspacePreferences
from replywise.schemas import (
    HealthRead,
    MailboxConnectionCreate,
    MailboxConnectionRead,
    PreferencesRead,
    PreferencesUpdate,
    WorkspaceCreate,
    WorkspaceRead,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    runtime_settings = settings or get_settings()
    database = Database(runtime_settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if runtime_settings.creates_schema_on_start:
            database.create_schema()
        try:
            yield
        finally:
            database.engine.dispose()

    app = FastAPI(
        docs_url=None if runtime_settings.secure_cookies else "/docs",
        redoc_url=None,
        title="Replywise API",
        version="0.1.0",
        description="Backend foundation for safe, unsent email reply drafts.",
        lifespan=lifespan,
    )
    app.state.database = database
    app.state.settings = runtime_settings
    for module in (identity, outlook, gmail_auth, calendar, workspace, billing, enterprise):
        app.include_router(module.router)
    assets = Path(__file__).with_name("web")
    app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/", include_in_schema=False)
    @app.get("/app", include_in_schema=False)
    @app.get("/privacy", include_in_schema=False)
    @app.get("/terms", include_in_schema=False)
    def website(request: Request):
        page = {"/": "index", "/app": "workspace"}.get(request.url.path, "policies")
        return FileResponse(assets / f"{page}.html")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({"detail": "Check the fields and try again."}, status_code=422)

    @app.middleware("http")
    async def browser_security(request: Request, call_next):
        if runtime_settings.public_url.startswith("https://") and request.method in {"GET", "HEAD"}:
            host = request.url.hostname or ""
            apex = runtime_settings.public_url.removeprefix("https://").rstrip("/")
            old_website = host.endswith(f".execute-api.{runtime_settings.region}.amazonaws.com") and request.url.path in {
                "/", "/app", "/privacy", "/terms"}
            if host == "www." + apex or old_website:
                target = runtime_settings.public_url.rstrip("/") + request.url.path
                if request.url.query:
                    target += "?" + request.url.query
                return RedirectResponse(target, status_code=308, headers={"Cache-Control": "no-store"})
        if (request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"}
                and request.url.path != "/api/billing/webhook"
                and (request.headers.get("origin") != runtime_settings.public_url.rstrip("/")
                     or request.headers.get("x-replywise-action") != "1")):
            return JSONResponse({"detail": "Use the Replywise website for this action."}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response
    app.add_middleware(
        CORSMiddleware,
        allow_origins=runtime_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type", "X-Request-ID"],
    )

    def get_session(request: Request) -> Generator[Session, None, None]:
        yield from request.app.state.database.session()

    def require_development_mode() -> None:
        if not (runtime_settings.environment == "test" or
                (runtime_settings.environment == "development" and runtime_settings.allow_dev_routes)):
            raise HTTPException(status_code=404, detail="Not found.")

    @app.get("/health", response_model=HealthRead, tags=["operations"])
    def health(request: Request):
        healthy = request.app.state.database.healthcheck()
        if not healthy:
            return JSONResponse({"status": "degraded", "database": "unavailable"}, status_code=503)
        return HealthRead(
            status="ok" if healthy else "degraded",
            database="ok" if healthy else "unavailable",
        )

    @app.get("/v1/product", tags=["product"])
    def product_contract() -> dict[str, str | bool | int]:
        return {
            "name": "Replywise",
            "automatic_sending": False,
            "drafts_require_human_send": True,
            "live_provider_integrations": bool((runtime_settings.microsoft_id or gmail_auth.configured(runtime_settings)) and runtime_settings.model),
            "gmail_configured": gmail_auth.configured(runtime_settings),
            "account_setup": bool(runtime_settings.cognito_client),
            "trial_days": runtime_settings.trial_days,
            "support": runtime_settings.support_email,
        }

    @app.post(
        "/v1/development/workspaces",
        response_model=WorkspaceRead,
        status_code=status.HTTP_201_CREATED,
        tags=["development onboarding"],
    )
    def create_workspace(
        payload: WorkspaceCreate,
        _: None = Depends(require_development_mode),
        session: Session = Depends(get_session),
    ) -> Workspace:
        workspace = Workspace(name=payload.name.strip(), owner_email=str(payload.owner_email).lower())
        session.add(workspace)
        try:
            session.commit()
        except IntegrityError as error:
            session.rollback()
            raise HTTPException(status_code=409, detail="A workspace already exists for this owner email.") from error
        session.refresh(workspace)
        return workspace

    @app.post(
        "/v1/development/workspaces/{workspace_id}/mailbox-connections",
        response_model=MailboxConnectionRead,
        status_code=status.HTTP_201_CREATED,
        tags=["development onboarding"],
    )
    def create_mailbox_connection(
        workspace_id: UUID,
        payload: MailboxConnectionCreate,
        _: None = Depends(require_development_mode),
        session: Session = Depends(get_session),
    ) -> MailboxConnection:
        workspace = session.get(Workspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found.")

        connection = MailboxConnection(
            workspace_id=workspace.id,
            provider=payload.provider,
            mailbox_email=str(payload.mailbox_email).lower(),
        )
        session.add(connection)
        try:
            session.commit()
        except IntegrityError as error:
            session.rollback()
            raise HTTPException(status_code=409, detail="This mailbox is already registered.") from error
        session.refresh(connection)
        return connection

    @app.put(
        "/v1/development/workspaces/{workspace_id}/preferences",
        response_model=PreferencesRead,
        tags=["development onboarding"],
    )
    def update_preferences(
        workspace_id: UUID,
        payload: PreferencesUpdate,
        _: None = Depends(require_development_mode),
        session: Session = Depends(get_session),
    ) -> WorkspacePreferences:
        workspace = session.get(Workspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found.")

        preferences = session.scalar(
            select(WorkspacePreferences).where(WorkspacePreferences.workspace_id == workspace.id)
        )
        if preferences is None:
            preferences = WorkspacePreferences(workspace_id=workspace.id)
            session.add(preferences)

        for field, value in payload.model_dump().items():
            setattr(preferences, field, value)
        session.commit()
        session.refresh(preferences)
        return preferences

    return app


app = create_app()

