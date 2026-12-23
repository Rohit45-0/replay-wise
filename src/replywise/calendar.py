"""Optional Google Calendar access with human-approved, single-attempt event writes."""
import base64
import hashlib
import json
import re
import secrets
from datetime import UTC, datetime, time, timedelta
from urllib.parse import urlencode
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .access import account, audit, database, login, seal, settings, unseal
from .config import Settings
from .gmail_auth import configured, token_cache, token_request
from .pilot_models import Account, CalendarProposal, Job, Login, now

router = APIRouter()
SCOPES = {"openid", "email", "https://www.googleapis.com/auth/calendar.freebusy",
          "https://www.googleapis.com/auth/calendar.events.owned"}
BASE = "https://www.googleapis.com/calendar/v3"
MEETING = re.compile(r"\b(meet|meeting|call|chat|catch up|schedule|availability)\b", re.I)
SPECIFIC_TIME = re.compile(
    r"\b(today|tomorrow|this week|next month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
    r"|\b\d{1,2}\s*(?:am|pm)\b|\b\d{1,2}[/-]\d{1,2}\b", re.I)


def callback_url(cfg):
    return cfg.public_url.rstrip("/") + "/auth/calendar/callback"


def access_token(owner: Account, cfg: Settings):
    if not cfg.calendar_enabled:
        raise HTTPException(503, "Google Calendar setup is pending.")
    if not owner.calendar_token_cache:
        raise HTTPException(409, "Connect Google Calendar first.")
    cached = json.loads(unseal(cfg, owner.calendar_token_cache))
    if cached["expires"] > now() + 90:
        return cached["access"]
    response = token_request(cfg, grant_type="refresh_token", refresh_token=cached["refresh"])
    if response.status_code == 400 and response.json().get("error") == "invalid_grant":
        raise HTTPException(409, "Reconnect Google Calendar.")
    response.raise_for_status()
    tokens = response.json()
    owner.calendar_token_cache = token_cache(cfg, tokens, tokens.get("refresh_token") or cached["refresh"])
    return tokens["access_token"]


def calendar_request(owner, cfg, method, path, **kwargs):
    try:
        response = httpx.request(method, BASE + path, headers={"Authorization": "Bearer " + access_token(owner, cfg)},
                                 timeout=12, **kwargs)
        if response.status_code in {401, 403}:
            raise HTTPException(409, "Reconnect Calendar or check its permissions.")
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Google Calendar is temporarily unavailable.") from exc


class CalendarConnect(BaseModel):
    timezone: str = Field(default="UTC", min_length=3, max_length=80)


@router.post("/api/calendar/connect")
def connect(data: CalendarConnect, session: Login = Depends(login), owner: Account = Depends(account),
            db: Session = Depends(database), cfg: Settings = Depends(settings)):
    if not configured(cfg) or not cfg.calendar_enabled:
        raise HTTPException(503, "Google Calendar setup is pending.")
    if owner.provider != "gmail" or not owner.token_cache:
        raise HTTPException(409, "Connect Gmail before Google Calendar.")
    try:
        ZoneInfo(data.timezone)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(422, "Choose a valid time zone.") from exc
    owner.calendar_timezone = data.timezone
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    session.flow = seal(cfg, json.dumps({"provider": "calendar", "state": state, "verifier": verifier}))
    session.flow_until = now() + 600
    db.commit()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({"client_id": cfg.google_client_id, "redirect_uri": callback_url(cfg),
                       "response_type": "code", "scope": " ".join(sorted(SCOPES)), "state": state,
                       "code_challenge_method": "S256", "code_challenge": challenge,
                       "access_type": "offline", "prompt": "consent select_account"})
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + query}


@router.get("/auth/calendar/callback")
def callback(state: str = "", code: str = "", error: str = "", session: Login = Depends(login),
             owner: Account = Depends(account), db: Session = Depends(database), cfg: Settings = Depends(settings)):
    db.refresh(session)
    flow = json.loads(unseal(cfg, session.flow)) if session.flow and session.flow_until > now() else {}
    if flow.get("provider") != "calendar" or not state.isascii() or not secrets.compare_digest(state, flow["state"]):
        raise HTTPException(400, "Calendar connection expired. Start again in your workspace.")
    session.flow, session.flow_until = "", 0
    target = "/app?calendar="
    if error or not code:
        db.commit()
        return RedirectResponse(target + "denied", 303)
    try:
        response = token_request(cfg, code=code, grant_type="authorization_code",
                                 redirect_uri=callback_url(cfg), code_verifier=flow["verifier"])
        response.raise_for_status()
        tokens = response.json()
        if not SCOPES.issubset(tokens.get("scope", "").split()) or not tokens.get("refresh_token"):
            db.commit()
            return RedirectResponse(target + "permissions", 303)
        user = httpx.get("https://openidconnect.googleapis.com/v1/userinfo",
                         headers={"Authorization": "Bearer " + tokens["access_token"]}, timeout=10)
        user.raise_for_status()
        if owner.mailbox_key != "gmail:" + user.json()["sub"]:
            db.commit()
            return RedirectResponse(target + "account", 303)
        owner.calendar_token_cache = token_cache(cfg, tokens, tokens["refresh_token"])
        audit(db, owner, "Connected Google Calendar for availability and approved events")
        db.commit()
    except (httpx.HTTPError, KeyError, ValueError):
        db.commit()
        return RedirectResponse(target + "failed", 303)
    return RedirectResponse(target + "ready", 303)


