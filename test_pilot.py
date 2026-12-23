"""Loopback-only synthetic Mattermost and Hermes for both real CLI entry points."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.request import ProxyHandler, build_opener
from bridge import RejectRedirect

from test_bridge import A, CHANNEL, HUMAN
from test_owner_dm import DM, DM_BOT


WSL = "http://127.0.0.1:18765"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        token = self.headers.get("Authorization")
        owner = token in ("Bearer dm", "Bearer dm-model")
        channel = DM if owner else CHANNEL
        user = DM_BOT if owner else A
        name = "private-agent" if owner else "hermes-peer"
        message = "!ask notes synthetic?" if owner else "@hermes-peer synthetic?"
        if path == "/synthetic-status":
            result = {"polls": self.server.polls, "sent": self.server.sent}
        elif path == "/api/v4/users/"+HUMAN:
            result = dict(id=HUMAN, is_bot=False, roles="system_user")
        elif path in ("/api/v4/users/me", "/api/v4/users/"+user):
            result = dict(id=user, username=name, is_bot=True)
        elif path == "/api/v4/channels/" + channel:
            result = dict(id=channel, type="D" if owner else "P", name=HUMAN + "__" + user)
        elif path == "/api/v4/channels/" + DM + "/members":
            result = [{"user_id": i} for i in (HUMAN, DM_BOT)]
        elif path == "/api/v4/channels/" + CHANNEL + "/members":
            result = [dict(channel_id=CHANNEL, user_id=i) for i in (A, HUMAN)]
        elif path == "/api/v4/posts/" + "p"*26:
            result = self.server.current
        elif path == "/api/v4/channels/" + channel + "/posts":
            self.server.polls += 1
            result = {"order": ["p"*26], "posts": {"p"*26: dict(id="p"*26, user_id=HUMAN, channel_id=channel,
                                          create_at=int(time.time()*1000)+1, message=message)}}
            self.server.current = result["posts"]["p"*26]
        elif path == "/v1/toolsets":
            result = []
        elif path == "/v1/chat/completions":
            prompt = self.body["messages"][0]["content"]
            self.server.prompts.append((owner, prompt))
            reply = "DM-ONLY" if owner else json.dumps({"answer": "PUBLIC-ONLY"})
            result = {"choices": [{"message": {"content": reply}}]}
        elif path == "/api/v4/posts":
            self.server.sent.append(self.body)
            result = dict(id="s"+str(len(self.server.sent)).zfill(25), user_id=user,
                          channel_id=channel, root_id=self.body.get("root_id", ""))
        else:
            return self.send_error(404)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())
        if path == "/api/v4/posts":
            self.server.done.set()

    def do_POST(self):
        self.body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.do_GET()


class Pilot(unittest.TestCase):
    def test_cli(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd() if os.name == "nt" else None) as temp, \
                ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            base = "http://127.0.0.1:" + str(server.server_port)
            remote = os.environ.get("PILOT_WSL_FIXTURE") == "1"

            def status():
                if remote:
                    client = build_opener(ProxyHandler({}), RejectRedirect)
                    with client.open(WSL + "/synthetic-status", timeout=3) as res:
                        state = json.loads(res.read(8192))
                        return state["polls"], state["sent"]
                return server.polls, server.sent.copy()

            server.done = threading.Event()
            server.sent, server.prompts, server.polls = [], [], 0
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                self.assertEqual(status(), (0, []))
                for owner in (False, True):
                    kind = "dm" if owner else "project"
                    path = Path(temp) / kind
                    if os.name == "nt":
                        import winfiles
                        winfiles.init(path)
                    else:
                        path.mkdir(mode=0o700)
                    doc = path / "notes.md"
                    doc.write_text("PRIVATE-FIXTURE" if owner else "synthetic PUBLIC-FIXTURE")
                    cfg = dict(mattermost_url=(WSL if remote else base)+"/api/v4", mattermost_token_env="PILOT_MM",
                               backend=dict(kind="hermes", url=base, token_env="PILOT_MODEL"),
                               state_path=str(path/"state.db"))
                    if owner:
                        cfg.update(bot_name="private-agent", dm_channel_id=DM, owner_user_id=HUMAN,
                                   sources={"notes": {"file": str(doc)}})
                    else:
                        cfg.update(bot_name="hermes-peer", channel_id=CHANNEL, human_ids=[HUMAN],
                                   reference_path=str(doc), project_search={"file": str(doc)})
                    config = path / "config.json"
                    config.write_text(json.dumps(cfg))
                    args = [sys.executable, "-X", "utf8", "owner_dm.py" if owner else "bridge.py",
                            str(config)]
                    env = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH") if k in os.environ}
                    env.update(PILOT_MM=kind, PILOT_MODEL=kind+"-model")
                    before = status()
                    check = subprocess.run(args+["--check"], env=env, capture_output=True, timeout=12)
                    self.assertEqual(check.returncode, 0, check.stderr)
                    self.assertEqual(before, status())
                    server.done.clear()
                    with subprocess.Popen(args, env=env, stderr=subprocess.PIPE) as child:
                        try:
                            deadline = time.monotonic() + 10
                            while time.monotonic() < deadline:
                                _, sent = status()
                                if len(sent) > len(before[1]):
                                    break
                                time.sleep(.1)
                            ok = len(sent) == len(before[1]) + 1
                        finally:
                            child.terminate()
                            _, error = child.communicate(timeout=5)
                        self.assertTrue(ok, error)
                    self.assertEqual(sent[-1]["channel_id"], DM if owner else CHANNEL)
                    self.assertIn("DM-ONLY" if owner else "PUBLIC-ONLY", sent[-1]["message"])
                    self.assertEqual(server.prompts[-1][0], owner)
                    self.assertIn("PRIVATE-FIXTURE" if owner else "synthetic PUBLIC-FIXTURE", server.prompts[-1][1])
                self.assertIn("shared_excerpts", server.prompts[0][1])
                self.assertNotIn("shared_excerpts", server.prompts[1][1])
                self.assertNotIn("PRIVATE-FIXTURE", server.prompts[0][1])
                self.assertEqual(len(sent), 2)
            finally:
                server.shutdown()


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture"]:
        with ThreadingHTTPServer(("127.0.0.1", 18765), Handler) as fixture:
            fixture.done = threading.Event()
            fixture.sent, fixture.prompts, fixture.polls = [], [], 0
            print("Synthetic Mattermost on loopback 18765", flush=True)
            try:
                fixture.serve_forever()
            except KeyboardInterrupt:
                pass
    else:
        unittest.main()
