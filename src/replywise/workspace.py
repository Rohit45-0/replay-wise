from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .access import account, audit, database, entitled, seal, settings, unseal
from .gmail_auth import configured as gmail_configured, gmail_for, revoke_grant
from .outlook import Reconnect
from .billing import payments
from .config import Settings
from .identity import identity
from .models import Workspace, WorkspacePreferences
from .pilot_models import Account, Audit, CalendarProposal, Job, Login, Source, now

router = APIRouter(prefix="/api/workspace")


class Preferences(BaseModel):
    tone: Literal["professional", "friendly", "concise"]
    signature: str = Field(max_length=500)
    excluded_senders: list[EmailStr] = Field(max_length=50)
    daily_limit: int = Field(ge=1, le=50)
    start_hour: int = Field(ge=0, le=23)
    end_hour: int = Field(ge=1, le=24)

    @model_validator(mode="after")
    def check_hours(self):
        if self.start_hour >= self.end_hour:
            raise ValueError("Choose a daytime window in UTC.")
        return self


class ApprovedText(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    recipient: EmailStr
    text: str = Field(min_length=1, max_length=6000)


class Confirmation(BaseModel):
    confirmation: Literal["DELETE"]


def preferences(db, owner):
    return db.scalar(select(WorkspacePreferences).where(WorkspacePreferences.workspace_id == owner.workspace_id))


@router.get("")
def dashboard(owner: Account = Depends(account), cfg: Settings = Depends(settings), db: Session = Depends(database)):
    pref = preferences(db, owner)
    jobs = db.scalars(select(Job).where(Job.workspace_id == owner.workspace_id)
                      .order_by(Job.received.desc()).limit(60))
    docs = db.scalars(select(Source).where(Source.workspace_id == owner.workspace_id).order_by(Source.title))
    events = db.scalars(select(Audit).where(Audit.workspace_id == owner.workspace_id).order_by(Audit.at.desc()).limit(15))
    return {"provider": owner.provider, "gmail_configured": gmail_configured(cfg),
            "calendar_available": cfg.calendar_enabled and gmail_configured(cfg),
            "calendar_connected": bool(owner.calendar_token_cache), "email": db.get(Workspace, owner.workspace_id).owner_email, "mailbox": owner.mailbox_email,
            "connected": bool(owner.token_cache), "active": owner.active, "error": owner.error,
            "trial_until": owner.trial_until, "paid_until": owner.paid_until, "entitled": entitled(owner),
            "billing_configured": bool(cfg.stripe_price and cfg.stripe_key and cfg.stripe_webhook),
            "billing_customer": bool(owner.stripe_customer),
            "preferences": {"tone": pref.reply_tone, "signature": pref.signature,
                            "daily_limit": owner.daily_limit, "start_hour": owner.start_hour,
                            "end_hour": owner.end_hour, "excluded_senders": owner.exclusions.splitlines()},
            "jobs": [{"id": j.id, "subject": unseal(cfg, j.title) if j.title else "Incoming email",
                      "state": j.state, "reason": j.reason, "received": j.received, "sources": j.source_ids.splitlines()}
                     for j in jobs],
            "sources": [{"id": d.id, "title": d.title, "recipient": d.recipient} for d in docs],
            "audit": [{"action": e.kind, "at": e.at} for e in events]}


@router.put("/preferences")
def save(data: Preferences, owner: Account = Depends(account), db: Session = Depends(database)):
    pref = preferences(db, owner)
    pref.reply_tone, pref.signature = data.tone, data.signature.strip()
    owner.daily_limit = data.daily_limit
    owner.start_hour, owner.end_hour = data.start_hour, data.end_hour
    owner.exclusions = "\n".join(sorted({str(e).lower() for e in data.excluded_senders}))
    audit(db, owner, "Updated drafting preferences")
    db.commit()
    return {"saved": True}


@router.post("/sources", status_code=201)
def approve(data: ApprovedText, owner: Account = Depends(account), db: Session = Depends(database), cfg: Settings = Depends(settings)):
    if db.scalar(select(func.count()).select_from(Source).where(Source.workspace_id == owner.workspace_id)) >= 30:
        raise HTTPException(409, "Remove a source before adding another.")
    db.add(Source(workspace_id=owner.workspace_id, title=data.title.strip(), recipient=str(data.recipient).lower(),
                  content=seal(cfg, data.text.strip())))
    audit(db, owner, "Approved a recipient-specific source")
    db.commit()
    return {"saved": True}


@router.delete("/sources/{source_id}")
def revoke(source_id: UUID, owner: Account = Depends(account), db: Session = Depends(database)):
    result = db.execute(delete(Source).where(Source.workspace_id == owner.workspace_id, Source.id == source_id))
    if not result.rowcount:
        raise HTTPException(404, "Source not found.")
    audit(db, owner, "Revoked source")
    db.commit()
    return {"removed": True}


@router.post("/activate")
def activate(owner: Account = Depends(account), cfg: Settings = Depends(settings), db: Session = Depends(database)):
    if not owner.token_cache or not cfg.model or not entitled(owner):
        raise HTTPException(409, "Activation requires a connected mailbox, configured model and current plan.")
    if not owner.active:
        if owner.provider == "gmail":
            try:
                owner.since = now()
                owner.gmail_history_id = gmail_for(owner, cfg).get("/profile", {"fields": "historyId"})["historyId"]
            except Reconnect:
                raise HTTPException(409, "Reconnect Gmail before activating drafts.") from None
        else:
            owner.cursor = owner.since = now() + 1
        owner.window_end, owner.next_page = 0, ""
        owner.active, owner.error = True, ""
        audit(db, owner, "Authorized automatic unsent drafts for new arrivals")
        db.commit()
    return {"active": True}


def stop(owner, db):
    owner.active = False
    owner.error = ""
    queued = db.scalars(select(Job).where(Job.workspace_id == owner.workspace_id, Job.state == "queued"))
    for job in queued:
        job.state, job.reason = "skipped", "Monitoring stopped."


@router.post("/pause")
def pause(owner: Account = Depends(account), db: Session = Depends(database)):
    stop(owner, db)
    audit(db, owner, "Paused automatic drafting")
    db.commit()
    return {"active": False}


@router.post("/disconnect")
def disconnect(owner: Account = Depends(account), db: Session = Depends(database), cfg: Settings = Depends(settings)):
    revoked = revoke_grant(owner, cfg)
    stop(owner, db)
    owner.token_cache, owner.error = "", ""
    owner.calendar_token_cache = ""
    for session in db.scalars(select(Login).where(Login.workspace_id == owner.workspace_id)):
        session.flow = ""
    audit(db, owner, "Disconnected mailbox and removed saved authorization")
    db.commit()
    return {"connected": False, "grant_revoked": revoked}


@router.post("/jobs/{job_id}/review")
def mark_reviewed(job_id: UUID, owner: Account = Depends(account), db: Session = Depends(database)):
    job = db.scalar(select(Job).where(Job.workspace_id == owner.workspace_id, Job.id == job_id))
    if job is None:
        raise HTTPException(404, "Activity item not found.")
    if job.state not in {"uncertain", "held"}:
        raise HTTPException(409, "This item does not need review.")
    audit(db, owner, "Owner checked a " + job.state + " item in Outlook")
    job.state, job.reason = "reviewed", "Checked in the mailbox by the workspace owner."
    db.commit()
    return {"reviewed": True}


@router.delete("")
def remove_workspace(data: Confirmation, owner: Account = Depends(account), db: Session = Depends(database), cfg: Settings = Depends(settings)):
    if owner.stripe_customer:
        api = payments(cfg)
        checkouts = api.checkout.sessions.list({"customer": owner.stripe_customer, "status": "open"})
        for checkout in checkouts.auto_paging_iter():
            api.checkout.sessions.expire(checkout.id)
        subs = api.subscriptions.list({"customer": owner.stripe_customer, "status": "all"})
        if any(sub.status not in {"canceled", "incomplete_expired"} for sub in subs.auto_paging_iter()):
            raise HTTPException(409, "End your subscription in the billing portal before deleting the workspace.")
    revoke_grant(owner, cfg)
    svc = identity(cfg)
    try:
        svc.admin_delete_user(UserPoolId=cfg.cognito_pool, Username=owner.username)
    except svc.exceptions.UserNotFoundException:
        pass
    for table in (Job, Audit, Source, Login, CalendarProposal):
        db.execute(delete(table).where(table.workspace_id == owner.workspace_id))
    workspace = db.get(Workspace, owner.workspace_id)
    db.delete(owner)
    db.flush()
    db.delete(workspace)
    db.commit()
    return {"deleted": True}