@router.post("/api/calendar/disconnect")
def disconnect(owner: Account = Depends(account), db: Session = Depends(database)):
    owner.calendar_token_cache = ""
    audit(db, owner, "Removed saved Google Calendar access")
    db.commit()
    return {"connected": False}


class Availability(BaseModel):
    start: datetime
    end: datetime
    duration_minutes: int = Field(default=30, ge=15, le=120)

    @model_validator(mode="after")
    def bounded(self):
        if (self.start.tzinfo is None or self.end.tzinfo is None or self.end <= self.start
                or self.end - self.start > timedelta(hours=12) or self.end.timestamp() <= now()
                or self.end.timestamp() > now() + 30 * 86400):
            raise ValueError("Choose a future window of at most 12 hours within the next 30 days.")
        return self


def busy_intervals(owner, cfg, start, end):
    result = calendar_request(owner, cfg, "POST", "/freeBusy", json={
        "timeMin": start.astimezone(UTC).isoformat(), "timeMax": end.astimezone(UTC).isoformat(),
        "items": [{"id": owner.mailbox_email}]})
    calendar = result.get("calendars", {}).get(owner.mailbox_email, {})
    if calendar.get("errors") or "busy" not in calendar:
        raise HTTPException(502, "Calendar availability could not be checked.")
    return [(datetime.fromisoformat(row["start"].replace("Z", "+00:00")),
             datetime.fromisoformat(row["end"].replace("Z", "+00:00"))) for row in calendar["busy"]]


def draft_suggestions(owner, cfg, subject, body):
    """Offer a few unbooked weekday slots for an explicit meeting request."""
    request = subject + " " + body
    if not owner.calendar_token_cache or not MEETING.search(request) or SPECIFIC_TIME.search(request):
        return []
    zone = ZoneInfo(owner.calendar_timezone)
    local_now = datetime.now(zone)
    if re.search(r"\bnext week\b", request, re.I):
        first = local_now.date() + timedelta(days=7 - local_now.weekday())
    else:
        first = local_now.date() + timedelta(days=1)
    until = first + timedelta(days=7)
    busy = busy_intervals(owner, cfg, datetime.combine(first, time(0), zone),
                          datetime.combine(until, time(0), zone))
    suggestions = []
    for offset in range(7):
        day = first + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        for hour in (10, 14, 16):
            start = datetime.combine(day, time(hour), zone)
            end = start + timedelta(minutes=30)
            if start.timestamp() <= now() + 3600:
                continue
            if any(start < right and end > left for left, right in busy):
                continue
            suggestions.append(start.strftime("%A %Y-%m-%d %H:%M") + "–" +
                               end.strftime("%H:%M") + " " + owner.calendar_timezone)
            break
        if len(suggestions) == 3:
            break
    return suggestions


@router.post("/api/calendar/availability")
def availability(data: Availability, owner: Account = Depends(account), cfg: Settings = Depends(settings),
                 db: Session = Depends(database)):
    busy = busy_intervals(owner, cfg, data.start, data.end)
    db.commit()  # Save a refreshed token, if any.
    cursor, duration, slots = data.start.astimezone(UTC), timedelta(minutes=data.duration_minutes), []
    end = data.end.astimezone(UTC)
    while cursor + duration <= end and len(slots) < 6:
        if cursor.timestamp() > now() + 900 and all(cursor + duration <= left or cursor >= right for left, right in busy):
            slots.append({"start": cursor.isoformat(), "end": (cursor + duration).isoformat()})
        cursor += timedelta(minutes=30)
    return {"slots": slots}


