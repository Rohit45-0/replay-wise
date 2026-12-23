"""Gmail Inbox intake and thread-bound, unsent replies."""
import base64
import re
from email import policy
from email.message import EmailMessage
from urllib.parse import quote

import httpx

from .outlook import Reconnect, address, epoch, iso
from .pilot_models import now

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
MESSAGE_ID = re.compile(r"<[^<>\s@]+@[^<>\s@]+>")
SKIP_LABELS = {"DRAFT", "TRASH", "SPAM"}


class HistoryExpired(Exception):
    pass


def header_map(payload):
    result = {}
    for header in payload.get("headers", []):
        # Unfold legal header continuations. Reject control characters elsewhere.
        value = re.sub(r"\r?\n[ \t]+", " ", header["value"])
        result.setdefault(header["name"].lower(), []).append(value)
    return result


def addresses(headers, name):
    rows = []
    for value in headers.get(name, []):
        parsed = policy.default.header_factory(name, value)
        if parsed.defects or any(ord(c) < 32 for c in value):
            raise ValueError("Ambiguous address")
        for item in parsed.addresses:
            if not item.username or not item.domain:
                raise ValueError("Incomplete address")
            rows.append({"emailAddress": {"address": item.addr_spec.lower()}})
    return rows


def envelope(payload):
    headers = header_map(payload)
    origin = addresses(headers, "from")
    sender = addresses(headers, "sender") if "sender" in headers else origin
    if len(sender) != 1 or len(origin) != 1:
        raise ValueError("Ambiguous sender")
    return {"from": origin[0], "sender": sender[0], "toRecipients": addresses(headers, "to"),
            "ccRecipients": addresses(headers, "cc"), "bccRecipients": addresses(headers, "bcc"),
            "replyTo": addresses(headers, "reply-to")}


def plain_body(part):
    mime = part.get("mimeType", "").lower()
    content = part.get("body", {})
    headers = header_map(part)
    if part.get("filename") or content.get("attachmentId") or any(
            v.lower().startswith("attachment") for v in headers.get("content-disposition", [])):
        raise ValueError("Attachment")
    if mime in {"multipart/mixed", "multipart/alternative", "multipart/related"}:
        return "".join(plain_body(child) for child in part.get("parts", []))
    if mime == "text/html":
        return ""  # Use the plain alternative when present.
    if mime != "text/plain" or int(content.get("size", 0)) > 48000:
        raise ValueError("Unsupported body")
    data = content.get("data", "")
    if len(data) > 64000:
        raise ValueError("Oversized body")
    charset = policy.default.header_factory("content-type", headers.get("content-type", ["text/plain"])[0])
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    return raw.decode(charset.params.get("charset", "utf-8"))


def in_inbox(row):
    labels = set(row["labelIds"])
    return "INBOX" in labels and not labels.intersection(SKIP_LABELS | {"SENT"})


def received(row):
    return int(row["internalDate"]) // 1000


