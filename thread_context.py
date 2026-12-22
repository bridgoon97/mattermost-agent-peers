"""Live Mattermost context. No historical message is dispatched as a turn."""
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode

IDENT = re.compile("[a-z0-9]{26}")
PAGE = 100


def safe(post):
    props = post.get("props") or {}
    return (not post.get("type") and not post.get("delete_at") and not post.get("edit_at")
            and not props.get("from_webhook") and not props.get("attachments")
            and not post.get("file_ids") and not (post.get("metadata") or {}).get("files")
            and isinstance(post.get("message"), str))


def stamp(p):
    return p["create_at"], p["id"]


def members(mm, policy):
    rows = mm.call("/channels/"+policy.channel+"/members?per_page=200")
    if not isinstance(rows, list) or len(rows) >= 200 or any(
            row.get("channel_id") != policy.channel for row in rows):
        raise ValueError("Cannot establish complete private membership")
    return {row["user_id"] for row in rows}


class Thread:
    def __init__(self, mm, policy, post):
        self.mm, self.policy, self.post = mm, policy, post
        self.root = post.get("root_id") or post["id"]
        self.audience = members(mm, policy)
        self.allowed = self.audience & (policy.humans | set(policy.peers) | {policy.own_id})
        if not {policy.own_id, post["user_id"]} <= self.allowed:
            raise ValueError("Inactive sender or bot")
        self.original = post if post["id"] == self.root else mm.call("/posts/"+self.root)
        if not self.valid_root(self.original, self.root):
            raise ValueError("Unverified human thread")

    def valid_root(self, row, root):
        return (row.get("id") == root and not row.get("root_id")
                and row.get("channel_id") == self.policy.channel
                and row.get("user_id") in self.allowed & self.policy.humans
                and not row.get("type") and not row.get("delete_at")
                and not (row.get("props") or {}).get("from_webhook"))

    def verify(self):
        if members(self.mm, self.policy) != self.audience:
            raise ValueError("Channel membership changed")
        for expected in (self.original, self.post):
            fresh = self.mm.call("/posts/"+expected["id"])
            if any(fresh.get(k) != expected.get(k) for k in (
                    "id", "root_id", "channel_id", "user_id", "message", "create_at",
                    "edit_at", "delete_at", "file_ids", "type", "props")):
                raise ValueError("Thread changed before delivery")
            if expected is self.post:
                break

    def earlier(self):
        if self.post["id"] == self.root:
            return {"posts": [], "truncated": False}
        cursor = stamp(self.post)
        records = {self.root: self.original}
        truncated = True
        for _ in range(20):
            query = urlencode(dict(direction="up", perPage=PAGE, fromCreateAt=cursor[0],
                                   fromPost=cursor[1]))
            page = self.mm.call("/posts/"+self.root+"/thread?"+query)["posts"]
            older = []
            for key, row in page.items():
                if key == self.root:
                    continue
                if (key != row.get("id") or not IDENT.fullmatch(key)
                        or row.get("channel_id") != self.policy.channel or row.get("root_id") != self.root):
                    raise ValueError("Foreign thread row")
                if stamp(row) < cursor:
                    older.append(stamp(row))
                    records[key] = row
            if len(older) < PAGE:
                truncated = bool(page and not older and len(page) >= PAGE)
                break
            cursor = min(older)
        rows = []
        budget = 24000
        for row in sorted(records.values(), key=stamp, reverse=True):
            if row["user_id"] not in self.allowed or not safe(row):
                continue
            entry = {k: row[k] for k in ("id", "user_id", "create_at", "message")}
            size = len(json.dumps(entry).encode()) + 2
            if size > budget:
                truncated = True
                break
            rows.append(entry)
            budget -= size
        return {"posts": rows[::-1], "truncated": truncated}


class Memory:
    """Explicit human-authored pointers. Revalidate originals on every use."""
    def __init__(self, db, cfg, policy):
        self.db = db
        self.writers = set(cfg["curator_ids"])
        self.ttl = cfg["ttl_seconds"]
        self.project = cfg["project"]
        if (not self.writers or not self.writers <= policy.humans or type(self.ttl) != int
                or not 60 <= self.ttl <= 2592000 or not re.fullmatch("[a-z0-9_-]{1,40}", self.project)):
            raise ValueError("Invalid project memory settings")
        db.execute("""CREATE TABLE IF NOT EXISTS project_notes(
            project TEXT, post TEXT PRIMARY KEY, root TEXT, author TEXT, expires INTEGER)""")
        db.execute("DELETE FROM project_notes WHERE project<>?", (self.project,))
        db.commit()

    def read(self, thread):
        now = int(time.time())
        db = self.db
        db.execute("DELETE FROM project_notes WHERE expires<=?", (now,))
        db.commit()
        notes = []
        for ident, root, author, expires in db.execute(
                "SELECT post,root,author,expires FROM project_notes ORDER BY rowid DESC").fetchall():
            valid = author in self.writers & thread.allowed
            if valid:
                try:
                    row = thread.mm.call("/posts/"+ident)
                    original = row if root == ident else thread.mm.call("/posts/"+root)
                    match = re.fullmatch("@"+re.escape(thread.policy.name)+r"[ \t]+!remember[ \t]+(.{1,320})",
                                         row.get("message", "").strip())
                    valid = (match and safe(row) and row["id"] == ident and row["user_id"] == author
                             and row["channel_id"] == thread.policy.channel and (row.get("root_id") or ident) == root
                             and thread.valid_root(original, root) and not original.get("edit_at")
                             and row["create_at"]//1000 + self.ttl > now)
                except HTTPError as exc:
                    if exc.code not in (403, 404):
                        raise
                    valid = False
            if valid:
                notes.append({"post": ident, "text": match[1], "expires": expires})
            else:
                db.execute("DELETE FROM project_notes WHERE post=?", (ident,))
                db.commit()
        return notes

    def command(self, question, thread):
        row = thread.post
        if question.split()[0] not in ("!remember", "!memory", "!forget"):
            return None
        if row["user_id"] not in self.writers or not safe(row):
            return "Memory operation unavailable."
        if question == "!forget":
            self.db.execute("DELETE FROM project_notes")
            self.db.commit()
            return "Project notes cleared."
        notes = self.read(thread)
        if question == "!memory":
            return "Saved note posts: " + (", ".join(n["post"] for n in notes) or "none")
        if re.fullmatch(r"!remember[ \t]+.{1,320}", question) and len(notes) < 10:
            self.db.execute("INSERT INTO project_notes VALUES(?,?,?,?,?)",
                            (self.project, row["id"], thread.root, row["user_id"],
                             row["create_at"]//1000 + self.ttl))
            self.db.commit()
            return "Project note saved."
        return "Invalid memory command or ten-note limit reached."