class EventDetails(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    attendee: EmailStr
    start: datetime
    end: datetime
    source_job_id: UUID | None = None

    @model_validator(mode="after")
    def bounded(self):
        if (self.start.tzinfo is None or self.end.tzinfo is None or self.start.timestamp() <= now() + 900
                or self.start.timestamp() > now() + 90 * 86400
                or not timedelta(minutes=15) <= self.end - self.start <= timedelta(hours=3)):
            raise ValueError("Choose a future meeting of 15 minutes to 3 hours within 90 days.")
        return self


def details(cfg, proposal):
    return json.loads(unseal(cfg, proposal.details))


def view(cfg, proposal):
    return {"id": str(proposal.id), "state": proposal.state, **details(cfg, proposal)}


@router.get("/api/calendar/proposals")
def proposals(owner: Account = Depends(account), db: Session = Depends(database), cfg: Settings = Depends(settings)):
    rows = db.scalars(select(CalendarProposal).where(CalendarProposal.workspace_id == owner.workspace_id)
                      .order_by(CalendarProposal.created_at.desc()).limit(10))
    return {"proposals": [view(cfg, row) for row in rows]}


@router.post("/api/calendar/proposals", status_code=201)
def propose(data: EventDetails, owner: Account = Depends(account), db: Session = Depends(database),
            cfg: Settings = Depends(settings)):
    if data.source_job_id and not db.scalar(select(Job.id).where(Job.id == data.source_job_id,
                                                           Job.workspace_id == owner.workspace_id)):
        raise HTTPException(404, "Email activity item not found.")
    if str(data.attendee).lower() == owner.mailbox_email:
        raise HTTPException(422, "Choose the other attendee's email address.")
    if any(data.start < right and data.end > left for left, right in busy_intervals(owner, cfg, data.start, data.end)):
        raise HTTPException(409, "Your calendar is busy at that time.")
    payload = {"title": data.title.strip(), "attendee": str(data.attendee).lower(),
               "start": data.start.astimezone(UTC).isoformat(), "end": data.end.astimezone(UTC).isoformat(),
               "source_job_id": str(data.source_job_id) if data.source_job_id else None}
    row = CalendarProposal(workspace_id=owner.workspace_id, details=seal(cfg, json.dumps(payload)), state="pending")
    db.add(row)
    audit(db, owner, "Prepared calendar event for owner approval")
    db.commit()
    return view(cfg, row)


def event_key(proposal):
    return base64.b32hexencode(proposal.id.bytes).decode().lower().rstrip("=")


@router.post("/api/calendar/proposals/{proposal_id}/confirm")
def confirm(proposal_id: UUID, owner: Account = Depends(account), db: Session = Depends(database),
            cfg: Settings = Depends(settings)):
    row = db.scalar(select(CalendarProposal).where(CalendarProposal.id == proposal_id,
                                                   CalendarProposal.workspace_id == owner.workspace_id).with_for_update())
    if not row:
        raise HTTPException(404, "Calendar proposal not found.")
    if row.state != "pending":
        raise HTTPException(409, "Event creation was already attempted. Check Calendar before trying again.")
    payload = details(cfg, row)
    start = datetime.fromisoformat(payload["start"])
    end = datetime.fromisoformat(payload["end"])
    if start.timestamp() <= now() + 900 or any(start < right and end > left for left, right in busy_intervals(owner, cfg, start, end)):
        raise HTTPException(409, "That time is no longer available.")
    token = access_token(owner, cfg)
    row.state = "uncertain"
    audit(db, owner, "Owner approved one Calendar event and guest invitation")
    db.commit()  # Durable attempt before Google's write; never retry an uncertain insert.
    try:
        response = httpx.post(BASE + "/calendars/primary/events", params={"sendUpdates": "all"},
                              headers={"Authorization": "Bearer " + token}, timeout=12,
                              json={"id": event_key(row), "summary": payload["title"],
                                    "start": {"dateTime": payload["start"]},
                                    "end": {"dateTime": payload["end"]},
                                    "attendees": [{"email": payload["attendee"]}]})
        response.raise_for_status()
        if response.json().get("id") != event_key(row):
            raise ValueError("Google returned a different event ID")
    except (httpx.HTTPError, ValueError, KeyError):
        return {"state": "uncertain", "message": "Check Google Calendar before doing anything else."}
    row.state = "created"
    audit(db, owner, "Confirmed Google Calendar event creation")
    db.commit()
    return {"state": "created"}


@router.post("/api/calendar/proposals/{proposal_id}/reconcile")
def reconcile(proposal_id: UUID, owner: Account = Depends(account), db: Session = Depends(database),
              cfg: Settings = Depends(settings)):
    row = db.scalar(select(CalendarProposal).where(CalendarProposal.id == proposal_id,
                                                   CalendarProposal.workspace_id == owner.workspace_id).with_for_update())
    if not row or row.state != "uncertain":
        raise HTTPException(409, "No uncertain event to check.")
    try:
        result = calendar_request(owner, cfg, "GET", "/calendars/primary/events/" + event_key(row))
    except HTTPException as exc:
        if exc.status_code == 502:
            return {"state": "uncertain"}
        raise
    payload = details(cfg, row)
    try:
        same_times = (datetime.fromisoformat(result["start"]["dateTime"].replace("Z", "+00:00")) ==
                      datetime.fromisoformat(payload["start"]) and
                      datetime.fromisoformat(result["end"]["dateTime"].replace("Z", "+00:00")) ==
                      datetime.fromisoformat(payload["end"]))
    except (KeyError, ValueError, TypeError):
        same_times = False
    attendees = {guest.get("email", "").lower() for guest in result.get("attendees", [])}
    if (result.get("id") == event_key(row) and result.get("summary") == payload["title"]
            and result.get("status") != "cancelled" and same_times and payload["attendee"] in attendees):
        row.state = "created"
        audit(db, owner, "Reconciled uncertain Google Calendar event")
    db.commit()
    return {"state": row.state}
