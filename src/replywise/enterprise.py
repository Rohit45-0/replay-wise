"""A separate, durable inquiry path for the Enterprise pilot."""
import hashlib
import hmac
import json
import logging

import boto3
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .access import database, seal, settings
from .config import Settings
from .pilot_models import EnterpriseInquiry, now

router = APIRouter(prefix="/api/enterprise")
log = logging.getLogger("replywise.enterprise")


class Inquiry(BaseModel):
    organization: str = Field(min_length=2, max_length=120)
    email: EmailStr
    team_size: int = Field(ge=2, le=100000)
    note: str = Field(default="", max_length=800)
    website: str = Field(default="", max_length=200)


@router.post("/inquiries", status_code=201)
def inquire(data: Inquiry, db: Session = Depends(database), cfg: Settings = Depends(settings)):
    if not cfg.vault_key:
        raise HTTPException(503, "Enterprise inquiries are temporarily unavailable.")
    if data.website:
        return {"received": True}
    email = str(data.email).lower()
    digest = hmac.new(cfg.vault_key.encode(), email.encode(), hashlib.sha256).hexdigest()
    recent = db.scalar(select(func.count()).select_from(EnterpriseInquiry).where(
        EnterpriseInquiry.email_digest == digest, EnterpriseInquiry.created_at >= now() - 86400))
    if recent >= 3:
        raise HTTPException(429, "Please wait before sending another inquiry.")
    details = {"organization": data.organization.strip(), "email": email,
               "team_size": data.team_size, "note": data.note.strip()}
    inquiry = EnterpriseInquiry(email_digest=digest, details=seal(cfg, json.dumps(details)))
    db.add(inquiry)
    db.commit()
    if cfg.enterprise_topic:
        try:
            boto3.client("sns", region_name=cfg.region).publish(
                TopicArn=cfg.enterprise_topic, Subject="Replywise Enterprise pilot inquiry",
                Message=json.dumps({"id": str(inquiry.id), **details}))
        except Exception:
            log.warning("Enterprise inquiry notification failed; request remains stored")
    return {"received": True}
