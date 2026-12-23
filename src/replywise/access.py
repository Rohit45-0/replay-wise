import hashlib
import secrets

from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .pilot_models import Account, Audit, Login, now


def settings(request: Request):
    return request.app.state.settings


def database(request: Request):
    yield from request.app.state.database.session()


def secret_box(config):
    if not config.vault_key:
        raise HTTPException(503, "Private storage is awaiting configuration.")
    return Fernet(config.vault_key.encode())


def seal(config, value):
    return secret_box(config).encrypt(value.encode()).decode()


def unseal(config, value):
    return secret_box(config).decrypt(value.encode()).decode()


def cookie_name(config):
    return "__Host-replywise" if config.secure_cookies else "replywise_local"


def issue_login(response, account, db, cfg):
    token = secrets.token_urlsafe(40)
    db.add(Login(digest=hashlib.sha256(token.encode()).hexdigest(),
                 workspace_id=account.workspace_id, expires=now() + 28800))
    response.set_cookie(cookie_name(cfg), token, httponly=True, secure=cfg.secure_cookies,
                        samesite="lax", path="/", max_age=28800)


def login(request: Request, db: Session = Depends(database)):
    token = request.cookies.get(cookie_name(settings(request)), "")
    row = db.get(Login, hashlib.sha256(token.encode()).hexdigest())
    if row is None or row.expires <= now():
        raise HTTPException(401, "Sign in to continue.")
    return row


def account(session: Login = Depends(login), db: Session = Depends(database)):
    return db.execute(select(Account).where(Account.workspace_id == session.workspace_id)
                      .with_for_update()).scalar_one()


def audit(db, owner, action):
    db.add(Audit(workspace_id=owner.workspace_id, kind=action))


def entitled(owner):
    return max(owner.trial_until, owner.paid_until) > now()
