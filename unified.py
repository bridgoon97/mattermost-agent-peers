"""One Mattermost identity with independently verified, concurrent routes."""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
import queue
import sqlite3
import subprocess
import sys
import threading

from bridge import Bridge, ID, NAME, JSONClient, checked, endpoint, make_backend
from dialog import Dialog
from transport import PollDelay
import portable
import permissions
import owner_files


def routes(cfg):
    if set(cfg) - {"mattermost_url", "mattermost_token_env", "bot_name", "backend",
                   "state_dir", "owner", "direct", "project"}:
        raise ValueError("Unexpected unified configuration")
    base = endpoint(cfg["mattermost_url"])
    folder = Path(cfg["state_dir"])
    if not folder.is_absolute() or ".." in folder.parts:
        raise ValueError("Private absolute state directory required")
    if not portable.WINDOWS:
        if folder.resolve(strict=True) != folder or folder.stat().st_mode & 0o077 or folder.stat().st_uid != os.getuid():
            raise ValueError("Expected private owned directory")
    common = dict(mattermost_url=base, bot_name=checked(NAME, cfg["bot_name"]),
                  mattermost_token_env=cfg["mattermost_token_env"])
    project = cfg.get("project")
    result = []
    channels, people, bots = set(), set(), {}
    if project is not None:
        if set(project) - {"channel_id", "human_ids", "peers", "reference_path",
                           "read_roots", "project_search", "project_files", "project_memory", "approval_requests", "runtime", "status_updates", "addressing", "temporary_read_roots", "allow_temporary_addressing", "auto_follow", "reference_catalog", "task_queue", "readonly_profile"}:
            raise ValueError("Unexpected project privilege")
        # New project with no explicit actor allowlist is owner-only. Existing explicit lists retain their meaning.
        project=dict(project)
        if "human_ids" not in project:
            project["human_ids"]=[checked(ID,cfg["owner"]["user_id"])]
            project["peers"]={}
            project.setdefault("addressing",{project["human_ids"][0]:"all"})
        channel = checked(ID, project["channel_id"])
        channels.add(channel)
        project = dict(project, **common, state_path=str(folder/("team-"+channel+".sqlite")))
        if "approval_requests" in project:
            project["approval_requests"] = dict(project["approval_requests"],
                                                queue_path=str(folder/("requests-"+channel+".sqlite")))
        roots=project.get("temporary_read_roots", {})
        dynamic_address=project.get("allow_temporary_addressing",False)
        if type(dynamic_address) is not bool or not isinstance(roots,dict) or "address" in roots:
            raise ValueError("Invalid temporary permissions")
        if (roots or dynamic_address or "addressing" in project):
            rules=permissions.addressing(project,project["human_ids"],project.get("peers",{}))
            project["permission_store"]=dict(path=str(folder/("permissions-"+channel+".sqlite")),
                owner=checked(ID,cfg["owner"]["user_id"]),channel=channel,bot_name=common["bot_name"],
                humans=sorted(project["human_ids"]),peers=project.get("peers",{}),rules=rules,
                aliases={**{a:permissions.root_digest(owner_files.Browser({a:v})) for a,v in roots.items()},**({"address":"enabled"} if dynamic_address else {})})
        result.append(("project", project, {"runtime": project.pop("runtime", {})}))
    for item in [cfg["owner"], *cfg.get("direct", [])]:
        role = "owner" if item is cfg["owner"] else item["kind"]
        if item is not cfg["owner"] and role not in ("human", "bot"):
            raise ValueError("Invalid DM role")
        allowed = {"user_id", "channel_id", "ttl_seconds", "automatic", "calls_per_hour",
                   "search", "files", "runtime", "budget", "read_roots", "status_updates", "addressing", "task_queue", "readonly_profile"}
        if role == "owner":
            allowed.update({"sources", "native_tools", "owner_harness", "reference_catalog"})
        else:
            allowed.add("kind")
            if role == "bot":
                allowed.add("username")
        if set(item) - allowed:
            raise ValueError("Invalid DM permissions")
        uid, channel = checked(ID, item["user_id"]), checked(ID, item["channel_id"])
        if channel in channels or uid in people:
            raise ValueError("One role per verified DM")
        channels.add(channel)
        people.add(uid)
        dm = dict(common, owner_user_id=uid, dm_channel_id=channel,
                  state_path=str(folder/("dm-"+channel+".sqlite")), sources=item.get("sources", {}))
        if role == "bot":
            name = checked(NAME, item["username"])
            if name in bots or name == common["bot_name"]:
                raise ValueError("Duplicate bot alias")
            bots[name] = dict(user_id=uid, channel_id=channel)
        if role == "owner" and project and "approval_requests" in project:
            req = project["approval_requests"]
            dm.update(project_channel_id=project["channel_id"], project_human_ids=project["human_ids"],
                      queue_path=req["queue_path"], approval_aliases=req["aliases"])
        if role=="owner" and project and "permission_store" in project:
            dm["permission_store"]=project["permission_store"]
        result.append((role, dm, item))
    if len(result) > 16:
        raise ValueError("Too many routes")
    if any("readonly_profile" in (cfg if role == "project" else opts) for role,cfg,opts in result):
        # Protect state and prevent implicit reuse of another route's file tree.
        seen = [folder]
        for role, route, opts in result:
            item = route if role == "project" else opts
            sdk = item.get("readonly_profile", {})
            if not isinstance(sdk, dict):
                raise ValueError("Expected restricted profile settings")
            if "pi_sdk" in sdk:
                runtime = sdk["pi_sdk"]
                if not isinstance(runtime, dict) or set(runtime) != {"node", "sdk"}:
                    raise ValueError("Expected pinned SDK and Node paths")
                seen.extend(Path(name) for name in runtime.values())
        for role, route, opts in result:
            item = route if role == "project" else opts
            roots = item.get("read_roots", {})
            paths = list(roots.values() if isinstance(roots, dict) else roots)
            paths.extend(item.get("temporary_read_roots", {}).values())
            for raw in paths:
                path = owner_files.path_of(raw)
                if any(path.is_relative_to(old) or old.is_relative_to(path) for old in seen):
                    raise ValueError("Restricted profiles require disjoint roots and state")
                seen.append(path)
    return result, bots


