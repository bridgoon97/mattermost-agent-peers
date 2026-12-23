"""Bounded, outbound-only Mattermost intake and delivery metadata.

The application owns authorization. This module only validates API envelopes and
records receipt IDs in the existing route-private database. No telemetry.
"""
import re
import sqlite3
import time
from urllib.parse import urlencode

ID = re.compile(r"[a-z0-9]{26}")
EVENT = re.compile(r"[a-z0-9]{24,26}")
PAGE = 60
MAX_PAGES = 10
OVERLAP = 5000


def identifier(pattern, value):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("Malformed transport identifier")
    return value


def read_window(mm, channel, since, started):
    """Read a complete, bounded window before dispatch (newest page, then before IDs).

    Mattermost's since query may return nonconsecutive posts. Anchor each page to
    its oldest returned post instead. Never trust incidental thread rows, foreign
    channels or future timestamps, and never advance on an incomplete window.
    """
    identifier(ID, channel)
    cutoff = max(started, since - OVERLAP)
    now = int(time.time() * 1000)
    records = {}
    before = None
    previous_time = None
    for _ in range(MAX_PAGES):
        query = dict(page=0, per_page=PAGE, collapsedThreads="false", skipFetchThreads="true")
        if before is not None:
            query["before"] = before
        response = mm.call("/channels/" + channel + "/posts?" + urlencode(query))
        if not isinstance(response, dict):
            raise ValueError("Malformed channel page")
        order, posts = response.get("order"), response.get("posts")
        if (not isinstance(order, list) or not isinstance(posts, dict) or len(order) > PAGE
                or len({identifier(ID, ident) for ident in order}) != len(order)):
            raise ValueError("Malformed ordered channel page")
        if not order:
            return sorted(records.values(), key=lambda p: (p["create_at"], p["id"]))
        reached = False
        for ident in order:
            row = posts.get(ident)
            if not isinstance(row, dict) or row.get("id") != ident or row.get("channel_id") != channel:
                raise ValueError("Foreign or missing ordered post")
            stamp = row.get("create_at")
            if type(stamp) is not int or not 0 < stamp <= now + OVERLAP:
                raise ValueError("Invalid channel timestamp")
            if previous_time is not None and stamp > previous_time:
                raise ValueError("Channel page not ordered by creation time")
            if ident == before or ident in records:
                raise ValueError("Repeated page anchor")
            previous_time = stamp
            if stamp < cutoff:
                reached = True
            elif not reached:
                records[ident] = row
        if reached or len(order) < PAGE:
            return sorted(records.values(), key=lambda p: (p["create_at"], p["id"]))
        before = order[-1]
    raise ValueError("Channel backlog exceeds bounded scan; no cursor advancement")


def same_post(mm, expected):
    fresh = mm.call("/posts/" + identifier(ID, expected.get("id")))
    if not isinstance(fresh, dict) or any(fresh.get(k) != expected.get(k) for k in (
            "id", "channel_id", "user_id", "root_id", "message", "type", "create_at",
            "edit_at", "delete_at", "file_ids", "props")) or (
            (fresh.get("metadata") or {}).get("files") != (expected.get("metadata") or {}).get("files")):
        raise ValueError("Message changed before action or release")


class Receipts:
    """Never retain message bodies, prompts, file names or model secrets.

    Commit an attempted send before the wire call. A failed/ambiguous call is
    never automatically retried because the remote server could have accepted it.
    """
    def __init__(self, db, bot):
        self.db = db
        self.bot = identifier(ID, bot)
        db.execute("""CREATE TABLE IF NOT EXISTS delivery_receipts(
            event TEXT NOT NULL, purpose TEXT NOT NULL,
            channel TEXT NOT NULL, root TEXT NOT NULL, attempted INTEGER NOT NULL,
            posted_id TEXT UNIQUE, confirmed INTEGER,
            PRIMARY KEY(event, purpose))""")
        db.commit()

    def send(self, mm, event, purpose, payload):
        event = identifier(EVENT, event)
        if purpose not in ("reply", "consult", "notice", "peer-result", "status", "permission-notice", "queue-control"):
            raise ValueError("Unknown delivery purpose")
        channel = identifier(ID, payload.get("channel_id"))
        root = payload.get("root_id") or ""
        if root:
            identifier(ID, root)
        created = int(time.time())
        claimed = self.db.execute(
            "INSERT OR IGNORE INTO delivery_receipts(event,purpose,channel,root,attempted) VALUES(?,?,?,?,?)",
            (event, purpose, channel, root, created)).rowcount
        self.db.commit()
        if not claimed:
            raise ValueError("Delivery already attempted; no automatic resend")
        sent = mm.call("/posts", payload)
        if (not isinstance(sent, dict) or sent.get("channel_id") != channel
                or sent.get("user_id") != self.bot or (sent.get("root_id") or "") != root
                or sent.get("delete_at") or sent.get("edit_at") or sent.get("type")):
            raise ValueError("Unverified delivery acknowledgement")
        ident = identifier(ID, sent.get("id"))
        if ident in {event, root}:
            raise ValueError("Delivery must return a new post ID")
        try:
            self.db.execute("UPDATE delivery_receipts SET posted_id=?,confirmed=? WHERE event=? AND purpose=?",
                            (ident, int(time.time()), event, purpose))
            self.db.commit()
        except sqlite3.Error:
            self.db.rollback()
            raise
        return sent


class PollDelay:
    """Bound repeated errors locally without reporting to an external service."""
    def __init__(self):
        self.delay = 3

    def next(self, success):
        self.delay = 3 if success else min(30, self.delay * 2)
        return self.delay
