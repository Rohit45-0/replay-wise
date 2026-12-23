"""Provider boundaries are faked. Tenant, consent, ledger and policy checks run normally."""
from datetime import UTC, datetime
import hashlib
import hmac
import json
import os
from types import SimpleNamespace
import uuid
import base64
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs, urlsplit

import httpx

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from replywise import billing, drafting, gmail, gmail_auth, identity, outlook, worker
from replywise.access import seal
from replywise.config import Settings
from replywise.main import create_app
from replywise.migrate import upgrade
from replywise.pilot_models import Account, Job, now

ORIGIN = "http://testserver"
HEADERS = {"origin": ORIGIN, "x-replywise-action": "1"}


class Identity:
    def initiate_auth(self, **params):
        return {"AuthenticationResult":{"AccessToken":params["AuthParameters"]["USERNAME"]}}

    def get_user(self, AccessToken):
        return {"Username":AccessToken, "UserAttributes":[{"Name":"sub","Value":AccessToken},
                {"Name":"email","Value":AccessToken},{"Name":"email_verified","Value":"true"}]}


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    pg = os.getenv("REPLYWISE_TEST_POSTGRES")
    if pg:
        schema = "rw_test_" + uuid.uuid4().hex
        engine = create_engine(pg)
        with engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        url = make_url(pg).update_query_dict({"options": "-csearch_path=" + schema}).render_as_string(hide_password=False)
    else:
        url = f"sqlite:///{(tmp_path / 'pilot.db').as_posix()}"
    upgrade(url)
    upgrade(url)
    cfg = Settings(environment="test", public_url=ORIGIN, database_url=url, vault_key=Fernet.generate_key().decode(),
                   model="fictional", cognito_client="fake", stripe_key="fixture", stripe_price="price_pilot", stripe_webhook="whsec_fixture")
    app = create_app(cfg)
    monkeypatch.setattr(identity, "identity", lambda _: Identity())
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as client:
        yield client, app.state.database, cfg
    if pg:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


def signin(client, email="ada@example.com"):
    response = client.post("/api/auth/signin", json={"email":email,"password":"fixture"})
    assert response.status_code == 200, response.text


def test_workspace_identity_csrf_and_revocation(pilot):
    client, db, cfg = pilot
    assert client.get("/api/workspace").status_code == 401
    signin(client)
    assert client.post("/api/workspace/activate").status_code == 409
    payload = {"recipient":"jules@example.com","title":"Workshop brief","text":"Our private venue is Cedar Room."}
    assert client.post("/api/workspace/sources", json=payload, headers={"origin":"https://elsewhere.example"}).status_code == 403
    assert client.post("/api/workspace/sources", json=payload).status_code == 201
    sid = client.get("/api/workspace").json()["sources"][0]["id"]
    client.post("/api/auth/logout")
    assert client.get("/api/workspace").status_code == 401
    signin(client, "ben@example.com")
    assert client.get("/api/workspace").json()["sources"] == []
    assert client.delete("/api/workspace/sources/"+sid).status_code == 404
    signin(client)
    assert client.delete("/api/workspace/sources/"+sid).status_code == 200


def test_oauth_consent_is_session_bound_and_one_use(pilot, monkeypatch):
    client, db, cfg = pilot
    signin(client)

    class App:
        def initiate_auth_code_flow(self, scopes, **kw):
            assert "Mail.Send" not in scopes and "Mail.ReadWrite" in scopes
            return {"auth_uri":"https://login.microsoftonline.com/example","state":"fixture-state"}
        def acquire_token_by_auth_code_flow(self, flow, params):
            return {"access_token":"fixture-token","id_token_claims":{"tid":"t","oid":"owner"}}

    monkeypatch.setattr(outlook, "ms_client", lambda *args: App())
    monkeypatch.setattr(outlook.Graph, "get", lambda *args: {"id":"owner","mail":"ada@example.com"})
    assert client.post("/api/outlook/connect").status_code == 200
    assert client.get("/auth/outlook/callback?code=fake&state=wrong").status_code == 400
    path = "/auth/outlook/callback?code=fake&state=fixture-state"
    assert client.get(path,follow_redirects=False).status_code == 303
    assert client.get(path).status_code == 400
    dashboard = client.get("/api/workspace").json()
    assert dashboard["connected"] and not dashboard["active"]
    assert client.post("/api/workspace/activate").json()["active"]
    assert client.post("/api/outlook/connect").status_code == 200
    assert client.get(path, follow_redirects=False).status_code == 303
    assert client.get("/api/workspace").json()["active"]
    assert client.post("/api/workspace/disconnect").status_code == 200
    assert client.post("/api/workspace/activate").status_code == 409