class Gmail:
    def __init__(self, token):
        self.headers = {"Authorization": "Bearer " + token}

    def get(self, path, params=None):
        response = httpx.get(BASE + path, headers=self.headers, params=params, timeout=10)
        if response.status_code == 401:
            raise Reconnect()
        response.raise_for_status()
        return response.json()

    def changes(self, history_id, page_token, since):
        params = {"startHistoryId": history_id, "labelId": "INBOX", "historyTypes": "messageAdded",
                  "maxResults": 10, "fields": "history(messagesAdded(message(id))),nextPageToken,historyId"}
        if page_token:
            params["pageToken"] = page_token
        try:
            page = self.get("/history", params)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise HistoryExpired() from None
            raise
        ids = dict.fromkeys(item["message"]["id"] for event in page.get("history", [])
                            for item in event.get("messagesAdded", []))
        rows = []
        for mid in ids:
            try:
                row = self.get("/messages/" + quote(mid, safe=""), {"format": "metadata",
                               "fields": "id,internalDate,labelIds"})
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    continue
                raise
            if in_inbox(row) and received(row) >= since:
                rows.append({"id": mid, "receivedDateTime": iso(received(row))})
        return rows, page["historyId"], page.get("nextPageToken", "")

    def message(self, mid):
        path = "/messages/" + quote(mid, safe="")
        meta = self.get(path, {"format": "metadata", "fields": "id,labelIds,internalDate,sizeEstimate"})
        result = {"id": mid, "receivedDateTime": iso(received(meta))}
        if not in_inbox(meta) or meta["sizeEstimate"] > 200000:
            return {**result, "reviewReason": "Message moved or exceeds the Gmail review limit."}
        row = self.get(path, {"format": "full"})
        if not in_inbox(row):
            return {**result, "reviewReason": "Message moved out of Inbox."}
        payload = row["payload"]
        try:
            participants = envelope(payload)
            headers = header_map(payload)
            subject, = headers["subject"]
            reply_id, = headers["message-id"]
            if not MESSAGE_ID.fullmatch(reply_id) or not subject.strip() or any(ord(c) < 32 for c in subject):
                raise ValueError("Invalid reply headers")
            references = " ".join(headers.get("references", [])).split()
            if not all(MESSAGE_ID.fullmatch(v) for v in references):
                raise ValueError("Invalid references")
            body = plain_body(payload)
        except (ValueError, KeyError, LookupError, UnicodeError):
            return {**result, "reviewReason": "Gmail message needs manual review."}
        return {**result, **participants, "conversationId": row["threadId"], "subject": subject,
                "internetMessageHeaders": payload["headers"], "body": {"contentType": "text", "content": body},
                "replyId": reply_id, "references": references[-15:]}

    def history(self, message, mailbox, sender):
        tid = message["conversationId"]
        fields = "id,messages(id,threadId,internalDate,labelIds,payload/headers)"
        thread = self.get("/threads/" + quote(tid, safe=""), {"format": "metadata", "fields": fields,
                          "metadataHeaders": ["From", "Sender", "To", "Cc", "Bcc", "Reply-To"]})
        if thread["id"] != tid or len(thread["messages"]) > 20:
            raise ValueError("Thread exceeds review limit")
        history = []
        for row in thread["messages"]:
            labels = set(row["labelIds"])
            if "DRAFT" in labels:
                raise ValueError("A draft already exists")
            if row["id"] == message["id"] or received(row) < now() - 30 * 86400:
                continue
            if labels.intersection(SKIP_LABELS) or not labels.intersection({"INBOX", "SENT"}):
                continue
            env = envelope(row["payload"])
            origin = address(env["from"])
            targets = [address(item) for item in env["toRecipients"]]
            if (row["threadId"] != tid or env["ccRecipients"] or env["bccRecipients"]
                    or address(env["sender"]) != origin or (origin, targets) not in
                    [(sender, [mailbox]), (mailbox, [sender])]
                    or [address(x) for x in env["replyTo"]] not in ([], [origin])
                    or received(row) >= epoch(message["receivedDateTime"])):
                raise ValueError("Thread has other participants or newer activity")
            excerpt = self.get("/messages/" + quote(row["id"], safe=""),
                               {"format": "full", "fields": "id,labelIds,snippet"})
            if set(excerpt["labelIds"]) != labels:
                raise ValueError("Thread changed")
            history.append({"date": iso(received(row)), "text": excerpt.get("snippet", "")[:500]})
        return sorted(history, key=lambda item: item["date"])

    def draft(self, message, text):
        reply = EmailMessage(policy=policy.SMTP)
        reply["To"] = address(message["from"])
        reply["Subject"] = message["subject"]
        reply["In-Reply-To"] = message["replyId"]
        reply["References"] = " ".join([*message["references"], message["replyId"]])
        reply.set_content(text)
        raw = base64.urlsafe_b64encode(reply.as_bytes()).decode()
        response = httpx.post(BASE + "/drafts", headers=self.headers, timeout=15,
                              json={"message": {"raw": raw, "threadId": message["conversationId"]}})
        response.raise_for_status()
        result = response.json()
        if not result.get("id") or result.get("message", {}).get("threadId") != message["conversationId"]:
            raise ValueError("Unconfirmed Gmail draft")
        return result["id"]
