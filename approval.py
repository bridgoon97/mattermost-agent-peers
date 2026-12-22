"""Metadata-only project-to-owner approval queue.

The project process never sees the source mapping or any file contents.
"""
from pathlib import Path
import re
import sqlite3
import portable
import time
from uuid import uuid4

ALIAS = re.compile(r"[a-z][a-z0-9_-]{0,31}")
REQUEST_ID = re.compile(r"[a-f0-9]{24}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS requests(
    id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    root_id TEXT NOT NULL,
    origin_post TEXT NOT NULL,
    alias TEXT NOT NULL,
    created INTEGER NOT NULL,
    expires INTEGER NOT NULL,
    UNIQUE(channel_id, root_id, alias)
);
"""


def open_queue(path, readonly=False):
    path = Path(path).expanduser()
    if portable.WINDOWS:
        db = portable.winfiles.database(path, readonly)
    elif path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Expected a regular, non-symlink request queue")
    elif readonly:
        db = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    else:
        db = sqlite3.connect(path)
    if not readonly:
        db.executescript(SCHEMA)
    db.row_factory = sqlite3.Row
    return db


class RequestQueue:
    def __init__(self, cfg):
        self.aliases = set(cfg["aliases"])
        if not self.aliases or any(not isinstance(a, str) or not ALIAS.fullmatch(a) for a in self.aliases):
            raise ValueError("Invalid approval alias")
        self.ttl = cfg.get("ttl_seconds", 900)
        if type(self.ttl) is not int or not 60 <= self.ttl <= 3600:
            raise ValueError("Invalid approval expiry")
        self.db = open_queue(cfg["queue_path"])

    def request(self, channel, root, post, alias, *, now=None):
        if not isinstance(alias, str) or alias not in self.aliases:
            return False
        now = int(time.time()) if now is None else now
        # Keep persistent metadata small. Expired rows would otherwise accumulate.
        self.db.execute("DELETE FROM requests WHERE expires < ?", (now - 7 * 86400,))
        recent = self.db.execute("SELECT COUNT(*) FROM requests WHERE channel_id=? AND expires>?",
                                 (channel, now)).fetchone()[0]
        if recent >= 12:
            self.db.commit()
            return False
        done = self.db.execute(
            """INSERT OR IGNORE INTO requests(id,channel_id,root_id,origin_post,alias,created,expires)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (uuid4().hex[:24], channel, root, post, alias, now, now + self.ttl),
        ).rowcount
        self.db.commit()
        return bool(done)