def runtimes(tasks, profile, state_dir):
    """Share model selection, never the actual API endpoint or writable Pi home."""
    ports, credentials, folders = set(), set(), [Path(state_dir).resolve(strict=True)]
    if profile["kind"] == "pi" and any(
            "readonly_profile" in (route if role == "project" else opts) for role, route, opts in tasks):
        raise ValueError("Restricted profiles require a verified tool-free backend, not Pi CLI")
    for _, cfg, options in tasks:
        settings = options.get("runtime", {})
        hermes = profile["kind"] == "hermes"
        if set(settings) - ({"url", "token_env"} if hermes else {"cwd", "agent_dir", "env_allowlist"}):
            raise ValueError("Only execution settings can override the shared profile")
        backend = {**profile, **settings}
        if hermes:
            parsed = urlsplit(endpoint(backend["url"], loopback=True))
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if port in ports:
                raise ValueError("Provide a separate loopback port per route")
            ports.add(port)
            names = [backend["token_env"]]
        elif backend["kind"] == "pi":
            names = backend.get("env_allowlist", [])
            if any(not name.endswith(("_KEY", "_TOKEN")) for name in names):
                raise ValueError("Only explicitly named model secrets may be passed to Pi")
            for key in ("cwd", "agent_dir"):
                path = Path(backend[key]).expanduser()
                if not path.is_absolute() or path.resolve(strict=True) != path:
                    raise ValueError("Pi runtime requires fixed absolute paths")
                if any(path.is_relative_to(other) or other.is_relative_to(path) for other in folders):
                    raise ValueError("Overlapping writable directories")
                folders.append(path)
        else:
            raise ValueError("Unknown model backend")
        if "owner_harness" in options:
            native = options["owner_harness"]
            parsed = urlsplit(endpoint(native["url"], loopback=True))
            if not parsed.port or parsed.port in ports or parsed.path:
                raise ValueError("Separate native worker port required")
            ports.add(parsed.port)
            names = [*names, native["token_env"]]
        for name in names:
            value = os.environ[name]
            if not value or value in credentials or value == os.environ[cfg["mattermost_token_env"]]:
                raise ValueError("Repeated model or bot credential")
            credentials.add(value)
        yield backend


def worker(route, profile, bots, ready, start, stop):
    role, cfg, options = route
    session = None
    try:
        mm = JSONClient(cfg["mattermost_url"], os.environ[cfg["mattermost_token_env"]])
        backend = make_backend(dict(cfg, backend=profile))
        if profile["kind"] == "pi":
            # Never inherit a personal home or another route's writable profile.
            home = backend.env["PI_CODING_AGENT_DIR"]
            backend.env["HOME"] = home
            backend.env["USERPROFILE"] = home
        session = (Bridge(cfg, mm, backend) if role == "project" else
                   Dialog(cfg, mm, backend, role, options, bots if role == "owner" else {}))
        ready.put(True)
        start.wait()
        delay = PollDelay()
        while not stop.is_set():
            success = False
            try:
                if session.browser:
                    session.browser.expire()
                session.poll()
                success = True
            except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError) as error:
                print(role, "poll failed", type(error).__name__, file=sys.stderr, flush=True)
            stop.wait(delay.next(success))
    except Exception as error:
        print(role, "worker failed", type(error).__name__, file=sys.stderr, flush=True)
        ready.put(False)
        stop.set()
    finally:
        if session is not None:
            if getattr(session, "browser", None):
                session.browser.expire(True)
            for browser in getattr(session,"temporary",{}).values(): browser.expire(True)
            if role == "project" and session.requests:
                session.requests.db.close()
            if role != "project" and session.queue is not None:
                session.queue.close()
            if getattr(session,"permissions",None):
                session.permissions.db.close()
            session.db.close()
            session.lock.close()


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not portable.WINDOWS:
        os.umask(0o077)
        if (args.config.is_symlink() or args.config.stat().st_uid != os.getuid()
                or args.config.stat().st_mode & 0o077):
            raise ValueError("Use a private configuration")
    cfg = json.loads(portable.config_text(args.config))
    tasks, bots = routes(cfg)
    profiles = list(runtimes(tasks, cfg["backend"], cfg["state_dir"]))
    if cfg["owner"].get("native_tools"):
        root = Path(cfg["owner"]["native_tools"]["rootfs"]).resolve(strict=True)
        if any(p.resolve().is_relative_to(root) for p in (args.config, Path(cfg["state_dir"]))):
            raise ValueError("Never mount application state inside an agent")
    start, stop, ready = threading.Event(), threading.Event(), queue.Queue()
    threads = []
    try:
        for task, profile in zip(tasks, profiles):
            thread = threading.Thread(target=worker, args=(task, profile, bots if task[0] == "owner" else {}, ready, start, stop))
            thread.start()
            threads.append(thread)
            if not ready.get(timeout=120):
                raise ValueError("Route validation failed")
        print(f"Ready: {len(tasks)} routes validated.", flush=True)
        if not args.check:
            start.set()
            stop.wait()
            raise RuntimeError("Worker stopped")
    finally:
        stop.set()
        start.set()
        for thread in threads:
            thread.join()


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print("Unified setup failed:", type(error).__name__, file=sys.stderr)
        sys.exit(1)
