import boto3
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, EmailStr, Field, SecretStr
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .access import audit, database, issue_login, login, settings, cookie_name
from .config import Settings
from .models import Workspace, WorkspacePreferences
from .pilot_models import Account, Login, now

router = APIRouter(prefix="/api/auth")


class Address(BaseModel):
    email: EmailStr


class Password(Address):
    password: SecretStr = Field(min_length=1, max_length=256)


class Code(Address):
    code: str = Field(pattern=r"^[0-9]{6,8}$")


class Reset(Code, Password):
    pass


def identity(cfg):
    if not cfg.cognito_client:
        raise HTTPException(503, "Account sign-in is awaiting pilot setup. You can try the sample inbox.")
    return boto3.client("cognito-idp", region_name=cfg.region)


def call(method, **params):
    try:
        return method(**params)
    except ClientError as exc:
        kind = exc.response["Error"]["Code"]
        if kind in {"LimitExceededException", "TooManyRequestsException"}:
            raise HTTPException(429, "Please try again later.") from None
        if kind == "UserNotConfirmedException":
            raise HTTPException(403, "Verify your email first.") from None
        if kind == "InvalidPasswordException":
            raise HTTPException(422, "Use at least 12 characters with uppercase, lowercase, a number and a symbol.") from None
        raise HTTPException(400, "Check your details or request a new verification code.") from None


@router.post("/signup")
def signup(data: Password, cfg: Settings = Depends(settings)):
    email = str(data.email).lower()
    call(identity(cfg).sign_up, ClientId=cfg.cognito_client, Username=email,
         Password=data.password.get_secret_value(), UserAttributes=[{"Name": "email", "Value": email}])
    return {"step": "verify"}


@router.post("/verify")
def verify(data: Code, cfg: Settings = Depends(settings)):
    call(identity(cfg).confirm_sign_up, ClientId=cfg.cognito_client,
         Username=str(data.email).lower(), ConfirmationCode=data.code)
    return {"step": "signin"}


@router.post("/resend")
def resend(data: Address, cfg: Settings = Depends(settings)):
    call(identity(cfg).resend_confirmation_code, ClientId=cfg.cognito_client, Username=str(data.email).lower())
    return {"step": "verify"}


@router.post("/forgot")
def forgot(data: Address, cfg: Settings = Depends(settings)):
    call(identity(cfg).forgot_password, ClientId=cfg.cognito_client, Username=str(data.email).lower())
    return {"step": "reset"}


@router.post("/reset")
def reset(data: Reset, cfg: Settings = Depends(settings), db: Session = Depends(database)):
    call(identity(cfg).confirm_forgot_password, ClientId=cfg.cognito_client, Username=str(data.email).lower(),
         ConfirmationCode=data.code, Password=data.password.get_secret_value())
    wid = db.scalar(select(Workspace.id).where(Workspace.owner_email == str(data.email).lower()))
    if wid:
        db.execute(delete(Login).where(Login.workspace_id == wid))
        db.commit()
    return {"step": "signin"}


@router.post("/signin")
def signin(data: Password, response: Response, db: Session = Depends(database), cfg: Settings = Depends(settings)):
    api = identity(cfg)
    result = call(api.initiate_auth, ClientId=cfg.cognito_client, AuthFlow="USER_PASSWORD_AUTH",
                  AuthParameters={"USERNAME": str(data.email).lower(), "PASSWORD": data.password.get_secret_value()})
    token = result.get("AuthenticationResult", {}).get("AccessToken")
    if not token:
        raise HTTPException(403, "This account requires an additional identity challenge.")
    user = call(api.get_user, AccessToken=token)
    attrs = {a["Name"]: a["Value"] for a in user["UserAttributes"]}
    if attrs.get("email_verified") != "true":
        raise HTTPException(403, "Verify your email first.")
    owner = db.scalar(select(Account).where(Account.subject == attrs["sub"]))
    if owner is None:
        workspace = Workspace(name="My workspace", owner_email=attrs["email"].lower())
        db.add(workspace)
        try:
            db.flush()
            owner = Account(workspace_id=workspace.id, subject=attrs["sub"], username=user["Username"],
                            trial_until=now() + cfg.trial_days * 86400)
            db.add(owner)
            db.add(WorkspacePreferences(workspace_id=workspace.id))
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Sign in again or contact support to resolve your workspace.") from None
    db.execute(delete(Login).where(Login.expires <= now()))
    issue_login(response, owner, db, cfg)
    audit(db, owner, "Signed in")
    db.commit()
    return {"step": "workspace"}


@router.post("/logout")
def logout(response: Response, session: Login = Depends(login), cfg: Settings = Depends(settings), db: Session = Depends(database)):
    db.delete(session)
    db.commit()
    response.delete_cookie(cookie_name(cfg), path="/", secure=cfg.secure_cookies, httponly=True, samesite="lax")
    return {"step": "signin"}
