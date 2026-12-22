"""Provider boundaries are faked. Tenant, consent, ledger and policy checks run normally."""
from datetime import UTC, datetime
import hashlib
import hmac
import json
import os
from types import SimpleNamespace
import uuid

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from replywise import billing, drafting, identity, outlook, worker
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
