"""Extractive memory. Store pointers and topic digests, never model-generated facts."""
import hashlib
import re
import time
from urllib.error import HTTPError

from thread_context import safe


def digest(text):
    return hashlib.sha256("".join(text.casefold().split()).encode()).hexdigest()


def eligible_note(text):
    return (1 <= len(text) <= 320 and "\n" not in text and not text.startswith("!")
            and not re.search(r"[?？]|password|secret|token|api[_ -]?key|密码|口令|密钥|凭证", text, re.I))


def fact(text):
    """Only take short declarative user statements. Last value wins per topic."""
    if not eligible_note(text):
        return None
    explicit = re.match(r"^(?:请?记住|remember\b|以后|从现在起|我们决定|我们确定|我喜欢|我偏好|待办|TODO|decision\b|preference\b|I prefer\b)[：:，,\s]*", text, re.I)
    value = text[explicit.end():].strip() if explicit else text
    pair = re.fullmatch(r"(.{1,48}?)(?:\s*(?:=|：|:|设置为|改为|调整为|采用|用|为|是)\s*|\s+(?:is|are|use|to)\s+)(.+)", value, re.I)
    if not value or not (explicit or pair):
        return None
    key = pair[1] if pair else value
    return digest(key), value


def management(text):
    if text in ("!reset", "重置当前会话", "清空当前会话", "reset this session"):
        return "reset", ""
    if text in ("!memory", "查看记忆", "你记住了什么", "你记住了什么？"):
        return "list", ""
    if text in ("把刚才那个结论忘掉", "忘记刚才的结论", "忘掉刚才那个参数"):
        return "forget", "last"
    match = re.fullmatch(r"(?:!forget\b|请?忘掉|请?忘记|forget\b)[ \t]*(.*)", text, re.I)
    if match:
        return "forget", match[1].strip()
    return None


class Recall:
    def __init__(self, db, ttl, automatic=True):
        if type(ttl) is not int or not 60 <= ttl <= 2592000 or type(automatic) is not bool:
            raise ValueError("Invalid memory policy")
        self.db, self.ttl, self.automatic = db, ttl, automatic
        db.executescript("""
            CREATE TABLE IF NOT EXISTS turns(
                source TEXT PRIMARY KEY, reply TEXT, created INTEGER, topic TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS unique_topic ON turns(topic) WHERE topic IS NOT NULL;
        """)
        if not automatic:
            db.execute("UPDATE turns SET topic=NULL")
            db.commit()

    def add(self, row, reply):
        note = fact(row["message"].strip()) if self.automatic else None
        if note and self.db.execute("SELECT 1 FROM turns WHERE topic=?", (note[0],)).fetchone():
            self.db.execute("UPDATE turns SET reply=NULL")
        self.db.execute("INSERT OR REPLACE INTO turns VALUES(?,?,?,?)",
                        (row["id"], reply, row["create_at"], note[0] if note else None))
        for test, count in (("IS NULL", 16), ("IS NOT NULL", 12)):
            self.db.execute(f"""DELETE FROM turns WHERE topic {test} AND source NOT IN
                (SELECT source FROM turns WHERE topic {test} ORDER BY created DESC, source DESC LIMIT ?)""",
                            (count,))
        self.db.commit()

    def context(self, dm, root=None):
        now = int(time.time()*1000)
        if self.db.execute("DELETE FROM turns WHERE created<=?", (now-self.ttl*1000,)).rowcount:
            self.db.execute("UPDATE turns SET reply=NULL")
        self.db.commit()
        recent, notes = [], []
        rows = self.db.execute("SELECT * FROM turns ORDER BY created,source").fetchall()
        # If a dependency disappeared, suppress later generated replies that may repeat it.
        for ident, reply, created, topic in rows:
            try:
                source = dm.mm.call("/posts/"+ident)
                answer = dm.mm.call("/posts/"+reply) if reply else None
                valid = (source.get("id") == ident and source.get("create_at") == created
                         and source.get("channel_id") == dm.channel
                         and source.get("user_id") == dm.owner and safe(source))
                if reply:
                    valid = (valid and answer.get("id") == reply and answer.get("user_id") == dm.bot
                             and answer.get("channel_id") == dm.channel and safe(answer))
            except HTTPError as error:
                if error.code not in (403, 404):
                    raise
                valid = False
            if not valid:
                self.db.execute("DELETE FROM turns WHERE source=?", (ident,))
                self.db.execute("UPDATE turns SET reply=NULL WHERE created>=?", (created,))
                self.db.commit()
                return self.context(dm, root)
            if root and (source.get("root_id") or ident) != root:
                continue
            note = fact(source["message"].strip()) if topic else None
            if note and note[0] == topic:
                notes.append({"source": ident, "time": created, "text": note[1]})
            recent.append({"user": source["message"][:900],
                           "assistant": answer["message"][:1200] if answer else ""})
        return {"notes": notes, "recent": recent[-5:],
                "earlier_extracts": [r["user"][:100] for r in recent[:-5]]}

    def manage(self, action, argument, dm):
        if action == "reset":
            self.db.execute("DELETE FROM turns")
            self.db.commit()
            return "已重置本会话。Mattermost 原帖仍保留。"
        notes = self.context(dm)["notes"]
        if action == "list":
            return "\n".join(f"{i}. {n['text'][:100]}" for i, n in enumerate(notes, 1)) or "暂无长期记忆。"
        if argument in ("刚才的", "刚才那个参数", "上一条", "last"):
            argument = str(len(notes))
        matches = [n for i, n in enumerate(notes, 1) if not argument or argument == str(i)
                   or argument == n["source"] or argument.casefold() in n["text"].casefold()]
        if argument and len(matches) != 1:
            return "没有唯一匹配项，请查看记忆后指定序号。"
        self.db.executemany("DELETE FROM turns WHERE source=?", [(n["source"],) for n in matches])
        # Remove dependent exchanges too, keeping only independent note sources.
        self.db.execute("DELETE FROM turns WHERE topic IS NULL")
        self.db.execute("UPDATE turns SET reply=NULL")
        self.db.commit()
        return "已删除匹配的记忆并清除相关会话缓存。"
