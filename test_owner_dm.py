import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from approval import open_queue
from bridge import Bridge
from owner_dm import OwnerDM, Sources
from test_bridge import A, B, CHANNEL, HUMAN, OUTSIDE, QueueBackend, TestMattermost, channel_page

DM = "d" * 26
DM_BOT = "m" * 26


class Scenario:
    def __init__(self):
        self.mm = TestMattermost()
        self.messages = {}
        self.sent = []
        self.members = [HUMAN, DM_BOT]
        self.project_members = {HUMAN}

    def dm_post(self, actor, text, **kwargs):
        ident = "t" + str(len(self.messages) + 1).zfill(25)
        self.messages[ident] = {"id": ident, "channel_id": DM, "user_id": actor,
                                "message": text, "create_at": int(time.time() * 1000) + 2, **kwargs}

    def dm(self, path, body=None):
        if path == "/users/me":
            return {"id": DM_BOT, "username": "private-agent", "is_bot": True}
        if path == "/users/" + HUMAN:
            return dict(id=HUMAN, roles="system_user", is_bot=False)
        if path == "/channels/" + DM:
            return {"id": DM, "type": "D", "name": "__".join(sorted(self.members))}
        if path.startswith("/channels/" + DM + "/members?"):
            return [{"user_id": ident} for ident in self.members]
        if path.startswith("/channels/" + DM + "/posts?"):
            return channel_page(self.messages, DM, path)
        if path.startswith("/posts/"):
            return self.messages[path.split("/")[-1]]
        if path == "/posts":
            assert body["channel_id"] == DM
            self.sent.append(body["message"])
            return dict(id="s"+str(len(self.sent)).zfill(25), channel_id=DM, user_id=DM_BOT)
        raise AssertionError(path)

    def verify(self, path, body=None):
        if path.startswith("/channels/" + CHANNEL + "/members/"):
            ident = path.split("/")[-1]
            return {"user_id": ident, "channel_id": CHANNEL} if ident in self.project_members else {}
        return self.mm.turn(A).call(path, body)


class Fake:
    def __init__(self, fn):
        self.call = fn


class OwnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd() if os.name == "nt" else None)
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()
        if os.name == "nt":
            import winfiles
            self.folder /= "profile"
            winfiles.init(self.folder)

        self.fixture = self.folder / "safe.md"
        self.fixture.write_text("invented-private-fact-123")
        self.queue = self.folder / "requests.sqlite"
        self.scenario = Scenario()
        self.group_backend = QueueBackend({"answer": "Insufficient.", "request_source": "mix-notes"})
        self.dm_backend = QueueBackend({"answer": "private response"}, {"answer": "another private response"})
        self.project = Bridge({
            "bot_name": "hermes-peer", "channel_id": CHANNEL, "human_ids": [HUMAN],
            "peers": {B: "pi-peer"}, "state_path": str(self.folder / "project.sqlite"),
            "approval_requests": {"aliases": ["mix-notes"], "queue_path": str(self.queue)},
        }, self.scenario.mm.turn(A), self.group_backend)
        self.addCleanup(self.project.lock.close)
        self.addCleanup(self.project.db.close)
        self.addCleanup(self.project.requests.db.close)
        self.owner = OwnerDM({
            "bot_name": "private-agent", "dm_channel_id": DM, "owner_user_id": HUMAN,
            "project_channel_id": CHANNEL, "project_human_ids": [HUMAN],
            "queue_path": str(self.queue), "state_path": str(self.folder / "private.sqlite"),
            "sources": {"mix-notes": {"file": str(self.fixture)}},
            "approval_aliases": ["mix-notes"],
        }, Fake(self.scenario.dm), self.dm_backend, Fake(self.scenario.verify))
        self.addCleanup(self.owner.lock.close)
        self.addCleanup(self.owner.db.close)
        self.addCleanup(self.owner.queue.close)

    def group_post(self, message):
        return self.scenario.mm.post(HUMAN, message, create_at=int(time.time() * 1000) + 2)

    def setup_request(self, message="@hermes-peer !request mix-notes"):
        root = self.group_post(message)
        self.project.poll()
        self.owner.poll()
        db = open_queue(self.queue, True)
        try:
            row = db.execute("SELECT * FROM requests").fetchone()
        finally:
            db.close()
        self.assertEqual(row["root_id"], root["id"])
        self.assertIn(row["id"], self.scenario.sent[-1])
        return root, row["id"]

    def test_model_requests_owner_dm_then_one_time_approval_without_group_leak(self):
        root, grant = self.setup_request("@hermes-peer Could you verify the mixing method?")
        self.assertNotIn(self.fixture.name, self.group_backend.prompts[0])
        self.assertNotIn("invented-private", self.group_backend.prompts[0])
        self.assertEqual(self.dm_backend.prompts, [])
        self.scenario.dm_post(OUTSIDE, "!approve " + grant)
        self.owner.poll()
        self.assertEqual(self.dm_backend.prompts, [])
        self.scenario.dm_post(HUMAN, "!approve " + grant + " what does it say?")
        self.owner.poll()
        self.assertEqual(len(self.dm_backend.prompts), 1)
        self.assertIn("invented-private-fact-123", self.dm_backend.prompts[0])
        self.assertIn(root["id"], self.scenario.sent[-1])
        self.scenario.dm_post(HUMAN, "!approve " + grant)
        self.owner.poll()
        self.assertEqual(len(self.dm_backend.prompts), 1)
        self.assertIn("already been used", self.scenario.sent[-1])
        self.assertEqual(len(self.scenario.mm.published), 1)
        self.assertNotIn("private response", json.dumps(self.scenario.mm.published))

    def test_membership_and_original_thread_rechecked(self):
        root, grant = self.setup_request()
        root["channel_id"] = OUTSIDE
        self.scenario.dm_post(HUMAN, "!approve " + grant)
        self.owner.poll()
        self.assertEqual(self.dm_backend.prompts, [])
        self.assertIn("no source was read", self.scenario.sent[-1])

    def test_denial_then_approval_cannot_read(self):
        _, grant = self.setup_request()
        self.scenario.dm_post(HUMAN, "!deny " + grant)
        self.owner.poll()
        self.assertIn("Request denied", self.scenario.sent[-1])
        self.scenario.dm_post(HUMAN, "!approve " + grant)
        self.owner.poll()
        self.assertEqual(self.dm_backend.prompts, [])

    def test_approval_rejects_scope_changed_after_notice(self):
        _, grant = self.setup_request()
        alternate = self.group_post("another thread")
        self.project.requests.db.execute("UPDATE requests SET root_id=?, origin_post=? WHERE id=?",
                                         (alternate["id"], alternate["id"], grant))
        self.project.requests.db.commit()
        self.scenario.dm_post(HUMAN, "!approve " + grant)
        self.owner.poll()
        self.assertEqual(self.dm_backend.prompts, [])
        self.assertIn("No active, unchanged request", self.scenario.sent[-1])

    def test_scope_changed_during_verification(self):
        _, grant = self.setup_request()
        verify = self.owner.verify_project_scope

        def mutate(row):
            verify(row)
            self.project.requests.db.execute("UPDATE requests SET origin_post=?", (OUTSIDE,))
            self.project.requests.db.commit()

        self.owner.verify_project_scope = mutate
        self.scenario.dm_post(HUMAN, "!approve " + grant)
        self.owner.poll()
        self.assertEqual(self.dm_backend.prompts, [])
        self.assertIn("changed during verification", self.scenario.sent[-1])
        self.assertEqual(self.owner.db.execute("SELECT request FROM used").fetchone()[0], grant)

    def test_expired_approval(self):
        _, grant = self.setup_request()
        self.project.requests.db.execute("UPDATE requests SET expires=1")
        self.project.requests.db.commit()
        self.scenario.dm_post(HUMAN, "!approve " + grant)
        self.owner.poll()
        self.assertEqual(self.dm_backend.prompts, [])
        self.assertIn("No active, unchanged request", self.scenario.sent[-1])

    def test_direct_dm_has_no_project_context(self):
        self.scenario.dm_post(HUMAN, "!ask mix-notes what's the key point?")
        self.owner.poll()
        self.assertIn("invented-private-fact-123", self.dm_backend.prompts[0])
        self.assertIn("what's the key point?", self.dm_backend.prompts[0])
        self.assertEqual(self.scenario.mm.published, [])
        self.scenario.members.append(OUTSIDE)
        with self.assertRaises(ValueError):
            self.owner.poll()

    def test_plain_dm_requires_an_explicit_default_source(self):
        self.scenario.dm_post(HUMAN, "Can you summarize this?")
        self.owner.poll()
        self.assertEqual(self.dm_backend.prompts, [])
        # A config change requires a new process, which resets the startup cutoff.
        self.owner.default_source = "mix-notes"
        self.owner.started = next(iter(self.scenario.messages.values()))["create_at"] + 1
        self.scenario.dm_post(HUMAN, "Summarize this reference.")
        list(self.scenario.messages.values())[-1]["create_at"] = self.owner.started
        self.owner.poll()
        self.assertEqual(len(self.dm_backend.prompts), 1)
        self.assertIn("Summarize this reference.", self.dm_backend.prompts[0])

    def test_path_manifest_rejects_traversal_symlinks_and_hardlinks(self):
        with self.assertRaises(ValueError):
            Sources({"x": {"directory": str(self.folder), "files": ["../safe.md"]}})
        valid = Sources({"x": {"directory": str(self.folder), "files": ["safe.md"]}})
        self.assertIn("invented-private", valid.read("x")["safe.md"])
        link = self.folder / "redirect.md"
        if os.name != "nt":  # Windows privilege-dependent case reported separately
            link.symlink_to(self.fixture)
            with self.assertRaises(OSError):
                Sources({"x": {"file": str(link)}}).read("x")
        os.link(self.fixture, self.folder / "hard.md")
        with self.assertRaises(ValueError):
            valid.read("x")


if __name__ == "__main__":
    unittest.main()
