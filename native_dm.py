"""Dedicated offline native-tool DM bot. Never accepts project approvals."""
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

from bridge import ID, JSONClient, checked, endpoint, neutral
from owner_dm import OwnerDM, QUESTION_LIMIT
from transport import same_post, PollDelay
import portable


class NativeDM(OwnerDM):
    def __init__(self, cfg, mm, agent):
        if set(cfg) != {"bot_name", "owner_user_id", "dm_channel_id", "state_path",
                        "mattermost_url", "native_tools"}:
            raise ValueError("Use a dedicated native DM config")
        super().__init__(dict(cfg, sources={}), mm, agent)
        self.verify_owner()

    def verify_owner(self):
        self.check_dm()
        row = self.mm.call("/users/" + self.owner)
        if (row.get("id") != self.owner or row.get("delete_at")
                or row.get("is_bot", False) is not False or row.get("is_guest")
                or "system_user" not in row.get("roles", "").split()):
            raise ValueError("Owner must be an active full human member")

    def handle(self, post):
        if (post.get("channel_id") != self.channel or post.get("user_id") != self.owner
                or post.get("type") or post.get("root_id") or post.get("delete_at")
                or post.get("edit_at") or post.get("file_ids") or post.get("props")
                or (post.get("metadata") or {}).get("files")):
            return
        text = post.get("message")
        if not isinstance(text, str):
            return
        match = re.fullmatch(r"!tools[ \t]+(.+)", text, re.S)
        if not match or not 1 <= len(match[1].strip()) <= QUESTION_LIMIT:
            return
        ident = checked(ID, post["id"])
        if self.db.execute("SELECT 1 FROM seen WHERE post=?", (ident,)).fetchone():
            return
        self.verify_owner()
        current = self.mm.call("/posts/" + ident)
        if any(current.get(key) != post.get(key) for key in (
                "id", "user_id", "channel_id", "message", "create_at", "edit_at",
                "delete_at", "root_id", "type", "props", "file_ids")):
            return
        self.db.execute("INSERT INTO seen VALUES (?)", (ident,))
        self.db.commit()
        try:
            answer = self.backend.ask(match[1].strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            self.verify_owner()
            same_post(self.mm, post)
            self.post("Isolated tool turn failed. No automatic retry.", ident)
            return
        self.verify_owner()
        same_post(self.mm, post)
        self.post(neutral(answer, 1800), ident)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if sys.platform != "linux":
        raise ValueError("Native tools require isolated Linux")
    from isolated_agent import OfflineAgent
    os.umask(0o077)
    cfg = json.loads(portable.config_text(args.config))
    if cfg["native_tools"].get("offline_tools") is not True:
        raise ValueError("Explicit offline tool opt-in required")
    root = Path(cfg["native_tools"]["rootfs"]).resolve(strict=True)
    state = Path(cfg["state_path"])
    if not state.is_absolute() or state.suffix != ".native":
        raise ValueError("Use an absolute, dedicated .native state file")
    for path in (args.config, state.parent):
        info = path.lstat()
        if (path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077
                or path.resolve(strict=True).is_relative_to(root)):
            raise ValueError("Config and state must be private and outside the runtime")
    agent = OfflineAgent(cfg["native_tools"])
    mm = JSONClient(endpoint(cfg["mattermost_url"]), os.environ["NATIVE_DM_BOT_TOKEN"])
    bot = NativeDM(cfg, mm, agent)
    print("Offline tool DM ready. Tool output goes to the owner DM.", flush=True)
    if args.check:
        return
    delay = PollDelay()
    while True:
        success = False
        try:
            bot.poll()
            success = True
        except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
            print("Native DM iteration failed:", type(exc).__name__, file=sys.stderr)
        time.sleep(delay.next(success))


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
    except (ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print("Native tools unavailable:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
