"""Live Mattermost context. No historical message is dispatched as a turn."""
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode

IDENT = re.compile("[a-z0-9]{26}")
PAGE = 100


def client_props(post, protocol=()):
    """Allow inert, typed Mattermost client metadata only. Never use it for identity.

    Protocol keys are opt-in *only* at the already verified Bot route; the
    caller must independently validate their value and provenance.
    """
    props = post.get("props")
    if props is None:
        props = {}
    if not isinstance(props, dict) or set(props) - {"current_team_id", "disable_group_highlight", *protocol}:
        return False
    if "current_team_id" in props and (not isinstance(props["current_team_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{0,64}", props["current_team_id"])):
        return False
    if "disable_group_highlight" in props and type(props["disable_group_highlight"]) is not bool:
        return False
    return True


def client_post(post):
    """An ordinary unedited text post; permitted metadata cannot grant access."""
    return client_props(post) and safe(post)


def safe(post):
    props = post.get("props")
    if props is None:
        props = {}
    return (isinstance(props, dict) and not post.get("type") and not post.get("delete_at") and not post.get("edit_at")
            and not props.get("from_webhook") and not props.get("attachments")
            and not props.get("peers_status_v1")
            and not post.get("file_ids") and not (post.get("metadata") or {}).get("files")
            and isinstance(post.get("message"), str))


def stamp(p):
    return p["create_at"], p["id"]


def members(mm, policy):
    rows = mm.call("/channels/"+policy.channel+"/members?per_page=200")
    if not isinstance(rows, list) or len(rows) >= 200 or any(
            not isinstance(row, dict) or row.get("channel_id") != policy.channel
            or not isinstance(row.get("user_id"), str) or not IDENT.fullmatch(row["user_id"])
            for row in rows):
        raise ValueError("Cannot establish complete private membership")
    return {row["user_id"] for row in rows}


class Thread:
    def __init__(self, mm, policy, post):
        self.mm, self.policy, self.post = mm, policy, post
        self.reset_at = 0
        self.root = post.get("root_id") or post["id"]
        self.audience = members(mm, policy)
        self.allowed = self.audience & (policy.humans | set(policy.peers) | {policy.own_id})
        if self.allowed != self.audience:
            raise ValueError("Unapproved project recipient")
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
                and client_props(row))

    def verify_identity(self, actor):
        if actor not in self.allowed:
            raise ValueError("Unapproved project identity")
        profile = self.mm.call("/users/"+actor)
        peer = self.policy.peers.get(actor)
        if (profile.get("id") != actor or profile.get("delete_at")
                or (actor in self.policy.humans and (profile.get("is_bot") or profile.get("is_guest")))
                or (peer and (profile.get("is_bot") is not True or profile.get("username") != peer))
                or (actor == self.policy.own_id and (profile.get("is_bot") is not True
                                                      or profile.get("username") != self.policy.name))):
            raise ValueError("Project identity changed")

    def verify(self):
        if members(self.mm, self.policy) != self.audience:
            raise ValueError("Channel membership changed")
        for actor in {self.original["user_id"], self.post["user_id"], self.policy.own_id}:
            self.verify_identity(actor)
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
            if (row.get("props") or {}).get("source_result"):
                continue
            if row["create_at"] <= self.reset_at or row["user_id"] not in self.allowed or not safe(row):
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
    """Human-authored pointers. Revalidate originals on every use."""
    def __init__(self, db, cfg, policy):
        self.db = db
        self.writers = set(cfg["curator_ids"])
        self.ttl = cfg["ttl_seconds"]
        self.project = cfg["project"]
        mode = cfg.get("automatic", False)
        if type(mode) is not bool and mode != "model":
            raise ValueError("Expected automatic boolean or model")
        self.model_select = mode == "model"
        self.auto = mode is True or self.model_select
        if (not self.writers or not self.writers <= policy.humans or type(self.ttl) != int
                or not 60 <= self.ttl <= 2592000 or not re.fullmatch("[a-z0-9_-]{1,40}", self.project)):
            raise ValueError("Invalid project memory settings")
        db.execute("""CREATE TABLE IF NOT EXISTS project_notes(
            project TEXT, post TEXT PRIMARY KEY, root TEXT, author TEXT, expires INTEGER)""")
        db.execute("CREATE TABLE IF NOT EXISTS note_scope(post TEXT PRIMARY KEY, binding TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS auto_topics(topic TEXT PRIMARY KEY, post TEXT UNIQUE)")
        db.execute("DELETE FROM project_notes WHERE project<>?", (self.project,))
        if not self.auto:
            db.execute("DELETE FROM project_notes WHERE post IN (SELECT post FROM auto_topics)")
        else:
            db.execute("""DELETE FROM project_notes WHERE post IN
                          (SELECT post FROM auto_topics WHERE (topic LIKE 'model:%') <> ?)""",
                       (self.model_select,))
        self.commit_notes()

    @staticmethod
    def static(thread, row):
        from permissions import allowed
        return allowed(thread.policy.rules, row["user_id"], row.get("root_id") or row["id"])

    def bind(self, thread):
        row = thread.post
        self.db.execute("INSERT INTO note_scope VALUES(?,?)", (row["id"], self.binding(thread, row)))

    def commit_notes(self):
        self.db.execute("DELETE FROM note_scope WHERE post NOT IN (SELECT post FROM project_notes)")
        self.db.execute("DELETE FROM auto_topics WHERE post NOT IN (SELECT post FROM project_notes)")
        self.db.commit()

    def candidate(self, thread, row):
        from recall import eligible_note
        if (not self.model_select or row.get("user_id") not in self.writers
                or not client_post(row) or not self.static(thread, row)):
            return None
        match = thread.policy.mention.fullmatch(row["message"].strip())
        if match and match[1].strip().isprintable() and eligible_note(match[1].strip()):
            return match[1].strip()

    @staticmethod
    def binding(thread, row):
        import hashlib
        from project_scope import audience, digest
        return "model:" + hashlib.sha256((digest(row)+audience(thread)).encode()).hexdigest()

    def read(self, thread):
        if not self.static(thread, thread.post):
            return []
        now = int(time.time())
        db = self.db
        db.execute("DELETE FROM project_notes WHERE expires<=?", (now,))
        self.commit_notes()
        notes = []
        for ident, root, author, expires in db.execute(
                "SELECT post,root,author,expires FROM project_notes ORDER BY rowid DESC").fetchall():
            binding = db.execute("SELECT binding FROM note_scope WHERE post=?", (ident,)).fetchone()
            if not binding:
                # Existing model-selected notes already carry a binding. Never infer
                # earlier audiences for manual or keyword notes from current membership.
                binding = db.execute("SELECT topic FROM auto_topics WHERE post=? AND topic LIKE 'model:%'",
                                     (ident,)).fetchone()
                if not binding:
                    continue
            valid = author in self.writers & thread.allowed
            if valid:
                try:
                    row = thread.mm.call("/posts/"+ident)
                    original = row if root == ident else thread.mm.call("/posts/"+root)
                    match = re.fullmatch("@"+re.escape(thread.policy.name)+r"[ \t]+!remember[ \t]+(.{1,320})",
                                         row.get("message", "").strip())
                    automatic = db.execute("SELECT topic FROM auto_topics WHERE post=?", (ident,)).fetchone()
                    text = self.extract(row, thread, automatic[0]) if automatic else (match[1] if match else None)
                    valid = (text and client_post(row) and row["id"] == ident and row["user_id"] == author
                             and self.static(thread, row) and binding[0] == self.binding(thread, row)
                             and row["channel_id"] == thread.policy.channel and (row.get("root_id") or ident) == root
                             and thread.valid_root(original, root) and not original.get("edit_at")
                             and row["create_at"]//1000 + self.ttl > now)
                except HTTPError as exc:
                    if exc.code not in (403, 404):
                        raise
                    valid = False
            if valid:
                thread.verify_identity(author)
                notes.append({"post": ident, "text": text, "expires": expires})
            else:
                db.execute("DELETE FROM project_notes WHERE post=?", (ident,))
                self.commit_notes()
        return notes

    def extract(self, row, thread, topic):
        from recall import fact
        if self.model_select:
            text = self.candidate(thread, row)
            if text and topic == self.binding(thread, row):
                return text
        elif self.auto:
            match = thread.policy.mention.fullmatch(row.get("message", "").strip())
            note = fact(match[1].strip()) if match else None
            if note and topic == note[0]:
                return note[1]

    def remember(self, question, thread, selected=None):
        from recall import fact
        row = thread.post
        if not self.auto or row["user_id"] not in self.writers or not client_post(row) or not self.static(thread, row):
            return
        if self.model_select:
            if selected != row["id"] or self.candidate(thread, row) != question:
                return
            topic = self.binding(thread, row)
        else:
            note = fact(question)
            if not note:
                return
            topic = note[0]
        self.db.execute("DELETE FROM auto_topics WHERE post NOT IN (SELECT post FROM project_notes)")
        self.db.execute("DELETE FROM project_notes WHERE post IN (SELECT post FROM auto_topics WHERE topic=?)",
                        (topic,))
        # Unbound legacy pointers are quarantined until expiry, not active notes.
        if self.db.execute("""SELECT count(*) FROM project_notes
                              WHERE post IN (SELECT post FROM note_scope)
                                 OR post IN (SELECT post FROM auto_topics WHERE topic LIKE 'model:%')""").fetchone()[0] < 10:
            self.db.execute("INSERT OR REPLACE INTO auto_topics VALUES(?,?)", (topic, row["id"]))
            self.bind(thread)
            self.db.execute("INSERT INTO project_notes VALUES(?,?,?,?,?)",
                            (self.project, row["id"], thread.root, row["user_id"],
                             row["create_at"]//1000 + self.ttl))
        self.commit_notes()

    def command(self, question, thread):
        row = thread.post
        from recall import management
        op = management(question)
        if not op and question.split()[0] != "!remember":
            return None
        if row["user_id"] not in self.writers or not client_post(row) or not self.static(thread, row):
            return "Memory operation unavailable."
        if op and op[0] == "reset":
            return "Use the thread reset command with an authorized human account."
        if op and op[0] == "forget" and not op[1]:
            self.db.execute("DELETE FROM project_notes")
            self.commit_notes()
            return "Project notes cleared."
        notes = self.read(thread)
        if op and op[0] == "forget":
            matches = [n for n in notes if n["post"] == op[1] or op[1].casefold() in n["text"].casefold()]
            if len(matches) != 1:
                return "Specify one existing note ID."
            self.db.execute("DELETE FROM project_notes WHERE post=?", (matches[0]["post"],))
            self.commit_notes()
            return "Project note removed."
        if op and op[0] == "list":
            return "Saved note posts: " + (", ".join(n["post"] for n in notes) or "none")
        if re.fullmatch(r"!remember[ \t]+.{1,320}", question) and len(notes) < 10:
            self.bind(thread)
            self.db.execute("INSERT INTO project_notes VALUES(?,?,?,?,?)",
                            (self.project, row["id"], thread.root, row["user_id"],
                             row["create_at"]//1000 + self.ttl))
            self.db.commit()
            return "Project note saved."
        return "Invalid memory command or ten-note limit reached."
