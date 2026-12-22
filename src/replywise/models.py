import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from replywise.database import Base


class MailProvider(str, enum.Enum):
    outlook = "outlook"
    gmail = "gmail"


class AuthorizationState(str, enum.Enum):
    pending = "pending"
    connected = "connected"
    revoked = "revoked"


class MonitoringState(str, enum.Enum):
    inactive = "inactive"
    active = "active"
    paused = "paused"


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    owner_email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    mailbox_connections: Mapped[list["MailboxConnection"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )
    preferences: Mapped["WorkspacePreferences | None"] = relationship(
        back_populates="workspace", cascade="all, delete-orphan", uselist=False
    )


class MailboxConnection(Base):
    __tablename__ = "mailbox_connections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    provider: Mapped[MailProvider] = mapped_column(Enum(MailProvider), nullable=False)
    mailbox_email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    authorization_state: Mapped[AuthorizationState] = mapped_column(
        Enum(AuthorizationState), nullable=False, default=AuthorizationState.pending
    )
    monitoring_state: Mapped[MonitoringState] = mapped_column(
        Enum(MonitoringState), nullable=False, default=MonitoringState.inactive
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    workspace: Mapped[Workspace] = relationship(back_populates="mailbox_connections")


class WorkspacePreferences(Base):
    __tablename__ = "workspace_preferences"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id"), nullable=False, unique=True
    )
    reply_tone: Mapped[str] = mapped_column(String(60), nullable=False, default="professional")
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    automatic_drafts_enabled: Mapped[bool] = mapped_column(nullable=False, default=False)
    hold_high_risk_messages: Mapped[bool] = mapped_column(nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    workspace: Mapped[Workspace] = relationship(back_populates="preferences")

