"""Synthetic cursor, receipt and route-authorization regression cases."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from transport import read_window, Receipts, PollDelay
from test_bridge import A, B, CHANNEL, HUMAN, OUTSIDE, QueueBackend, TestMattermost, channel_page
import test_owner_dm as owner_tests


class CursorTests(unittest.TestCase):
    def setUp(self):
        self.mm = TestMattermost()
        self.now = int(time.time()*1000)
        self.started = self.now-1000

    def burst(self, count):
        return [self.mm.post(HUMAN, "synthetic", create_at=self.now-500+(i//3)) for i in range(count)]

    def test_burst_crosses_pages_with_same_timestamps_and_startup_cutoff(self):
        old = self.mm.post(HUMAN, "@hermes-peer old", create_at=self.started-1)
        rows = self.burst(145)
        got = read_window(self.mm.turn(A), CHANNEL, self.started, self.started)
        self.assertEqual({p["id"] for p in got}, {p["id"] for p in rows})
        self.assertNotIn(old, got)
        self.assertEqual(got, sorted(got, key=lambda p:(p["create_at"],p["id"])))

    def test_incomplete_or_corrupt_pages_do_not_advance(self):
        self.burst(90)
        backend = QueueBackend()
        with tempfile.TemporaryDirectory(dir=Path.cwd() if os.name=="nt" else None) as tmp:
            folder = Path(tmp)/"state"
            if os.name == "nt":
                import winfiles
                winfiles.init(folder)
            else:
                folder.mkdir(mode=0o700)
            from bridge import Bridge
            with patch("bridge.time.time", return_value=self.started/1000):
                bot = Bridge(dict(bot_name="hermes-peer",channel_id=CHANNEL,human_ids=[HUMAN],
                                  peers={B:"pi-peer"},state_path=str(folder/"state.db")),
                             self.mm.turn(A), backend)
            try:
                with patch("transport.MAX_PAGES",1), self.assertRaises(ValueError):
                    bot.poll()
                self.assertEqual(bot.since, self.started)
                self.assertFalse(backend.prompts)
                bot.poll()
                self.assertGreater(bot.since, self.started)
            finally:
                bot.db.close()
                bot.lock.close()

    def test_foreign_future_and_duplicate_page_rejected(self):
        row = self.mm.post(HUMAN, "question", create_at=self.now)
        class Mock:
            def call(_, path):
                return {"order":[row["id"]],"posts":{row["id"]:row}}
        for updates in ({"channel_id":OUTSIDE},{"create_at":self.now+1000000},{"id":"invalid"}):
            original = row.copy()
            row.update(updates)
            with self.assertRaises(ValueError):
                read_window(Mock(), CHANNEL, self.started, self.started)
            row.clear()
            row.update(original)
        with patch("transport.PAGE",1), self.assertRaises(ValueError):
            read_window(Mock(), CHANNEL, self.started, self.started)

    def test_inert_incidental_thread_rows(self):
        row = self.mm.post(HUMAN, "hello", create_at=self.now)
        class Mock:
            def call(_, path):
                return {"order":[row["id"]],"posts":{row["id"]:row,OUTSIDE:{"id":OUTSIDE,"channel_id":OUTSIDE}}}
        self.assertEqual(read_window(Mock(),CHANNEL,self.started,self.started),[row])


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd() if os.name=="nt" else None)
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"receipts.db"
        self.mm=TestMattermost()
        self.seed=self.mm.post(HUMAN,"synthetic source")
        self.body=dict(channel_id=CHANNEL,root_id=self.seed["id"],message="BODY_NOT_STORED",props={})

    def test_ambiguous_post_never_retried_after_restart(self):
        original=self.mm.turn(A)
        class Broken:
            def call(_, path, body):
                original.call(path, body)
                raise TimeoutError("synthetic lost acknowledgement")
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(TimeoutError):
                Receipts(db,A).send(Broken(),self.seed["id"],"reply",self.body)
            self.assertEqual(db.execute("SELECT posted_id,confirmed FROM delivery_receipts").fetchone(),(None,None))
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(ValueError):
                Receipts(db,A).send(original,self.seed["id"],"reply",self.body)
            self.assertEqual(len(self.mm.published),1)
        self.assertNotIn(b"BODY_NOT_STORED",self.path.read_bytes())

    def test_receipt_confirms_only_exact_route_and_new_id(self):
        with closing(sqlite3.connect(self.path)) as db:
            ledger=Receipts(db,A)
            result=ledger.send(self.mm.turn(A),self.seed["id"],"reply",self.body)
            self.assertEqual(db.execute("SELECT event,channel,root,posted_id FROM delivery_receipts").fetchone(),
                             (self.seed["id"],CHANNEL,self.seed["id"],result["id"]))
            seed2=self.mm.post(HUMAN,"another")
            class Wrong:
                def call(_,path,body):
                    return dict(id=OUTSIDE,channel_id=OUTSIDE,root_id=seed2["id"],user_id=A)
            with self.assertRaises(ValueError):
                ledger.send(Wrong(),seed2["id"],"reply",dict(self.body,root_id=seed2["id"]))
            self.assertEqual(db.execute("SELECT posted_id FROM delivery_receipts WHERE event=?",
                                        (seed2["id"],)).fetchone(),(None,))

    def test_local_backoff_bounded_and_reset(self):
        delay=PollDelay()
        self.assertEqual([delay.next(False) for _ in range(6)],[6,12,24,30,30,30])
        self.assertEqual(delay.next(True),3)


class ProjectAuthorizationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path.cwd() if os.name=="nt" else None)
        self.addCleanup(tmp.cleanup)
        folder=Path(tmp.name)/"state"
        if os.name=="nt":
            import winfiles
            winfiles.init(folder)
        else:
            folder.mkdir(mode=0o700)
        from bridge import Bridge
        self.mm=TestMattermost()
        self.backend=QueueBackend({"answer":"synthetic private output","ask_peer":"pi-peer","question":"detail?"})
        self.bot=Bridge(dict(bot_name="hermes-peer",channel_id=CHANNEL,human_ids=[HUMAN],
                             peers={B:"pi-peer"},state_path=str(folder/"state.db")), self.mm.turn(A),self.backend)
        self.addCleanup(self.bot.lock.close)
        self.addCleanup(self.bot.db.close)

    def test_existing_unlisted_viewer_denies_inference(self):
        self.mm.members.add(OUTSIDE)
        with self.assertRaises(ValueError):
            self.bot.handle(self.mm.post(HUMAN,"@hermes-peer approved?"))
        self.assertFalse(self.backend.prompts)
        self.assertFalse(self.mm.published)

    def test_viewer_added_during_inference_denies_send(self):
        def revoke(prompt):
            self.mm.members.add(OUTSIDE)
            return '{"answer":"do not leak"}'
        self.backend.ask=revoke
        with self.assertRaises(ValueError):
            self.bot.handle(self.mm.post(HUMAN,"@hermes-peer approved?"))
        self.assertFalse(self.mm.published)

    def test_unjoined_peer_cannot_be_targeted(self):
        self.mm.members.remove(B)
        post=self.mm.post(HUMAN,"@hermes-peer approved?")
        self.bot.handle(post)
        self.assertNotIn("@pi-peer",self.mm.published[-1]["message"])
        self.assertFalse(self.mm.published[-1]["props"]["peer_qa_v1"])
        self.assertEqual(self.bot.db.execute("SELECT posted_id FROM delivery_receipts WHERE event=?",
                                            (post["id"],)).fetchone(),(self.mm.published[-1]["id"],))

    def test_late_peer_identity_reassignment_refused(self):
        self.mm.who[B]["username"]="renamed"
        with self.assertRaises(ValueError):
            self.bot.handle(self.mm.post(HUMAN,"@hermes-peer approved?"))
        self.assertFalse(self.mm.published)


class OwnerAuthorizationTests(unittest.TestCase):
    setUp=owner_tests.OwnerTests.setUp

    def test_edited_private_request_never_reads_source(self):
        self.scenario.dm_post(HUMAN,"!ask mix-notes synthetic")
        row=next(iter(self.scenario.messages.values()))
        stale=row.copy()
        row["edit_at"]=int(time.time()*1000)
        row["message"]="!ask mix-notes something else"
        with self.assertRaises(ValueError):
            self.owner.handle(stale)
        self.owner.handle(row)
        self.assertFalse(self.dm_backend.prompts)
        self.assertFalse(self.scenario.sent)


if __name__ == "__main__":
    unittest.main()
