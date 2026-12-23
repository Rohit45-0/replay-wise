import stripe
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .access import account, audit, database, settings
from .config import Settings
from .pilot_models import Account

router = APIRouter(prefix="/api/billing")


def payments(cfg):
    if not all([cfg.stripe_key, cfg.stripe_price, cfg.stripe_webhook]):
        raise HTTPException(503, "Paid subscriptions are awaiting configuration.")
    return stripe.StripeClient(cfg.stripe_key, max_network_retries=1).v1


@router.post("/checkout")
def checkout(owner: Account = Depends(account), cfg: Settings = Depends(settings), db: Session = Depends(database)):
    api = payments(cfg)
    if not owner.token_cache:
        raise HTTPException(409, "Connect your mailbox before subscribing.")
    if not owner.stripe_customer:
        customer = api.customers.create({"metadata": {"workspace": str(owner.workspace_id)}},
                                        options={"idempotency_key": "customer-" + str(owner.workspace_id)})
        owner.stripe_customer = customer.id
        db.flush()
    existing = api.subscriptions.list({"customer": owner.stripe_customer, "status": "all", "limit": 100})
    if any(s.status not in {"canceled", "incomplete_expired"} for s in existing.data):
        raise HTTPException(409, "Manage your existing subscription in the billing portal.")
    # Reuse the open checkout when the browser retries or the customer returns later.
    opened = api.checkout.sessions.list({"customer": owner.stripe_customer, "status": "open", "limit": 1})
    if opened.data:
        url = opened.data[0].url
    else:
        session = api.checkout.sessions.create({"mode": "subscription", "customer": owner.stripe_customer,
            "line_items": [{"price": cfg.stripe_price, "quantity": 1}],
            "success_url": cfg.public_url + "/app?billing=complete", "cancel_url": cfg.public_url + "/app"})
        url = session.url
    db.commit()
    return {"url": url}


@router.post("/portal")
def portal(owner: Account = Depends(account), cfg: Settings = Depends(settings)):
    if not owner.stripe_customer:
        raise HTTPException(409, "No billing account yet.")
    return {"url": payments(cfg).billing_portal.sessions.create(
        {"customer": owner.stripe_customer, "return_url": cfg.public_url + "/app"}).url}


@router.post("/webhook")
async def webhook(request: Request, cfg: Settings = Depends(settings), db: Session = Depends(database)):
    api = payments(cfg)
    body = await request.body()
    try:
        event = stripe.Webhook.construct_event(body, request.headers.get("stripe-signature", ""), cfg.stripe_webhook)
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(400, "Invalid billing event.") from None
    if event.type.startswith("customer.subscription.") or event.type in {"invoice.paid", "invoice.payment_failed", "checkout.session.completed"}:
        customer = getattr(event.data.object, "customer", None)
        if not customer:
            return {"received": True}
        owner = db.scalar(select(Account).where(Account.stripe_customer == customer).with_for_update())
        if owner:
            # Re-read current Stripe state for duplicate and out-of-order deliveries.
            subs = api.subscriptions.list({"customer": customer, "status": "all", "limit": 100})
            owner.paid_until = max((getattr(item, "current_period_end", 0)
                for sub in subs.data if sub.status in {"active", "trialing"}
                for item in sub["items"].data if item.price.id == cfg.stripe_price), default=0)
            db.commit()
    return {"received": True}