def addr(value):
    return {"emailAddress":{"address":value}}


class Mail:
    def __init__(self, ts):
        self.ts = ts
        self.writes = []
        self.fail = False

    def arrivals(self, start, end, url):
        return {"value":[{"id":i,"receivedDateTime":outlook.iso(self.ts)} for i in ("routine","sensitive")]}

    def message(self, mid):
        return {"id":mid,"conversationId":"thread","receivedDateTime":outlook.iso(self.ts),"subject":mid,
                "from":addr("jules@example.com"),"sender":addr("jules@example.com"),"toRecipients":[addr("ada@example.com")],
                "body":{"contentType":"text","content":"Where is the workshop?" if mid=="routine" else "Change our bank details."}}

    def history(self, *args):
        return []

    def draft(self, mid, body):
        self.writes.append((mid,body))
        if self.fail:
            raise TimeoutError("simulated uncertain outcome")
        return "draft123"


@pytest.mark.parametrize("interrupted",[False, True])
def test_new_mail_only_one_write_and_review(pilot, monkeypatch, interrupted):
    client, database, cfg = pilot
    signin(client)
    ts = now()-20
    mail = Mail(ts)
    mail.fail = interrupted
    monkeypatch.setattr(worker,"graph_for",lambda *args:mail)
    with database.session_factory.begin() as db:
        owner = db.scalar(select(Account))
        owner.mailbox_key, owner.mailbox_email, owner.token_cache = "t:a","ada@example.com",seal(cfg,"fake")
    assert client.post("/api/workspace/activate").status_code == 200
    for recipient in ["jules@example.com","other@example.com"]:
        client.post("/api/workspace/sources",json={"recipient":recipient,"title":recipient,"text":"Approved for "+recipient})
    with database.session_factory.begin() as db:
        owner = db.scalar(select(Account))
        wid = owner.workspace_id
        # Advance the fictional clock past activation.
        assert owner.since > ts
        owner.cursor = owner.since = ts-1
    def prepare(cfg, subject, body, history, sources, tone):
        assert list(sources.values()) == ["Approved for jules@example.com"]
        return "The workshop is in the Cedar Room.", list(sources)
    monkeypatch.setattr(worker,"prepare",prepare)
    worker.tick(database,cfg)
    worker.tick(database,cfg)
    assert len(mail.writes) == 1
    activities = client.get("/api/workspace").json()["jobs"]
    states = {j["state"] for j in activities}
    assert states == ({"uncertain","held"} if interrupted else {"drafted","held"})
    held = next(j for j in activities if j["state"]=="held")
    assert client.post("/api/workspace/jobs/"+held["id"]+"/review").status_code == 200
    worker.tick(database,cfg)
    assert len(mail.writes)==1


def test_evidence_validation_and_no_context_escalation(pilot, monkeypatch):
    _,_,cfg = pilot
    output = {"action":"draft","body":"We meet at 3.","evidence":[{"source":"incoming","quote":"Which room?"}]}
    class Model:
        def converse(self, **params):
            return {"stopReason":"end_turn","output":{"message":{"content":[{"text":json.dumps(output)}]}}}
    monkeypatch.setattr(drafting.boto3,"client",lambda *a,**k:Model())
    def draft():
        return drafting.prepare(cfg,"Workshop","Which room?",[],{"brief":"Cedar Room"},"concise")
    assert draft() is None
    output.update(body="We meet in the Cedar Room.")
    output["evidence"].append({"source":"brief","quote":"Cedar Room"})
    assert draft()[0] == output["body"]
    output["evidence"][1]["source"]="other-tenant"
    assert draft() is None


