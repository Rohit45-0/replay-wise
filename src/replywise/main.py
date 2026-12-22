from collections.abc import Generator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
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
        yield

    app = FastAPI(
        title="Replywise API",
        version="0.1.0",
        description="Backend foundation for safe, unsent email reply drafts.",
        lifespan=lifespan,
    )
    app.state.database = database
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
        if runtime_settings.environment.lower() not in {"development", "test"}:
            raise HTTPException(status_code=404, detail="Not found.")

    @app.get("/health", response_model=HealthRead, tags=["operations"])
    def health(request: Request) -> HealthRead:
        healthy = request.app.state.database.healthcheck()
        return HealthRead(
            status="ok" if healthy else "degraded",
            database="ok" if healthy else "unavailable",
        )

    @app.get("/v1/product", tags=["product"])
    def product_contract() -> dict[str, str | bool]:
        return {
            "name": "Replywise",
            "automatic_sending": False,
            "drafts_require_human_send": True,
            "live_provider_integrations": False,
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

