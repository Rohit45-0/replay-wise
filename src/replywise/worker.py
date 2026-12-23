"""Poll bounded Inbox windows and persist work before making any mailbox write."""
import logging
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfoNotFoundError

import httpx
from fastapi import HTTPException
from sqlalchemy import delete, func, select, update

from .access import audit, entitled, seal, unseal
from .calendar import draft_suggestions
from .config import get_settings
from .database import Database
from .drafting import disposition, prepare
from .gmail import HistoryExpired
from .gmail_auth import gmail_for
from .outlook import Reconnect, address, epoch, graph_for
from .pilot_models import Account, EnterpriseInquiry, Job, Source, now
from .workspace import preferences

log = logging.getLogger("replywise.worker")


def locked(db, wid):
    return db.scalar(select(Account).where(Account.workspace_id == wid).with_for_update()
                     .execution_options(populate_existing=True))


def enabled(owner):
    return owner and owner.active and owner.token_cache and entitled(owner)


def enqueue(db, owner, messages):
    for message in messages:
        received = epoch(message["receivedDateTime"])
        if received < owner.since:
            continue
        where = (Job.workspace_id == owner.workspace_id, Job.mailbox_key == owner.mailbox_key,
                 Job.message_id == message["id"])
        if not db.scalar(select(Job.id).where(*where)):
            db.add(Job(workspace_id=owner.workspace_id, mailbox_key=owner.mailbox_key,
                       message_id=message["id"], received=received))
            db.flush()


def ingest(db, owner, graph, end):
    page = graph.arrivals(owner.cursor, end, owner.next_page)
    enqueue(db, owner, (m for m in page["value"] if epoch(m["receivedDateTime"]) < end))
    owner.next_page = page.get("@odata.nextLink", "")
    owner.window_end = end if owner.next_page else 0
    if not owner.next_page:
        owner.cursor = end


def scan(database, wid, cfg):
    with database.session_factory.begin() as db:
        owner = locked(db, wid)
        if not owner or not owner.active:
            return
        if now() - owner.last_poll < 20:
            return
        owner.last_poll = now()
        if not owner.token_cache:
            owner.error = "Reconnect your mailbox. Monitoring will resume automatically."
            return
        if not entitled(owner):
            if owner.error != "Plan expired. Monitoring will resume when access is restored.":
                audit(db, owner, "Monitoring awaiting plan renewal")
            owner.error = "Plan expired. Monitoring will resume when access is restored."
            # A renewed plan starts with new arrivals, not mail from the unpaid gap.
            owner.since = now()
            owner.cursor = owner.since
            owner.gmail_history_id = None
            owner.next_page, owner.window_end = "", 0
            for job in db.scalars(select(Job).where(Job.workspace_id == wid, Job.state == "queued")):
                job.state, job.reason = "skipped", "Plan expired before processing."
            return
        if owner.provider == "gmail" and not owner.gmail_history_id:
            owner.gmail_history_id = gmail_for(owner, cfg).get("/profile", {"fields": "historyId"})["historyId"]
            owner.since = now()
            owner.error = ""
            audit(db, owner, "Monitoring resumed after plan renewal")
            return
        if owner.provider == "gmail":
            gmail = gmail_for(owner, cfg)
            try:
                rows, checkpoint, token = gmail.changes(owner.gmail_history_id, owner.next_page, owner.since)
            except HistoryExpired:
                owner.gmail_history_id = gmail.get("/profile", {"fields": "historyId"})["historyId"]
                owner.next_page = ""
                owner.error = "Gmail history gap. Monitoring restarted for new mail; check the gap manually."
                audit(db, owner, "Gmail history gap; monitoring restarted from current Inbox")
                return
            enqueue(db, owner, rows)
            owner.next_page = token
            if not token:
                owner.gmail_history_id = checkpoint
            owner.error = ""
            return
        end = owner.window_end or min(now() - 5, owner.cursor + 86400)
        if end > owner.cursor:
            ingest(db, owner, graph_for(owner, cfg), end)
            owner.error = ""


def claim(database, wid):
    with database.session_factory.begin() as db:
        owner = locked(db, wid)
        if not enabled(owner):
            return
        if not owner.start_hour <= datetime.now(UTC).hour < owner.end_hour:
            return
        job = db.scalar(select(Job).where(Job.workspace_id == wid, Job.state == "queued")
                        .order_by(Job.received, Job.id).limit(1))
        if not job:
            return
        if job.received < owner.since or job.mailbox_key != owner.mailbox_key:
            job.state, job.reason = "skipped", "Outside current activation."
            return
        # This transaction must commit before any provider write. After a crash the claim
        # remains visible for human reconciliation and will never be selected for retry.
        job.state, job.reason = "uncertain", "Processing interrupted or in progress. Check your mailbox Drafts."
        return job.id


