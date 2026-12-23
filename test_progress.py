"""Synthetic verified status lifecycle, including real bridge intake path."""
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from bridge import Bridge
from progress import CAPTIONS, show, update
from test_bridge import A, B, CHANNEL, HUMAN, OUTSIDE, TestMattermost, QueueBackend
import test_bridge
from thread_context import Thread, safe
from transport import Receipts


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.mm = TestMattermost()
        self.client = self.mm.turn(A)
        self.source = self.mm.post(HUMAN, "synthetic")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.receipts = Receipts(self.db, A)
        self.event = self.source["id"]
        self.verify = lambda: None

    def begin(self, waiting=lambda:False):
        return show(True, self.receipts, self.client, self.event, CHANNEL, self.event,
                    self.verify, waiting)

    def reply(self):
        self.receipts.send(self.client, self.event, "reply", dict(channel_id=CHANNEL,
                           root_id=self.event,message="synthetic answer"))

    def test_actual_confirmed_reply_completes_one_status(self):
        with self.begin():
            status, = self.mm.published
            self.assertEqual(status["message"], CAPTIONS["working"])
            self.assertFalse(safe(status))
            self.reply()
        self.assertEqual(len(self.mm.published),2)
        self.assertEqual(status["message"], CAPTIONS["complete"])
        self.assertEqual(status["root_id"], self.event)
        self.assertEqual(len(self.mm.edits),1)
        update(self.receipts,self.client,self.event,"complete",self.verify)
        self.assertEqual(len(self.mm.edits),1)

    def test_failure_never_claims_success_and_unknown_ack_not_retried(self):
        with self.assertRaises(OSError):
            with self.begin():
                raise OSError("synthetic")
        self.assertEqual(len(self.mm.published),1)
        self.assertEqual(self.mm.published[0]["message"],CAPTIONS["unconfirmed"])
        self.assertEqual(len(self.mm.edits),1)

    def test_wait_then_complete_or_expire(self):
        with self.begin(waiting=lambda:True):
            self.reply()
        status=self.mm.published[0]
        self.assertEqual(status["message"], CAPTIONS["waiting"])
        update(self.receipts,self.client,self.event,"expired",self.verify,expected="waiting")
        update(self.receipts,self.client,self.event,"complete",self.verify,expected="waiting")
        self.assertEqual(status["message"],CAPTIONS["expired"])
        self.assertEqual(len(self.mm.edits),2)

    def test_changed_route_caption_or_identity_blocks_edit(self):
        for key,value in (("channel_id",OUTSIDE),("root_id",OUTSIDE),("user_id",B),
                          ("props",{}),("message","changed")):
            with self.subTest(key=key):
                row = dict(channel_id=CHANNEL,root_id=self.event,message=CAPTIONS["working"],
                           props={"peers_status_v1":True})
                event=self.mm.post(HUMAN,"independent")['id']
                st=self.receipts.send(self.client,event,"status",row)
                st[key]=value
                update(self.receipts,self.client,event,"complete",self.verify)
        self.assertFalse(self.mm.edits)


class BridgeStatus(unittest.TestCase):
    def setUp(self):
        self.case = test_bridge.BridgeTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.mm=self.case.mm

    def test_live_route_shows_working_in_thread_and_keeps_history_clean(self):
        backend=QueueBackend({"answer":"synthetic response"})
        b=self.case.make(A,backend)
        b.status_enabled=True
        root=self.mm.post(HUMAN,"@hermes-peer synthetic question")
        original=backend.ask
        def ask(text):
            self.assertEqual(self.mm.published[0]["message"],CAPTIONS["working"])
            self.assertNotIn(CAPTIONS["working"],text)
            return original(text)
        backend.ask=ask
        b.poll();b.poll()
        self.assertEqual(len(self.mm.published),2)
        self.assertEqual(len(self.mm.edits),1)
        status=self.mm.published[0]
        self.assertEqual(status["root_id"],root["id"])
        self.assertFalse(b.policy.intake(status))
        follow=self.mm.post(HUMAN,"@hermes-peer followup",root["id"])
        earlier=Thread(b.mm,b.policy,follow).earlier()
        self.assertNotIn(status["id"],{r["id"] for r in earlier["posts"]})
        self.assertIn(self.mm.published[-1]["id"],{r["id"] for r in earlier["posts"]})

    def test_revoked_membership_during_work_blocks_result_and_edit(self):
        backend=QueueBackend({"answer":"synthetic response"})
        b=self.case.make(A,backend)
        b.status_enabled=True
        self.mm.post(HUMAN,"@hermes-peer synthetic question")
        original=backend.ask
        def ask(text):
            self.mm.members.add(OUTSIDE)
            return original(text)
        backend.ask=ask
        b.poll()
        self.assertEqual(len(self.mm.published),1)
        self.assertFalse(self.mm.edits)