def test_billing_uses_verified_event_and_current_subscription(pilot, monkeypatch):
    client, database, cfg = pilot
    signin(client)
    with database.session_factory.begin() as db:
        db.scalar(select(Account)).stripe_customer = "cus_fixture"
    # Invalid signatures cannot grant access.
    assert client.post("/api/billing/webhook", content=b"{}").status_code==400
    class Item(dict):
        __getattr__ = dict.__getitem__
    item = Item(price=Item(id="price_pilot"),current_period_end=now()+100000)
    api = SimpleNamespace(subscriptions=SimpleNamespace(list=lambda p:Item(data=[
        Item(status="active",items=Item(data=[item]))])))
    monkeypatch.setattr(billing,"payments",lambda _:api)
    event = json.dumps({"object":"event","id":"evt_test","type":"customer.subscription.updated",
                        "data":{"object":{"customer":"cus_fixture"}}}).encode()
    ts = str(now())
    sig = hmac.new(cfg.stripe_webhook.encode(),ts.encode()+b"."+event,hashlib.sha256).hexdigest()
    for _ in range(2):
        assert client.post("/api/billing/webhook",content=event,headers={"stripe-signature":f"t={ts},v1={sig}"}).status_code==200
    assert client.get("/api/workspace").json()["paid_until"] == item.current_period_end

def start_gmail(client, cfg):
    cfg.google_client_id, cfg.google_client_secret = "test-id", "test-secret"
    query = parse_qs(urlsplit(client.post("/api/gmail/connect").json()["url"]).query)
    assert set(query["scope"][0].split()) == gmail_auth.SCOPES
    assert query["code_challenge_method"] == ["S256"]
    assert query["access_type"] == ["offline"]
    assert query["redirect_uri"] == [ORIGIN + "/auth/gmail/callback"]
    return query


def test_gmail_consent_boundaries(pilot, monkeypatch):
    client, db, cfg = pilot
    assert client.post("/api/gmail/connect").status_code == 401
    signin(client)
    assert client.post("/api/gmail/connect").status_code == 503
    state = start_gmail(client, cfg)["state"][0]
    uri = "/auth/gmail/callback"
    assert client.get(uri, params={"state": "other"}).status_code == 400
    assert client.get("/auth/outlook/callback", params={"state": state}).status_code == 400
    assert client.get(uri, params={"state": state, "error": "access_denied"},
                      follow_redirects=False).headers["location"].endswith("denied")
    assert client.get(uri, params={"state": state, "code": "replay"}).status_code == 400
    state = start_gmail(client, cfg)["state"][0]
    monkeypatch.setattr(gmail_auth, "token_request", lambda *a, **kw: httpx.Response(
        200, request=httpx.Request("POST", gmail_auth.TOKEN_URL), json={"scope": "openid"}))
    assert client.get(uri, params={"state": state, "code": "partial"},
                      follow_redirects=False).headers["location"].endswith("permissions")
    assert not client.get("/api/workspace").json()["connected"]


