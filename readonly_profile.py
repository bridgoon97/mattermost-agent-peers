"""Optional route-local data skills and a disposable, offline Pi SDK reader."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time

from owner_files import BLOCK, LIMIT, decode, inspect, walk


class PiReader:
    """Only trusted runtime code is mounted. No user roots, model or profile."""
    def __init__(self, config):
        if (sys.platform != "linux" or platform.machine() != "x86_64"
                or os.getuid() == 0 or os.getuid() != os.geteuid()
                or not isinstance(config, dict) or set(config) != {"sdk", "node"}):
            raise ValueError("Unsupported isolated Pi runtime")
        if not all(isinstance(value, str) for value in config.values()):
            raise ValueError("Invalid runtime paths")
        self.sdk, self.node = Path(config["sdk"]), Path(config["node"])
        if self.node.name != "node" or not self.node.is_file() or not self.sdk.is_dir():
            raise ValueError("Expected standalone Node and Pi SDK")
        for path in (self.sdk, self.node, self.sdk/"dist", self.sdk/"node_modules",
                     self.sdk/"package.json"):
            if not path.is_absolute() or path.resolve(strict=True) != path or path.stat().st_mode & 0o022:
                raise ValueError("Expected fixed trusted runtime paths")
        pkg = json.loads((self.sdk/"package.json").read_text(encoding="utf-8"))
        if (pkg["name"], pkg["version"]) != ("@earendil-works/pi-coding-agent", "0.84.2"):
            raise ValueError("Unvalidated Pi SDK")
        self.run("alpha\nbeta", 2, 1, "beta")

    def run(self, text, first, count, expected):
        from isolated_agent import filter_file
        args = ["/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns",
                "--die-with-parent", "--new-session", "--clearenv", "--setenv", "HOME", "/empty",
                "--cap-drop", "ALL", "--ro-bind", str(self.node), "/node",
                "--ro-bind", str(Path(__file__).with_name("pi_read.mjs")), "/read.mjs"]
        for part in ("dist", "node_modules", "package.json"):
            args += ["--ro-bind", str(self.sdk/part), "/sdk/"+part]
        libs = ["/lib64/ld-linux-x86-64.so.2"]
        libs.extend("/lib/x86_64-linux-gnu/"+name for name in
                    ("libdl.so.2", "libstdc++.so.6", "libm.so.6", "libgcc_s.so.1", "libpthread.so.0", "libc.so.6"))
        for lib in libs:
            args += ["--ro-bind", lib, lib]
        payload = json.dumps(dict(text=text, first=first, count=count), ensure_ascii=False).encode()
        try:
            with tempfile.TemporaryFile() as policy:
                filter_file(policy)
                args += ["--remount-ro", "/", "--seccomp", str(policy.fileno()), "--", "/node",
                         "--max-old-space-size=128", "--permission", "--allow-fs-read=/sdk",
                         "--allow-fs-read=/read.mjs", "/read.mjs"]
                proc = subprocess.run(args, env={}, input=payload, pass_fds=(policy.fileno(),),
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=True)
                result = json.loads(proc.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise ValueError("Isolated Pi read failed") from exc
        remaining = text.count("\n")+2-first-count
        suffix = f"\n\n[{remaining} more lines in file. Use offset={first+count} to continue.]" if remaining > 0 else ""
        if result != expected+suffix:
            raise ValueError("Unexpected Pi result")
        return result[:len(expected)]


class Profile:
    def __init__(self, browser, cfg):
        if (not browser or not browser.aliases or not isinstance(cfg, dict)
                or set(cfg)-{"mode", "skills", "pi_sdk"} or cfg.get("mode") != "read_only"):
            raise ValueError("Restricted profile requires aliased read_roots")
        self.browser = browser
        self.skills = cfg.get("skills", {})
        if not isinstance(self.skills, dict) or len(self.skills) > 16:
            raise ValueError("Invalid skill allowlist")
        self.catalog = {}
        for name, spec in self.skills.items():
            if (not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,30}", name) or not isinstance(spec, dict)
                    or set(spec) != {"path","description","sha256"}
                    or not isinstance(spec["description"], str) or not spec["description"].isprintable()
                    or not 1 <= len(spec["description"]) <= 160 or BLOCK.search(spec["description"])
                    or any(ch in spec["description"] for ch in "/\\:@")
                    or not isinstance(spec["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", spec["sha256"])):
                raise ValueError("Invalid approved skill")
            self.catalog[name] = spec["description"]
            self.load(name)
        self.reader = PiReader(cfg["pi_sdk"]) if "pi_sdk" in cfg else None
        if self.reader and any(root.is_relative_to(self.reader.sdk) or self.reader.sdk.is_relative_to(root)
                               or self.reader.node.is_relative_to(root) for root in browser.roots):
            raise ValueError("Runtime cannot share a data root")
        self.used = set()
        self.versions = {}

    def load(self, name):
        if not isinstance(name, str) or name not in self.skills:
            raise ValueError("Unapproved skill")
        spec = self.skills[name]
        root, path = self.browser.locate(spec["path"], model=True)
        if path.suffix.lower() != ".md":
            raise ValueError("Only Markdown data skills")
        with walk(path.parent, root, self.browser.roots[root]) as (parent, _):
            raw = inspect(parent, path, True, LIMIT)
        if hashlib.sha256(raw).hexdigest() != spec["sha256"]:
            raise ValueError("Approved skill changed")
        return decode(raw)

    def verify(self):
        for name in self.used:
            self.load(name)
        self.browser.check_references(self.versions)
        for root, key in self.browser.roots.items():
            with walk(root, root, key):
                pass

    def reset(self):
        self.used.clear()
        self.versions.clear()


def attach(browser, cfg, db):
    browser.profile = Profile(browser, cfg)
    db.execute("""CREATE TABLE IF NOT EXISTS readonly_audit(
        event TEXT PRIMARY KEY, actor TEXT, root TEXT, stamp INTEGER, engine TEXT,
        files INTEGER, skills INTEGER, state TEXT)""")
    db.commit()


@contextmanager
def turn(browser, db, post):
    profile = browser.profile
    if not profile:
        yield
        return
    profile.reset()
    event = post["id"]
    db.execute("DELETE FROM readonly_audit WHERE stamp<? OR rowid NOT IN (SELECT rowid FROM readonly_audit ORDER BY rowid DESC LIMIT 1999)",
               (int(time.time())-30*86400,))
    db.execute("INSERT INTO readonly_audit VALUES(?,?,?,?,?,0,0,'started')",
               (event, post["user_id"], post.get("root_id") or event, int(time.time()),
                "pi_sdk" if profile.reader else "bridge"))
    db.commit()
    state = "interrupted"
    try:
        yield
        state = "finished"
    finally:
        db.execute("UPDATE readonly_audit SET files=?, skills=?, state=? WHERE event=?",
                   (len(profile.versions), len(profile.used), state, event))
        db.commit()
        profile.reset()
