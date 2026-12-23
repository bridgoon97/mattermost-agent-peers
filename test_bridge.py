import json
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

from bridge import Bridge, Hermes, MAX_BOT_PER_THREAD, Policy, Pi, endpoint

A, B, HUMAN, OUTSIDE, CHANNEL = [c * 26 for c in "abhxc"]
CREDENTIAL = "not-a-real-credential"


def channel_page(posts, channel, path):
    from urllib.parse import parse_qs
    q = parse_qs(path.split("?", 1)[1])
    rows = sorted((p for p in posts.values() if p["channel_id"] == channel),
                  key=lambda p: (p["create_at"], p["id"]), reverse=True)
    if "before" in q:
        anchor = next(index for index,p in enumerate(rows) if p["id"] == q["before"][0])
        rows = rows[anchor+1:]
    rows = rows[:int(q.get("per_page", ["60"])[0])]
    return {"order": [p["id"] for p in rows], "posts": {p["id"]: p for p in rows}}


class TestMattermost:
    def __init__(self):
        self.posts = {}
        self.published = []
        self.edits = []
        self.who = {
            A: {"id": A, "username": "hermes-peer", "is_bot": True},
            B: {"id": B, "username": "pi-peer", "is_bot": True},
        }
        self.channel_type = "P"
        self.members = {A, B, HUMAN}

    def turn(self, actor):
        def call(path, body=None, *, method=None):
            if path == "/users/me":
                return self.who[actor]
            if path == "/users/"+HUMAN:
                return dict(id=HUMAN, is_bot=False)
            if path.startswith("/users/"):
                return self.who[path.split("/")[-1]]
            if path == "/channels/" + CHANNEL:
                return {"id": CHANNEL, "type": self.channel_type}
            if path.startswith("/channels/" + CHANNEL + "/posts?"):
                return channel_page(self.posts, CHANNEL, path)
            if path.startswith("/channels/" + CHANNEL + "/members?"):
                return [dict(channel_id=CHANNEL, user_id=i) for i in self.members]
            if path.endswith("/thread"):
                root=path.split("/")[2]
                return {"posts":{i:p for i,p in self.posts.items() if i==root or p.get("root_id")==root}}
            if "/thread?" in path:
                root = path.split("/")[2]
                from urllib.parse import parse_qs
                args = parse_qs(path.split("?")[1])
                cursor = int(args["fromCreateAt"][0]), args["fromPost"][0]
                items = sorted(((p["create_at"], i) for i,p in self.posts.items()
                                if p.get("root_id") == root and (p["create_at"], i) < cursor), reverse=True)
                return {"posts": {i: self.posts[i] for _,i in items[:int(args["perPage"][0])]}}
            if path.endswith("/patch"):
                assert method == "PUT"
                post = self.posts[path.split("/")[2]]
                assert post["user_id"] == actor
                self.edits.append((post["id"], body["message"]))
                post.update(message=body["message"], edit_at=1)
                return post
            if path.startswith("/posts/"):
                return self.posts[path.split("/")[-1]]
            if path == "/posts":
                self.published.append(self.post(actor, body["message"], body.get("root_id",""), body.get("props")))
                return self.published[-1]
            raise AssertionError(path)
        return type("MockMM", (), {"call": staticmethod(call)})()

    def post(self, author, message, root="", props=None, **extra):
        n = len(self.posts) + 1
        key = "p" + ("%025d" % n)
        post = {"id": key, "user_id": author, "channel_id": CHANNEL,
                "root_id": root, "create_at": 99999999 + n,
                "message": message, "props": props or {}}
        post.update(extra)
        self.posts[key] = post
        return post


class QueueBackend:
    def __init__(self, *items):
        self.items = iter(items)
        self.prompts = []

    def ask(self, query):
        self.prompts.append(query)
        return json.dumps(next(self.items))


class BridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path.cwd() if os.name == "nt" else None)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        if os.name == "nt":
            import winfiles
            self.folder /= "profile"
            winfiles.init(self.folder)

        self.mm = TestMattermost()

    def make(self, actor, backend):
        name = self.mm.who[actor]["username"]
        cfg = {"bot_name": name, "channel_id": CHANNEL, "human_ids": [HUMAN],
               "peers": {other: profile["username"] for other, profile in self.mm.who.items() if other != actor},
               "state_path": str(self.folder / (name + ".db"))}
        with patch("bridge.time.time", return_value=100000):
            bridge = Bridge(cfg, self.mm.turn(actor), backend)
        self.addCleanup(bridge.lock.close)
        self.addCleanup(bridge.db.close)
        return bridge

    def test_human_and_bots_both_directions_and_dedup(self):
        a = self.make(A, QueueBackend({"answer": "Need frame mode",
                                       "ask_peer": "pi-peer", "question": "Which mode?"}, {"answer": "Aligned."}))
        b = self.make(B, QueueBackend({"answer": "Measured 20 ms",
                                       "ask_peer": "hermes-peer", "question": "Does that match?"}, {"answer": "Pong"}))
        root = self.mm.post(HUMAN, "@hermes-peer Please ask the other agent")
        a.poll()
        b.poll()
        a.poll()
        for _ in range(3):
            a.poll()
            b.poll()
        self.assertEqual([p["user_id"] for p in self.mm.published], [A, B, A])
        self.assertTrue(all(p["root_id"] == root["id"] for p in self.mm.published))
        self.assertIn("Please ask the other agent", a.backend.prompts[-1])
        root2 = self.mm.post(HUMAN, "@pi-peer Ping")
        b.poll()
        self.assertEqual(self.mm.published[-1]["root_id"], root2["id"])
        self.assertNotIn("Which mode?", b.backend.prompts[-1])

    def test_unauthorized_inputs_and_no_cross_channels(self):
        agent = self.make(A, QueueBackend({"answer": "safe @channel"}))
        human = self.mm.post(HUMAN, "please ask someone")
        self.mm.post(OUTSIDE, "@hermes-peer shouldn't run")
        self.mm.post(HUMAN, "@hermes-peer shouldn't run", channel_id=OUTSIDE)
        self.mm.post(HUMAN, "quote @hermes-peer shouldn't run")
        self.mm.post(HUMAN, "@hermes-peer-extra shouldn't run")
        self.mm.post(HUMAN, "@hermes-peer shouldn't run", file_ids=["file"])
        self.mm.post(HUMAN, "@hermes-peer shouldn't run", props={"from_webhook": True})
        self.mm.post(B, "@hermes-peer unmarked", human["id"])
        self.mm.post(B, "@hermes-peer bot root", props={"peer_qa_v1": True})
        self.mm.post(HUMAN, "@hermes-peer old", create_at=1)
        agent.poll()
        self.assertEqual(agent.backend.prompts, [])
        root = self.mm.post(HUMAN, "@hermes-peer human")
        agent.poll()
        self.assertEqual(len(self.mm.published), 1)
        self.assertNotIn("@channel", self.mm.published[0]["message"])
        self.assertEqual(self.mm.published[0]["root_id"], root["id"])

    def test_bot_loop_halts(self):
        ask = lambda name: {"answer": "Based on the note", "ask_peer": name, "question": "Again?"}
        a = self.make(A, QueueBackend(*[ask("pi-peer")] * 10))
        b = self.make(B, QueueBackend(*[ask("hermes-peer")] * 10))
        self.mm.post(HUMAN, "@hermes-peer ask your peer")
        for _ in range(12):
            a.poll()
            b.poll()
        self.assertLessEqual(len(self.mm.published), MAX_BOT_PER_THREAD * 2 + 1)
        self.assertFalse(self.mm.published[-1]["props"]["peer_qa_v1"])

    def test_channel_must_remain_private(self):
        a = self.make(A, QueueBackend())
        self.mm.channel_type = "O"
        with self.assertRaises(ValueError):
            a.poll()

    def test_hermes_must_report_no_tools(self):
        cfg = {"url": "http://127.0.0.1:8642", "token_env": "PILOT_TEST_KEY"}
        with patch.dict(os.environ, {"PILOT_TEST_KEY": CREDENTIAL}):
            with patch("bridge.JSONClient.call", side_effect=[
                [{"enabled": False}], [{"enabled": False}],
                {"choices": [{"message": {"content": "ok"}}]},
            ]):
                agent = Hermes(cfg)
                self.assertEqual(agent.ask("question"), "ok")
            with patch("bridge.JSONClient.call", return_value=[{"enabled": True}]):
                with self.assertRaises(ValueError):
                    Hermes(cfg)

    def test_endpoint_rejects_remote_http_and_remote_hermes(self):
        with self.assertRaises(ValueError):
            endpoint("http://mattermost.example.invalid")
        with self.assertRaises(ValueError):
            endpoint("https://hermes.example.invalid", loopback=True)
        self.assertEqual(endpoint("https://mattermost.example.invalid/team/"),
                         "https://mattermost.example.invalid/team")

    def test_reject_reused_credentials(self):
        from bridge import make_backend
        cfg = dict(mattermost_token_env="MM", backend=dict(kind="hermes", token_env="MODEL"))
        with patch.dict(os.environ, MM="test", MODEL="test", VERIFY="test"):
            with self.assertRaises(ValueError):
                make_backend(cfg)
            with self.assertRaises(ValueError):
                make_backend(dict(cfg, project_verify_token_env="VERIFY"))

    def test_pi_child_waits_for_final_and_supports_old_cli(self):
        executable = self.folder / "fake-pi"
        executable.write_text("""#!/usr/bin/env python3
import json, sys
def send(**msg):
    print(json.dumps(msg), flush=True)
mode = sys.argv[sys.argv.index('--mode') + 1]
if mode == 'rpc':
    req = json.loads(sys.stdin.readline())
    send(type='response', id=req['id'], success=True)
else:
    assert sys.stdin.read() == 'question'
send(type='message_end', message={'role':'assistant','content':[{'type':'text','text':'premature'}]})
send(type='agent_end')
send(type='message_end', message={'role':'assistant','content':[{'type':'text','text':'done'}]})
if mode == 'rpc':
    send(type='agent_settled', aborted=False)
""")
        if os.name != "nt":
            executable.chmod(0o700)
        cfg = {"executable": str(executable), "provider": "pilot", "model": "pilot-1",
               "cwd": str(self.folder), "agent_dir": str(self.folder)}
        if os.name == "nt":
            import winfiles
            agent = self.folder / "agent"
            winfiles.init(agent)
            cfg["agent_dir"] = str(agent)
        for legacy in (True, False):
            if os.name == "nt":
                cfg["executable"] = str(Path(sys._base_executable).resolve())
            pi = Pi({**cfg, "legacy_json": legacy})
            if os.name == "nt":
                pi.argv.insert(1, str(executable))
            self.assertEqual(pi.ask("question"), "done")


if __name__ == "__main__":
    unittest.main()
