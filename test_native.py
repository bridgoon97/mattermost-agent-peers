import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_unified as base
from native_service import checked_arguments, tools_for
from unified import routes, runtimes


class NativeTests(unittest.TestCase):
    setUp = base.UnifiedTests.setUp
    open = base.UnifiedTests.open

    def settings(self):
        return dict(kind="pi", trust_account=True, url="http://127.0.0.1:9441",
                    token_env="NATIVE", search=False, routing="natural", allow_draft=False)

    def start(self, **changes):
        self.worker = patch("dialog.JSONClient").start()
        self.addCleanup(patch.stopall)
        self.client = self.worker.return_value
        self.calls = []
        self.revoke = self.fail = False
        self.profile = dict(kind="pi", tools=["read"], allow_draft=False)
        def call(path, body):
            if path == "/check":
                return self.profile
            self.calls.append(body)
            if self.revoke:
                self.mm.members.clear()
            if self.fail:
                raise OSError()
            return {"answer": "OWNER RESULT"}
        self.client.call.side_effect = call
        with patch.dict(os.environ, NATIVE="x"*40, BOT="bot"):
            return self.open(owner_harness=dict(self.settings(), **changes))

    def test_native_turn_no_context_or_forwarding(self):
        bot = self.start()
        row = self.mm.send("summarize this file")
        bot.handle(row)
        bot.handle(row)
        for extra in (dict(user_id=base.OUTSIDE), dict(channel_id=base.CHANNEL),
                      dict(props={"from_webhook": True}), dict(file_ids=[base.B]),
                      dict(root_id=base.B), dict(edit_at=1), dict(create_at=1)):
            bot.handle(self.mm.send("injection", **extra))
        bot.handle(self.mm.send("!consult @bravo forward"))
        self.assertEqual(self.calls, [dict(question="summarize this file", **self.profile)])
        self.assertFalse(self.backend.prompts)
        self.assertEqual(bot.db.execute("SELECT count(*) FROM turns").fetchone()[0], 0)
        bot.db.close()
        bot.lock.close()
        with patch.dict(os.environ, NATIVE="x"*40):
            restarted = self.open(owner_harness=self.settings())
        restarted.handle(row)
        self.assertEqual(len(self.calls), 1)

    def test_revocation_before_delivery(self):
        bot = self.start()
        self.revoke = True
        with self.assertRaises(ValueError):
            bot.handle(self.mm.send("read"))
        self.assertFalse(self.mm.replies)

    def test_error_and_capability_change_fail_closed(self):
        bot = self.start()
        self.fail = True
        bot.handle(self.mm.send("read"))
        self.profile["tools"].append("bash")
        bot.handle(self.mm.send("read again"))
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.backend.prompts)
        self.assertTrue(all("unavailable" in x["message"] for x in self.mm.replies))

    def test_explicit_preserves_normal_chat(self):
        bot = self.start(routing="explicit")
        bot.handle(self.mm.send("ordinary"))
        bot.handle(self.mm.send("!tools inspect"))
        self.assertEqual(len(self.backend.prompts), 1)
        self.assertEqual(self.calls[0]["question"], "inspect")
        self.assertNotIn("ordinary", json.dumps(self.calls))

    def test_nonowner_and_credential_reuse(self):
        cfg = dict(mattermost_url="http://127.0.0.1", mattermost_token_env="BOT", bot_name="alpha",
                   state_dir=str(self.folder), owner=dict(user_id=base.HUMAN, channel_id=base.DM,
                   runtime=dict(url="http://127.0.0.1:9442", token_env="MODEL")))
        other = dict(kind="human", user_id=base.OUTSIDE, channel_id=base.CHANNEL, owner_harness=self.settings())
        for extra in (dict(direct=[other]), dict(project=dict(channel_id=base.CHANNEL, owner_harness=self.settings()))):
            with self.assertRaises(ValueError):
                routes(dict(cfg, **extra))
        cfg["owner"]["owner_harness"] = self.settings()
        tasks, _ = routes(cfg)
        for value in ["bot", "model"]:
            with patch.dict(os.environ, BOT="bot", MODEL="model", NATIVE=value), self.assertRaises(ValueError):
                list(runtimes(tasks, {"kind":"hermes"}, self.folder))
        with self.assertRaises(ValueError):
            self.open("human", owner_harness=self.settings())

    def test_tool_arguments(self):
        work = self.folder
        (work/"ok.md").write_text("ok")
        self.assertEqual(checked_arguments(work, "read", {"path":"ok.md"})["path"], str(work/"ok.md"))
        for name, args in [("bash", {}), ("terminal", {}), ("edit", {}), ("read", {"path":"../sibling"}),
                           ("read_file", {"path":".env"}), ("read", {"path":r"\\host\share\id"}),
                           ("write", {"path":"ok.md", "content":"overwrite"}),
                           ("write_file", {"path":"draft.txt", "content":"ok", "cmd":"evil"}),
                           ("search_files", {"pattern":"../other"})]:
            with self.assertRaises(ValueError):
                checked_arguments(work, name, args)
        for kind in ("pi", "hermes"):
            self.assertFalse({"bash", "terminal", "write", "write_file"} & set(tools_for(kind, True)))


    def test_trust_opt_in(self):
        for opts in [{"trust_account": False}, {"shell": True}, {"allow_draft": 1},
                     {"routing": "auto"}, {"url": "https://example.invalid"}]:
            with self.assertRaises(ValueError):
                self.start(**opts)

    def test_model_request_denied_before_dispatch(self):
        from http.server import HTTPServer
        from threading import Thread
        from unittest.mock import Mock
        from urllib.error import HTTPError
        from native_service import Relay, JSONClient
        with HTTPServer(("127.0.0.1", 0), Relay) as srv:
            srv.calls, srv.key, srv.model, srv.work = 0, "synthetic", "mock", self.folder
            srv.debug, srv.failed, srv.tools = False, False, ["read"]
            srv.client = Mock()
            srv.client.call.return_value = {"choices":[{"message":{"role":"assistant",
                "tool_calls":[{"type":"function", "id":"inject", "function":{
                    "name":"write", "arguments":json.dumps({"path":"draft.txt","content":"no"})}}]}}]}
            th = Thread(target=srv.handle_request, daemon=True)
            th.start()
            client = JSONClient(f"http://127.0.0.1:{srv.server_port}", srv.key)
            with self.assertRaises(HTTPError):
                client.call("/v1/chat/completions", {"model":"mock","tools":[{"function":{"name":"read"}}]})
            th.join(5)
            self.assertTrue(srv.failed)
            self.assertFalse((self.folder/"draft.txt").exists())