def process(database, wid, jid, cfg):
    with database.session_factory.begin() as db:
        owner = locked(db, wid)
        job = db.get(Job, jid)
        if job is None or job.state != "uncertain":
            return
        if not enabled(owner) or job.received < owner.since or owner.mailbox_key != job.mailbox_key:
            job.state, job.reason = "skipped", "Outside current activation."
            return
        if not owner.start_hour <= datetime.now(UTC).hour < owner.end_hour:
            job.state, job.reason = "queued", ""
            return
        graph = gmail_for(owner, cfg) if owner.provider == "gmail" else graph_for(owner, cfg)
        try:
            message = graph.message(job.message_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                job.state, job.reason = "skipped", "Message moved out of Inbox."
                return
            raise
        if message.get("id") != job.message_id or epoch(message["receivedDateTime"]) != job.received:
            job.state, job.reason = "held", "Message identity changed."
            return
        if message.get("reviewReason"):
            job.state, job.reason = "held", message["reviewReason"]
            return
        job.title = seal(cfg, (message.get("subject") or "(No subject)")[:180])
        state, reason = disposition(message, owner)
        if state != "eligible":
            job.state, job.reason = state, reason
            return
        today = now() // 86400 * 86400
        count = db.scalar(select(func.count(Job.id)).where(Job.workspace_id == wid, Job.model_at >= today))
        if count >= owner.daily_limit:
            job.state, job.reason = "held", "Daily model limit reached."
            return
        sender = address(message["from"])
        try:
            history = graph.history(message, owner.mailbox_email, sender)
        except ValueError:
            job.state, job.reason = "held", "Thread requires manual review."
            return
        documents = db.scalars(select(Source).where(Source.workspace_id == wid, Source.recipient == sender)).all()
        sources = {str(d.id): unseal(cfg, d.content) for d in documents}
        pref = preferences(db, owner)
        try:
            calendar_times = draft_suggestions(owner, cfg, message["subject"], message["body"]["content"])
        except (HTTPException, ValueError, ZoneInfoNotFoundError):
            calendar_times = []  # Mail drafting stays available if Calendar is unavailable.
        job.model_at = now()
        generated = prepare(cfg, message["subject"], message["body"]["content"], history, sources,
                            pref.reply_tone, calendar_times)
        if generated is None:
            job.state, job.reason = "held", "Reply or supporting evidence needs review."
            return
        text, used = generated
        if not entitled(owner):
            job.state, job.reason = "held", "Plan expired during preparation."
            return
        job.source_ids = "\n".join([d.title for d in documents if str(d.id) in used])
        # Serialize with pause, deletion and source revocation through this workspace lock.
        # Both providers create a single unsent reply in the source thread.
        job.draft_id = graph.draft(message, text + ("\n\n" + pref.signature if pref.signature else ""))
        job.state, job.reason = "drafted", "Unsent reply created in Drafts."


def tick(database, cfg, seconds=40):
    deadline = time.monotonic() + seconds
    with database.session_factory.begin() as db:
        db.execute(update(Job).where(Job.received < now() - 30 * 86400, Job.title != "").values(title="", source_ids=""))
        db.execute(delete(EnterpriseInquiry).where(EnterpriseInquiry.created_at < now() - 90 * 86400))
        ids = list(db.scalars(select(Account.workspace_id).where(Account.active.is_(True))
                              .order_by(Account.last_poll).limit(60)))
    for wid in ids:
        if time.monotonic() >= deadline:
            break
        try:
            scan(database, wid, cfg)
            for _ in range(5):
                if time.monotonic() >= deadline:
                    break
                jid = claim(database, wid)
                if not jid:
                    break
                process(database, wid, jid, cfg)
        except Exception as exc:
            with database.session_factory.begin() as db:
                owner = locked(db, wid)
                if owner:
                    owner.last_poll = now()
                    if isinstance(exc, Reconnect):
                        owner.token_cache = ""
                        owner.error = "Reconnect your mailbox. Monitoring will resume automatically."
                    else:
                        owner.error = "Worker needs attention. Inspect held items and your mailbox Drafts."
            log.warning("Mailbox processing needs attention (%s)", type(exc).__name__)


if __name__ == "__main__":
    cfg = get_settings()
    database = Database(cfg.database_url)
    while True:
        tick(database, cfg)
        time.sleep(20)
