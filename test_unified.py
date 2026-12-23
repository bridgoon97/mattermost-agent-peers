import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from dialog import Dialog, INSTRUCTIONS
from recall import fact
from unified import routes
from test_bridge import A, B, CHANNEL, HUMAN, OUTSIDE, QueueBackend
from test_owner_dm import DM


class Pair:
    def __init__(self, person=HUMAN):
        self.person = person
        self.rows, self.replies = {}, []
        self.members = [person, A]

    def send(self, text, **kw):
        row = dict(id=str(len(self.rows)+1).zfill(26), create_at=int(time.time()*1000),
                   channel_id=DM, user_id=self.person, message=text, props={})
        row.update(kw)
        self.rows[row["id"]] = row
        return row

    def call(self, path, body=None):
        if path == "/users/me":
            return dict(id=A, username="alpha", is_bot=True)
        if path == "/users/"+self.person:
            return dict(id=self.person, username="bravo", is_bot=self.person == B, roles="system_user")
        if path == "/channels/"+DM:
            return dict(id=DM, type="D", name="__".join(sorted([A, self.person])))
        if path.startswith("/channels/"+DM+"/members"):
            return [dict(channel_id=DM, user_id=i) for i in self.members]
        if path.startswith("/posts/"):
            return self.rows[path.split("/")[-1]]
        if path == "/posts":
            self.replies.append(body)
            return self.send(body["message"], user_id=A, props=body.get("props", {}), root_id=body.get("root_id", ""))
        raise AssertionError(path)


class UnifiedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path.cwd() if os.name == "nt" else None)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)/"private"
        if os.name == "nt":
            import winfiles
            winfiles.init(self.folder)
        else:
            self.folder.mkdir(mode=0o700)
        self.mm = Pair()
        self.backend = QueueBackend(*[{"answer": "ok"} for _ in range(40)])

    def open(self, role="owner", **opts):
        cfg = dict(bot_name="alpha", mattermost_url="http://127.0.0.1", mattermost_token_env="BOT",
                   owner_user_id=self.mm.person, dm_channel_id=DM, sources={},
                   state_path=str(self.folder/"dm.db"))
        bot = Dialog(cfg, self.mm, self.backend, role, opts)
        self.addCleanup(bot.lock.close)
        self.addCleanup(bot.db.close)
        return bot

    def context(self):
        return json.loads(self.backend.prompts[-1][len(INSTRUCTIONS):])["context"]

    def test_restart_delete_and_reset(self):
        bot = self.open()
        first = self.mm.send("unit = mm")
        bot.handle(first)
        bot.db.close()
        bot.lock.close()
        bot = self.open()
        bot.handle(first)
        bot.handle(self.mm.send("what unit?"))
        self.assertEqual(len(self.backend.prompts), 2)
        self.assertEqual(self.context()["notes"][0]["text"], "unit = mm")
        first["delete_at"] = 1
        bot.handle(self.mm.send("what now?"))
        self.assertNotIn("unit = mm", self.backend.prompts[-1])
        bot.handle(self.mm.send("!reset"))
        bot.handle(self.mm.send("again"))
        self.assertFalse(self.context()["recent"])

    def test_update_forget_expiry_and_compaction(self):
        bot = self.open(ttl_seconds=60)
        for text in ("unit = mm", "unit = cm", "decision: new threshold"):
            bot.handle(self.mm.send(text))
        for i in range(8):
            bot.handle(self.mm.send("turn "+str(i)))
        self.assertNotIn("unit = mm", self.backend.prompts[-1])
        self.assertIn("unit = cm", self.backend.prompts[-1])
        self.assertTrue(self.context()["earlier_extracts"])
        self.assertEqual(len(self.context()["recent"]), 5)
        bot.handle(self.mm.send("忘记unit"))
        bot.handle(self.mm.send("test"))
        self.assertNotIn("unit = cm", self.backend.prompts[-1])
        self.assertIn("new threshold", self.backend.prompts[-1])
        with patch("recall.time.time", return_value=time.time()+61):
            bot.handle(self.mm.send("expired"))
        self.assertFalse(self.context()["notes"])
        self.assertFalse(self.context()["recent"])

    def test_human_cannot_escalate(self):
        bot = self.open("human")
        for text in ("!approve "+"a"*24, "!ask personal", "!tools execute", "!consult @bravo hi",
                     "!share report"):
            bot.handle(self.mm.send(text))
        bot.handle(self.mm.send("wrong author", user_id=OUTSIDE))
        bot.handle(self.mm.send("wrong channel", channel_id=CHANNEL))
        bot.handle(self.mm.send("injected", props={"from_webhook": True}))
        self.assertFalse(self.backend.prompts)
        self.assertFalse(self.mm.replies)
        self.mm.members.append(B)
        with self.assertRaises(ValueError):
            bot.handle(self.mm.send("changed"))

    def test_peer_consultation_with_modest_clock_skew(self):
        self.mm = Pair(B)
        bot = self.open("bot", username="bravo")
        post = self.mm.send("synthetic question", props={"dialog_step": 0},
                            create_at=int(time.time()*1000)+500)
        bot.handle(post)
        self.assertEqual(len(self.backend.prompts), 1)
        self.assertTrue(self.mm.replies[-1]["props"]["dialog_done"])

    def test_consultations_use_independent_threads(self):
        self.mm = Pair(B)
        bot = self.open("bot", username="bravo")
        bot.handle(self.mm.send("unit = FIRST_ONLY", props={"dialog_step": 0}))
        bot.handle(self.mm.send("second question", props={"dialog_step": 0}))
        self.assertNotIn("FIRST_ONLY", self.backend.prompts[-1])

    def test_bot_requires_protocol_deduplicates_and_caps(self):
        self.mm = Pair(B)
        bot = self.open("bot", username="bravo", calls_per_hour=1)
        bot.handle(self.mm.send("unmarked"))
        bot.handle(self.mm.send("too late", props={"dialog_step": 0}, create_at=1))
        bot.handle(self.mm.send("invalid", props={"dialog_step": 3}))
        self.assertFalse(self.backend.prompts)
        bot.handle(self.mm.send("size?", props={"dialog_step": 0}))
        self.assertTrue(self.mm.replies[-1]["props"]["dialog_done"])
        for q in ("size?", "new"):
            with self.assertRaises(ValueError):
                bot.handle(self.mm.send(q, props={"dialog_step": 0}))
        self.assertEqual(len(self.backend.prompts), 1)

    def test_ambiguous_config(self):
        cfg = dict(mattermost_url="http://127.0.0.1", mattermost_token_env="TEST", bot_name="alpha",
                   state_dir=str(self.folder), owner=dict(user_id=HUMAN, channel_id=DM))
        for extra in (dict(kind="human", user_id=HUMAN, channel_id=CHANNEL),
                      dict(kind="human", user_id=OUTSIDE, channel_id=DM),
                      dict(kind="bot", user_id=B, channel_id=CHANNEL, username="bravo", sources={})):
            with self.assertRaises(ValueError):
                routes(dict(cfg, direct=[extra]))

    def test_fact_selection(self):
        self.assertIsNone(fact("token = do-not-retain"))
        self.assertIsNone(fact("which value is correct?"))
        self.assertEqual(fact("窗口采用20ms")[0], fact("窗口改为30ms")[0])
        self.assertEqual(fact("请记住单位是毫米")[1], "单位是毫米")


    def test_runtime_separation(self):
        from unified import runtimes
        def task(port, name):
            return "human", {"mattermost_token_env": "BOT"}, {
                "runtime": {"url": f"http://127.0.0.1:{port}", "token_env": name}}
        with patch.dict(os.environ, BOT="bot", KEY1="one", KEY2="two", DUP="one"):
            for port, name in ((8900, "KEY2"), (8901, "DUP"), (8901, "BOT")):
                with self.assertRaises(ValueError):
                    list(runtimes([task(8900, "KEY1"), task(port, name)], {"kind": "hermes"}, self.folder))
            self.assertEqual(len(list(runtimes([task(8900, "KEY1"), task(8901, "KEY2")],
                                               {"kind": "hermes"}, self.folder))), 2)

    def test_edited_source_and_membership_revoke(self):
        bot = self.open()
        source = self.mm.send("unit = mm")
        bot.handle(source)
        source["edit_at"] = 1
        bot.handle(self.mm.send("review"))
        self.assertFalse(self.context()["notes"])
        bot.handle(self.mm.send("unit = cm"))
        self.mm.members.append(B)
        with self.assertRaises(ValueError):
            bot.check_dm()
        self.assertEqual(bot.db.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 0)

    def test_deny_old_relay_and_filename_grants(self):
        bot = self.open("human")
        bot.handle(self.mm.send("untrusted", file_ids=[OUTSIDE]))
        bot.handle(self.mm.send("edited", edit_at=2))
        bot.handle(self.mm.send("!tools do not run"))
        self.assertFalse(self.backend.prompts)

    def test_no_inference_without_approved_native_environment(self):
        if os.name == "nt":
            with self.assertRaises(ValueError):
                self.open(native_tools={"offline_tools": True})
        with self.assertRaises(ValueError):
            self.open("human", native_tools={"offline_tools": True})

    def test_cost_reservation_and_input_budget(self):
        bot = self.open(budget={"reserve_per_call": 3, "hourly_units": 5})
        bot.handle(self.mm.send("first"))
        with self.assertRaises(ValueError):
            bot.handle(self.mm.send("second"))
        self.assertEqual(len(self.backend.prompts), 1)

    def test_response_not_released_to_changed_audience(self):
        bot = self.open()
        def revoke(_):
            self.mm.members.append(OUTSIDE)
            return "private"
        self.backend.ask = revoke
        with self.assertRaises(ValueError):
            bot.handle(self.mm.send("ask"))
        self.assertFalse(self.mm.replies)
