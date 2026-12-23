"""Regression for real Mattermost web/desktop inert post metadata."""
import unittest
from unittest.mock import patch

import test_unified as unified
import test_owner_files as owner_files
import test_native as native
import test_permissions as permissions
import test_bridge as bridge
from thread_context import client_props, client_post

UI={"current_team_id":"synthetic-team-id","disable_group_highlight":True}
BAD=({"from_webhook":True},{"attachments":[]},{"peers_status_v1":False},
     {"dialog_step":0},{"dialog_done":True},{"source_result":True},
     {"peer_qa_v1":True},{"unknown":True},{"current_team_id":[]},
     {"disable_group_highlight":1},["bad"])


def invalid_posts(mm,bot,text):
    for props in BAD:
        bot.handle(mm.send(text,props=props))
    for extra in (dict(user_id=bridge.OUTSIDE),dict(edit_at=1),dict(delete_at=1),dict(type="system_test"),dict(file_ids=[bridge.B])):
        bot.handle(mm.send(text,props=UI,**extra))


class NativeClientProps(unittest.TestCase):
    setUp=native.NativeTests.setUp
    open=native.NativeTests.open
    settings=native.NativeTests.settings
    start=native.NativeTests.start

    def test_owner_harness_natural_and_explicit(self):
        bot=self.start()
        invalid_posts(self.mm,bot,"summarize this file")
        invalid_posts(self.mm,bot,"!tools inspect")
        self.assertFalse(self.calls);self.assertFalse(self.backend.prompts)
        bot.handle(self.mm.send("summarize this file",props=UI))
        bot.handle(self.mm.send("!tools inspect",props=UI))
        self.assertEqual([r['question'] for r in self.calls],["summarize this file","inspect"])
        self.assertFalse(self.backend.prompts)


class LegacyNativeClientProps(unittest.TestCase):
    setUp=unified.UnifiedTests.setUp
    open=unified.UnifiedTests.open

    def test_offline_tools_with_inert_metadata_only(self):
        with patch('dialog.offline',return_value='synthetic offline result') as offline:
            bot=self.open(native_tools={'offline_tools':True})
            offline.reset_mock()
            invalid_posts(self.mm,bot,'!tools inspect')
            self.assertFalse(offline.called)
            bot.handle(self.mm.send('!tools inspect',props=UI))
            offline.assert_called_once_with({'offline_tools':True},'inspect')
            self.assertFalse(self.backend.prompts)


class BrowserClientProps(unittest.TestCase):
    setUp=owner_files.OwnerFilesTests.setUp
    open=owner_files.OwnerFilesTests.open
    fixture=owner_files.OwnerFilesTests.fixture

    def test_owner_directory_read_list_and_forged_metadata(self):
        bot=self.fixture()
        invalid_posts(self.mm,bot,self.request)
        self.assertFalse(self.backend.prompts);self.assertFalse(self.mm.replies)
        bot.handle(self.mm.send(f'list "{self.root}"',props=UI))
        self.assertIn('unit.txt',self.mm.replies[-1]['message'])
        bot.handle(self.mm.send(self.request,props=UI))
        self.assertIn('SYNTH421',self.backend.prompts[-1])


class PermissionClientProps(unittest.TestCase):
    setUp=permissions.TestPermissions.setUp
    project_post=permissions.TestPermissions.project_post
    owner_post=permissions.TestPermissions.owner_post

    def test_owner_permission_commands_with_inert_metadata_only(self):
        first=self.project_post('request permission address')
        rid=self.owner.permissions.db.execute('SELECT id FROM permissions').fetchone()[0]
        self.owner.handle(self.dm.send('review grant '+rid,props=UI))
        import re
        preview=self.dm.replies[-1]['message'];nonce=re.search(r'confirm grant [a-f0-9]{24} ([a-f0-9]{16})',preview)[1]
        invalid_posts(self.dm,self.owner,'confirm grant '+rid+' '+nonce)
        self.assertEqual(self.owner.permissions.get(rid)['state'],'pending')
        self.owner.handle(self.dm.send('confirm grant '+rid+' '+nonce,props=UI))
        self.assertEqual(self.owner.permissions.get(rid)['state'],'active')
        self.owner.handle(self.dm.send('permission audit',props=UI))
        self.assertIn(rid,self.dm.replies[-1]['message'])
        self.owner.handle(self.dm.send('revoke grant '+rid,props=UI))
        self.assertEqual(self.owner.permissions.get(rid)['state'],'revoked')
        self.assertFalse(self.owner_backend.prompts)


class ProjectAndPeerClientProps(unittest.TestCase):
    def test_client_props_not_privileges(self):
        self.assertTrue(client_post(dict(message='x',props=UI)))
        for bad in BAD:
            self.assertFalse(client_post(dict(message='x',props=bad)))
        self.assertTrue(client_props(dict(props={**UI,'dialog_step':1}),('dialog_step',)))
        self.assertFalse(client_props(dict(props={**UI,'dialog_step':1,'source_result':True}),('dialog_step',)))

    def test_project_human_and_peer_separation(self):
        mm=bridge.TestMattermost();cfg=dict(bot_name='hermes-peer',channel_id=bridge.CHANNEL,human_ids=[bridge.HUMAN],peers={bridge.B:'pi-peer'})
        from bridge import Policy
        policy=Policy(cfg,mm.who[bridge.A]);root=mm.post(bridge.HUMAN,'@hermes-peer hello',props=UI)
        self.assertTrue(policy.intake(root))
        for props in BAD:
            self.assertIsNone(policy.intake(mm.post(bridge.HUMAN,'@hermes-peer hello',props=props)))
        self.assertTrue(policy.intake(mm.post(bridge.B,'@hermes-peer hello',root['id'],props={**UI,'peer_qa_v1':True})))
        self.assertIsNone(policy.intake(mm.post(bridge.B,'@hermes-peer hello',root['id'],props=UI)))
        self.assertIsNone(policy.intake(mm.post(bridge.B,'@hermes-peer hello',root['id'],props={**UI,'peer_qa_v1':True,'source_result':True})))


class VerifiedPeerClientProps(unittest.TestCase):
    setUp=unified.UnifiedTests.setUp
    open=unified.UnifiedTests.open

    def test_peer_protocol_only_on_verified_bot_route(self):
        self.mm=unified.Pair(bridge.B)
        bot=self.open('bot',username='bravo')
        for props in (UI,{**UI,'dialog_step':0,'source_result':True},{**UI,'dialog_step':0,'dialog_done':True}):
            bot.handle(self.mm.send('synthetic question',props=props))
        bot.handle(self.mm.send('synthetic question',props={**UI,'dialog_step':0},user_id=bridge.HUMAN))
        self.assertFalse(self.backend.prompts)
        bot.handle(self.mm.send('synthetic question',props={**UI,'dialog_step':0}))
        self.assertEqual(len(self.backend.prompts),1)
        self.assertTrue(self.mm.replies[-1]['props']['dialog_done'])