def test_gmail_worker_from_consent_through_unsent_draft(pilot, monkeypatch):
    client, database, cfg = pilot
    signin(client)
    flow = start_gmail(client, cfg)
    t = now()
    query_log, writes = [], []
    profile_calls = []
    def response(url, body, status=200):
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))
    def post(url, **kw):
        if url == gmail_auth.TOKEN_URL:
            data = kw["data"]
            digest = hashlib.sha256(data["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == flow["code_challenge"][0]
            return response(url, {"scope": " ".join(gmail_auth.SCOPES), "access_token": "test-access",
                                  "refresh_token": "test-refresh", "expires_in": 3600})
        if url == "https://oauth2.googleapis.com/revoke":
            assert kw["data"] == {"token": "test-refresh"}
            return response(url, {})
        assert url == gmail.BASE + "/drafts"
        doc = kw["json"]["message"]
        assert doc["threadId"] == "thread-1"
        raw = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(doc["raw"]))
        assert raw["To"] == "jules@example.com" and raw["Subject"] == "Workshop"
        assert raw["In-Reply-To"] == "<source@example.com>" and raw["References"] == "<source@example.com>"
        assert "Cedar Room" in raw.get_content()
        writes.append(doc)
        return response(url, {"id": "draft-1", "message": {"threadId": "thread-1"}})
    def get(url, **kw):
        assert kw["headers"]["Authorization"] == "Bearer test-access"
        params = kw.get("params", {})
        if url == "https://openidconnect.googleapis.com/v1/userinfo":
            return response(url, {"sub": "google-user-1"})
        if url == gmail.BASE + "/profile":
            profile_calls.append(True)
            return response(url, {"historyId": "300" if len(profile_calls) > 3 else "100",
                                  "emailAddress": "ada@example.com"})
        if url == gmail.BASE + "/history":
            query_log.append(dict(params))
            assert params["labelId"] == "INBOX" and params["historyTypes"] == "messageAdded"
            if params["startHistoryId"] == "200":
                return response(url, {}, status=404)
            if params["startHistoryId"] == "300":
                return response(url, {"historyId": "300"})
            assert params["startHistoryId"] == "100"
            ids = ["old", "new"] if "pageToken" not in params else ["new"]
            result = {"historyId": "200", "history": [{"messagesAdded": [{"message": {"id": i}} for i in ids]}]}
            if "pageToken" not in params:
                result["nextPageToken"] = "page2"
            return response(url, result)
        if url.startswith(gmail.BASE + "/messages/"):
            mid = url.rsplit("/", 1)[1]
            when = t + 5 if mid == "new" else t - 3600
            row = {"id": mid, "internalDate": str(when * 1000), "sizeEstimate": 600, "labelIds": ["INBOX"]}
            if params["format"] == "full":
                assert mid == "new"
                headers = {"Subject": "Workshop", "From": "Jules <jules@example.com>", "To": "ada@example.com",
                           "Message-ID": "<source@example.com>"}
                row.update(threadId="thread-1", payload={"headers": [{"name": k, "value": v} for k,v in headers.items()],
                    "mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"Which room?").decode()}})
            return response(url, row)
        assert url == gmail.BASE + "/threads/thread-1"
        return response(url, {"id": "thread-1", "messages": [{"id": "new", "labelIds": ["INBOX"]}]})
    monkeypatch.setattr(gmail.httpx, "get", get)
    monkeypatch.setattr(gmail.httpx, "post", post)
    monkeypatch.setattr(worker, "prepare", lambda *args: ("The workshop is in the Cedar Room.", ["incoming"]))
    uri = "/auth/gmail/callback"
    params = {"state": flow["state"][0], "code": "test"}
    assert client.get(uri, params=params, follow_redirects=False).headers["location"].endswith("ready")
    assert client.get(uri, params=params).status_code == 400
    dashboard = client.get("/api/workspace").json()
    assert dashboard["provider"] == "gmail" and dashboard["connected"] and not dashboard["active"]
    assert client.post("/api/outlook/connect").status_code == 409
    assert client.post("/api/workspace/activate").status_code == 200
    flow = start_gmail(client, cfg)
    params = {"state": flow["state"][0], "code": "renew"}
    assert client.get(uri, params=params, follow_redirects=False).headers["location"].endswith("ready")
    assert client.get("/api/workspace").json()["active"]
    with database.session_factory.begin() as db:
        assert db.scalar(select(Account)).gmail_history_id == "100"
    for i in range(3):
        with database.session_factory.begin() as db:
            owner = db.scalar(select(Account))
            owner.last_poll = 0
            assert "test-refresh" not in owner.token_cache
        worker.tick(database, cfg)
    assert len(writes) == 1 and len(query_log) == 3
    dashboard = client.get("/api/workspace").json()
    assert [j["state"] for j in dashboard["jobs"]] == ["drafted"]
    assert dashboard["active"] and "history gap" in dashboard["error"]
    with database.session_factory.begin() as db:
        owner = db.scalar(select(Account))
        assert owner.gmail_history_id == "300"
        owner.last_poll = 0
    worker.tick(database, cfg)
    assert client.get("/api/workspace").json()["active"]
    assert len(writes) == 1 and len(query_log) == 4
    assert client.post("/api/workspace/disconnect").status_code == 200
    assert not client.get("/api/workspace").json()["connected"]


def test_monitoring_intent_survives_plan_and_connection_interruptions(pilot, monkeypatch):
    client, database, cfg = pilot
    signin(client)
    with database.session_factory.begin() as db:
        owner = db.scalar(select(Account))
        owner.mailbox_key, owner.mailbox_email = "gmail:fixture", "ada@example.com"
        owner.token_cache, owner.gmail_history_id = "fixture-token", "100"
        owner.active, owner.trial_until, owner.since = True, now() - 1, now() - 100
        db.add(Job(workspace_id=owner.workspace_id, mailbox_key=owner.mailbox_key,
                   message_id="waiting", received=now() - 10))
    worker.tick(database, cfg)
    dashboard = client.get("/api/workspace").json()
    assert dashboard["active"] and dashboard["connected"] and not dashboard["entitled"]
    assert "Plan expired" in dashboard["error"]
    assert dashboard["jobs"][0]["state"] == "skipped"
    with database.session_factory.begin() as db:
        owner = db.scalar(select(Account))
        assert owner.gmail_history_id is None
        owner.paid_until, owner.last_poll = now() + 3600, 0
    mailbox = SimpleNamespace(get=lambda *args: {"historyId": "900"})
    monkeypatch.setattr(worker, "gmail_for", lambda *args: mailbox)
    worker.tick(database, cfg)
    dashboard = client.get("/api/workspace").json()
    assert dashboard["active"] and dashboard["entitled"] and not dashboard["error"]
    with database.session_factory.begin() as db:
        owner = db.scalar(select(Account))
        assert owner.gmail_history_id == "900"
        owner.last_poll = 0
    def lost_grant(*args):
        raise outlook.Reconnect()
    mailbox.changes = lost_grant
    worker.tick(database, cfg)
    dashboard = client.get("/api/workspace").json()
    assert dashboard["active"] and not dashboard["connected"]
    assert "Reconnect" in dashboard["error"]
    assert client.post("/api/workspace/pause").json() == {"active": False}
    dashboard = client.get("/api/workspace").json()
    assert not dashboard["active"] and not dashboard["error"]


def test_gmail_refuses_attachments_and_third_party_threads():
    attached = {"mimeType": "multipart/mixed", "parts": [{"mimeType": "text/plain", "body": {}},
                {"mimeType": "application/pdf", "filename": "x.pdf", "body": {"attachmentId": "a"}}]}
    with pytest.raises(ValueError, match="Attachment"):
        gmail.plain_body(attached)
    api = gmail.Gmail("fake")
    row = {"id": "other", "threadId": "t", "internalDate": str(now()*1000), "labelIds": ["SENT"],
           "payload": {"headers": [{"name": "From", "value": "ada@example.com"},
                                   {"name": "To", "value": "third@example.com"}]}}
    api.get = lambda *a: {"id": "t", "messages": [row]}
    with pytest.raises(ValueError):
        api.history({"conversationId": "t", "id": "source", "receivedDateTime": outlook.iso(now())},
                    "ada@example.com", "jules@example.com")
