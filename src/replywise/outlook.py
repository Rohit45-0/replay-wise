import json
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

import httpx
import msal
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .access import account, audit, database, login, seal, settings, unseal
from .config import Settings
from .pilot_models import Account, Login, now

router = APIRouter()
GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = ["User.Read", "Mail.ReadWrite"]


class Reconnect(Exception):
    pass


def ms_client(cfg, cache):
    if not cfg.microsoft_id or not cfg.microsoft_secret or not cfg.vault_key:
        raise HTTPException(503, "Outlook connection is awaiting configuration.")
    return msal.ConfidentialClientApplication(cfg.microsoft_id, authority="https://login.microsoftonline.com/organizations",
                                              client_credential=cfg.microsoft_secret, token_cache=cache, timeout=10)


@router.post("/api/outlook/connect")
def connect(session: Login = Depends(login), owner: Account = Depends(account),
            db: Session = Depends(database), cfg: Settings = Depends(settings)):
    if owner.provider == "gmail":
        raise HTTPException(409, "This workspace already belongs to a Gmail mailbox.")
    flow = ms_client(cfg, msal.SerializableTokenCache()).initiate_auth_code_flow(
        SCOPES, redirect_uri=cfg.public_url.rstrip("/") + "/auth/outlook/callback", prompt="select_account")
    session.flow = seal(cfg, json.dumps(flow))
    session.flow_until = now() + 600
    db.commit()
    return {"url": flow["auth_uri"]}


@router.get("/auth/outlook/callback")
def callback(request: Request, session: Login = Depends(login), owner: Account = Depends(account),
             db: Session = Depends(database), cfg: Settings = Depends(settings)):
    params = dict(request.query_params)
    db.refresh(session)
    if not session.flow or session.flow_until <= now():
        raise HTTPException(400, "Connection request expired. Start again in your workspace.")
    flow = json.loads(unseal(cfg, session.flow))
    if flow.get("provider") == "gmail" or not params.get("state") or params["state"] != flow.get("state"):
        raise HTTPException(400, "Invalid connection request.")
    session.flow = ""
    session.flow_until = 0
    # The account lock serializes callbacks. Consume the matching flow even on denial.
    if "error" in params:
        db.commit()
        return RedirectResponse("/app?connection=denied", 303)
    cache = msal.SerializableTokenCache()
    result = ms_client(cfg, cache).acquire_token_by_auth_code_flow(flow, params)
    if "access_token" not in result:
        db.commit()
        return RedirectResponse("/app?connection=failed", 303)
    profile = Graph(result["access_token"]).get("/me", {"$select": "id,mail,userPrincipalName"})
    claims = result.get("id_token_claims", {})
    if not claims.get("tid") or claims.get("oid") != profile.get("id"):
        raise HTTPException(403, "Microsoft mailbox identity could not be verified.")
    key = claims["tid"] + ":" + profile["id"]
    if owner.mailbox_key and owner.mailbox_key != key:
        raise HTTPException(409, "Reconnect the same mailbox for this workspace.")
    if db.scalar(select(Account.workspace_id).where(Account.mailbox_key == key, Account.workspace_id != owner.workspace_id)):
        raise HTTPException(409, "This mailbox is already connected.")
    owner.mailbox_key = key
    owner.mailbox_email = (profile.get("mail") or profile["userPrincipalName"]).lower()
    owner.token_cache = seal(cfg, cache.serialize())
    owner.error = ""
    owner.active = False
    audit(db, owner, "Outlook connected")
    db.commit()
    return RedirectResponse("/app?connection=ready", 303)


def graph_for(owner, cfg):
    cache = msal.SerializableTokenCache()
    cache.deserialize(unseal(cfg, owner.token_cache))
    client = ms_client(cfg, cache)
    accounts = client.get_accounts()
    if len(accounts) != 1:
        raise Reconnect()
    result = client.acquire_token_silent_with_error(SCOPES, account=accounts[0])
    if not result or "access_token" not in result:
        if result and result.get("error") in {"temporarily_unavailable", "server_error"}:
            raise RuntimeError("Temporary Microsoft service failure.")
        raise Reconnect()
    if cache.has_state_changed:
        owner.token_cache = seal(cfg, cache.serialize())
    return Graph(result["access_token"])


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(value):
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


class Graph:
    def __init__(self, token):
        self.headers = {"Authorization": "Bearer " + token, "Prefer": 'IdType="ImmutableId", outlook.body-content-type="text"'}

    def get(self, path, params=None):
        response = httpx.get(GRAPH + path, headers=self.headers, params=params, timeout=12)
        response.raise_for_status()
        return response.json()

    def arrivals(self, start, end, next_url):
        path = "/me/mailFolders/inbox/messages"
        if next_url:
            parsed = urlsplit(next_url)
            if parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com" or parsed.path.lower() != ("/v1.0" + path).lower():
                raise ValueError("Unexpected pagination URL.")
            return self.get(path + "?" + parsed.query)
        return self.get(path, {"$filter": f"receivedDateTime ge {iso(start)} and receivedDateTime lt {iso(end)}",
                               "$select": "id,receivedDateTime", "$top": 40, "$orderby": "receivedDateTime asc"})

    def message(self, message_id):
        fields = "id,receivedDateTime,conversationId,subject,body,from,sender,toRecipients,ccRecipients,bccRecipients,replyTo,hasAttachments,internetMessageHeaders,isDraft"
        return self.get("/me/mailFolders/inbox/messages/" + quote(message_id, safe=""), {"$select": fields})

    def history(self, message, mailbox, sender):
        conversation = message["conversationId"].replace("'", "''")
        history = []
        for folder, date_field in [("inbox", "receivedDateTime"), ("sentitems", "sentDateTime")]:
            rows = self.get(f"/me/mailFolders/{folder}/messages", {
                "$filter": f"conversationId eq '{conversation}' and {date_field} ge {iso(now()-30*86400)}",
                "$select": f"id,conversationId,from,toRecipients,ccRecipients,bccRecipients,bodyPreview,{date_field}", "$top": 10})
            if rows.get("@odata.nextLink"):
                raise ValueError("Conversation exceeds review limit.")
            for row in rows["value"]:
                if row["id"] == message["id"]:
                    continue
                origin = address(row.get("from"))
                targets = [address(item) for item in row.get("toRecipients", [])]
                if (row.get("conversationId") != message["conversationId"] or row.get("ccRecipients") or row.get("bccRecipients")
                    or (origin, targets) not in [(sender, [mailbox]), (mailbox, [sender])]):
                    raise ValueError("Conversation includes additional participants.")
                if folder == "sentitems" and epoch(row[date_field]) >= epoch(message["receivedDateTime"]):
                    raise ValueError("A reply may already have been sent.")
                history.append({"date": row[date_field], "text": row.get("bodyPreview", "")[:500]})
        return sorted(history, key=lambda item: item["date"])

    def draft(self, message, text):
        path = "/me/mailFolders/inbox/messages/" + quote(message["id"], safe="") + "/createReply"
        response = httpx.post(GRAPH + path, headers=self.headers, timeout=15,
                              json={"message": {"body": {"contentType": "Text", "content": text}}})
        response.raise_for_status()
        result = response.json()
        if response.status_code != 201 or not result.get("id") or result.get("isDraft") is not True:
            raise ValueError("Unconfirmed Outlook write.")
        return result["id"]


def address(item):
    return ((item or {}).get("emailAddress", {}).get("address") or "").strip().lower()
