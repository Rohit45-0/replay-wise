"""Pilot state. Workspace is the tenant boundary for every record."""
import time
import uuid

from sqlalchemy import BigInteger, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def now() -> int:
    return int(time.time())


class Account(Base):
    __tablename__ = "accounts"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    subject: Mapped[str] = mapped_column(String(128), unique=True)
    username: Mapped[str] = mapped_column(String(320))
    trial_until: Mapped[int] = mapped_column(BigInteger)
    stripe_customer: Mapped[str | None] = mapped_column(String(128), unique=True)
    paid_until: Mapped[int] = mapped_column(BigInteger, default=0)
    mailbox_key: Mapped[str | None] = mapped_column(String(160), unique=True)
    mailbox_email: Mapped[str] = mapped_column(String(320), default="")
    token_cache: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(default=False)
    gmail_history_id: Mapped[str | None] = mapped_column(String(40))
    calendar_token_cache: Mapped[str] = mapped_column(Text, default="")
    calendar_timezone: Mapped[str] = mapped_column(String(80), default="UTC")

    @property
    def provider(self):
        if not self.mailbox_key:
            return None
        return "gmail" if self.mailbox_key.startswith("gmail:") else "outlook"

    cursor: Mapped[int] = mapped_column(BigInteger, default=0)
    window_end: Mapped[int] = mapped_column(BigInteger, default=0)
    next_page: Mapped[str] = mapped_column(Text, default="")
    since: Mapped[int] = mapped_column(BigInteger, default=0)
    last_poll: Mapped[int] = mapped_column(BigInteger, default=0)
    daily_limit: Mapped[int] = mapped_column(default=20)
    exclusions: Mapped[str] = mapped_column(Text, default="")
    start_hour: Mapped[int] = mapped_column(default=0)
    end_hour: Mapped[int] = mapped_column(default=24)
    error: Mapped[str] = mapped_column(String(160), default="")


class Login(Base):
    __tablename__ = "logins"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.workspace_id"), index=True)
    expires: Mapped[int] = mapped_column(BigInteger)
    flow: Mapped[str] = mapped_column(Text, default="")
    flow_until: Mapped[int] = mapped_column(BigInteger, default=0)


class Source(Base):
    __tablename__ = "approved_sources"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.workspace_id"), index=True)
    recipient: Mapped[str] = mapped_column(String(320))
    title: Mapped[str] = mapped_column(String(100))
    content: Mapped[str] = mapped_column(Text)


class Job(Base):
    __tablename__ = "mail_jobs"
    __table_args__ = (UniqueConstraint("workspace_id", "mailbox_key", "message_id"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.workspace_id"), index=True)
    mailbox_key: Mapped[str] = mapped_column(String(160))
    message_id: Mapped[str] = mapped_column(String(600))
    received: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    reason: Mapped[str] = mapped_column(String(160), default="")
    title: Mapped[str] = mapped_column(Text, default="")
    source_ids: Mapped[str] = mapped_column(Text, default="")
    draft_id: Mapped[str] = mapped_column(String(600), default="")
    model_at: Mapped[int] = mapped_column(BigInteger, default=0)


class Audit(Base):
    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.workspace_id"), index=True)
    kind: Mapped[str] = mapped_column(String(120))
    at: Mapped[int] = mapped_column(BigInteger, default=now)


class EnterpriseInquiry(Base):
    __tablename__ = "enterprise_inquiries"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email_digest: Mapped[str] = mapped_column(String(64), index=True)
    details: Mapped[str] = mapped_column(Text)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)


class CalendarProposal(Base):
    __tablename__ = "calendar_proposals"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.workspace_id"), index=True)
    details: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(24), default="pending")
    created_at: Mapped[int] = mapped_column(BigInteger, default=now)
