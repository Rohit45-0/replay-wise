"""Session-bound Gmail authorization and background access."""
import base64
import hashlib
import json
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .access import account, audit, database, login, seal, settings, unseal
from .config import Settings
from .gmail import Gmail
from .outlook import Reconnect
from .pilot_models import Account, Login, now

router = APIRouter()
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = {"openid", "https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose"}


def callback_url(cfg):
    return cfg.public_url.rstrip("/") + "/auth/gmail/callback"


def configured(cfg):
    return bool(cfg.google_client_id and cfg.google_client_secret and cfg.vault_key)


@router.post("/api/gmail/connect")
def connect(session: Login = Depends(login), owner: Account = Depends(account),
            db: Session = Depends(database), cfg: Settings = Depends(settings)):
    if not configured(cfg):
        raise HTTPException(503, "Gmail setup is pending for this pilot.")
    if owner.mailbox_key and owner.provider != "gmail":
        raise HTTPException(409, "This workspace already belongs to an Outlook mailbox.")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    session.flow = seal(cfg, json.dumps({"provider": "gmail", "state": state, "verifier": verifier}))
    session.flow_until = now() + 600
    db.commit()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({"client_id": cfg.google_client_id, "redirect_uri": callback_url(cfg),
                       "response_type": "code", "scope": " ".join(sorted(SCOPES)), "state": state,
                       "code_challenge_method": "S256", "code_challenge": challenge,
                       "access_type": "offline", "prompt": "consent select_account"})
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + query}


def token_request(cfg, **fields):
    return httpx.post(TOKEN_URL, data={"client_id": cfg.google_client_id,
                      "client_secret": cfg.google_client_secret, **fields}, timeout=10)


def token_cache(cfg, tokens, refresh):
    return seal(cfg, json.dumps({"access": tokens["access_token"], "refresh": refresh,
                                 "expires": now() + int(tokens["expires_in"])}))


@router.get("/auth/gmail/callback")
def callback(state: str = "", code: str = "", error: str = "", session: Login = Depends(login),
             owner: Account = Depends(account), db: Session = Depends(database), cfg: Settings = Depends(settings)):
    db.refresh(session)
    flow = json.loads(unseal(cfg, session.flow)) if session.flow and session.flow_until > now() else {}
    if (flow.get("provider") != "gmail" or not state.isascii()
            or not secrets.compare_digest(state, flow["state"])):
        raise HTTPException(400, "Connection request expired. Start again in your workspace.")
    session.flow, session.flow_until = "", 0
    target = "/app?connection="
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
        gmail = Gmail(tokens["access_token"])
        user = httpx.get("https://openidconnect.googleapis.com/v1/userinfo", headers=gmail.headers, timeout=10)
        user.raise_for_status()
        subject = user.json()["sub"]
        email = gmail.get("/profile", {"fields": "emailAddress"})["emailAddress"].strip().lower()
        if not subject or len(subject) > 150 or not email:
            raise ValueError("Incomplete Google identity")
        key = "gmail:" + subject
        if ((owner.mailbox_key and owner.mailbox_key != key)
            or db.scalar(select(Account.workspace_id).where(Account.mailbox_key == key,
                                                           Account.workspace_id != owner.workspace_id))):
            db.commit()
            return RedirectResponse(target + "conflict", 303)
        owner.token_cache = token_cache(cfg, tokens, tokens["refresh_token"])
    except (httpx.HTTPError, ValueError, KeyError):
        db.commit()
        return RedirectResponse(target + "failed", 303)
    owner.mailbox_key, owner.mailbox_email = key, email
    # Reauthorizing the same mailbox renews its grant without revoking the
    # owner's existing activation or discarding its Inbox checkpoint.
    owner.error = ""
    audit(db, owner, "Gmail connected")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        session.flow, session.flow_until = "", 0
        db.commit()
        return RedirectResponse(target + "conflict", 303)
    return RedirectResponse(target + "ready", 303)


def revoke_grant(owner, cfg):
    if owner.provider != "gmail" or not owner.token_cache:
        return True
    cached = json.loads(unseal(cfg, owner.token_cache))
    try:
        response = httpx.post("https://oauth2.googleapis.com/revoke",
                              data={"token": cached["refresh"]}, timeout=6)
        return response.is_success or (response.status_code == 400 and
                                       response.json().get("error") == "invalid_token")
    except (httpx.HTTPError, ValueError):
        return False


def gmail_for(owner, cfg):
    cached = json.loads(unseal(cfg, owner.token_cache))
    if cached["expires"] > now() + 90:
        return Gmail(cached["access"])
    response = token_request(cfg, grant_type="refresh_token", refresh_token=cached["refresh"])
    if response.status_code == 400 and response.json().get("error") == "invalid_grant":
        raise Reconnect()
    response.raise_for_status()
    tokens = response.json()
    owner.token_cache = token_cache(cfg, tokens, tokens.get("refresh_token") or cached["refresh"])
    return Gmail(tokens["access_token"])
