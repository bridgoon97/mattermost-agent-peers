"""Verified same-actor follow-up and static shared catalog."""
from pathlib import Path
import time
import unittest
from unittest.mock import patch
import test_bridge
from test_bridge import A,B,HUMAN,OUTSIDE,CHANNEL,QueueBackend
import project_scope

UI={"current_team_id":"synthetic-team-id","disable_group_highlight":True}

class FollowTests(unittest.TestCase):
    def setUp(self):
        self.case=test_bridge.BridgeTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.mm=self.case.mm
        self.agent=self.case.make(A,QueueBackend(*[{'answer':'synthetic result'} for _ in range(12)]))
        self.agent.policy.auto_follow=True
        self.agent.started_at=int(time.time()*1000)-1000
        self.stamp=int(time.time()*1000)-50

    def post(self,text,root='',actor=HUMAN,**kw):
        self.stamp+=1
        p=self.mm.post(actor,text,root,props=UI,create_at=self.stamp,**kw)
        self.agent.handle(p)
        return p

    def test_same_actor_thread_follow_after_actual_reply(self):
        first=self.post('@hermes-peer synthetic question')
        self.post('natural follow',first['id'])
        self.assertEqual(len(self.agent.backend.prompts),2)
        self.post('new thread');self.assertEqual(len(self.agent.backend.prompts),2)
        self.post('not for this bot @pi-peer',first['id']);self.assertEqual(len(self.agent.backend.prompts),2)
        self.post('ambiguity now blocks follow',first['id']);self.assertEqual(len(self.agent.backend.prompts),2)

    def test_other_bot_reply_and_edited_source_block_follow(self):
        first=self.post('@hermes-peer synthetic question')
        first['edit_at']=1
        self.post('natural follow',first['id']);self.assertEqual(len(self.agent.backend.prompts),1)
        first['edit_at']=0
        # A genuine prior reply from another known peer prevents routing even if it lacks a mention.
        before=len(self.agent.backend.prompts)
        self.mm.post(B,'peer result',first['id'])
        self.post('follow after peer',first['id']);self.assertEqual(len(self.agent.backend.prompts),before)

    def test_disabled_stale_wrong_actor_and_forged_payload(self):
        first=self.post('@hermes-peer synthetic question')
        self.agent.policy.auto_follow=False
        self.post('natural follow',first['id']);self.assertEqual(len(self.agent.backend.prompts),1)
        self.agent.policy.auto_follow=True
        self.post('natural follow',first['id'],edit_at=1)
        self.post('natural follow',first['id'],actor=OUTSIDE)
        self.post('natural follow',first['id'],file_ids=[B])
        self.assertEqual(len(self.agent.backend.prompts),1)

    def test_catalog_only_alias_metadata_and_no_model_in_discovery(self):
        import owner_files
        root=self.case.folder/'docs';root.mkdir();(root/'notes.md').write_text('PRIVATE-MARKER-438')
        self.agent.browser=owner_files.Browser({'repo':str(root)})
        self.agent.catalog=project_scope.catalog({'repo':'Reviewed synthetic reference'},self.agent.browser)
        with self.assertRaises(ValueError): project_scope.catalog({'other':'unknown'},self.agent.browser)
        with self.assertRaises(ValueError): project_scope.catalog({'repo':str(root)},self.agent.browser)
        self.post('@hermes-peer list-references')
        self.assertFalse(self.agent.backend.prompts)
        self.assertIn('repo',self.mm.published[-1]['message']);self.assertNotIn(str(root),self.mm.published[-1]['message'])
        self.post('@hermes-peer ordinary question')
        self.assertNotIn('PRIVATE-MARKER-438',' '.join(self.agent.backend.prompts))

    def test_own_peer_relay_already_makes_thread_ambiguous(self):
        first=self.post('@hermes-peer synthetic question')
        self.mm.post(A,'@pi-peer please clarify',first['id'],props={'peer_qa_v1':True})
        self.post('natural follow before peer reply',first['id'])
        self.assertEqual(len(self.agent.backend.prompts),1)
