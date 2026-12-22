from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from replywise.models import AuthorizationState, MailProvider, MonitoringState


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    owner_email: EmailStr


class WorkspaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    owner_email: EmailStr
    created_at: datetime


class MailboxConnectionCreate(BaseModel):
    provider: MailProvider
    mailbox_email: EmailStr


class MailboxConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    provider: MailProvider
    mailbox_email: EmailStr
    authorization_state: AuthorizationState
    monitoring_state: MonitoringState
    created_at: datetime


class PreferencesUpdate(BaseModel):
    reply_tone: str = Field(default="professional", min_length=2, max_length=60)
    signature: str = Field(default="", max_length=2000)
    automatic_drafts_enabled: bool = False
    hold_high_risk_messages: bool = True


class PreferencesRead(PreferencesUpdate):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    updated_at: datetime


class HealthRead(BaseModel):
    status: str
    database: str

