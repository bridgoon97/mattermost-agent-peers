"""Permission regression with actual unified project and private owner handlers."""
import os
from pathlib import Path
import tempfile
import time
import re
import unittest
from unittest.mock import patch

from bridge import Bridge
from dialog import Dialog
from permissions import Store
from unified import routes
from test_bridge import A,B,HUMAN,CHANNEL,OUTSIDE,TestMattermost,QueueBackend
from test_unified import Pair
from test_owner_dm import DM
from thread_context import Thread

class TestPermissions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path.cwd() if os.name=='nt' else None);self.addCleanup(tmp.cleanup)
        state=Path(tmp.name)/'profile'
        if os.name=='nt':
            import winfiles
            winfiles.init(state)
        else: state.mkdir(mode=0o700)
        repo=Path(tmp.name)/'sample';repo.mkdir();(repo/'data.txt').write_text('SYNTHETIC-438')
        cfg=dict(mattermost_url='http://127.0.0.1',bot_name='hermes-peer',mattermost_token_env='BOT',state_dir=str(state),backend={'kind':'hermes'},
                 owner=dict(user_id=HUMAN,channel_id=DM),project=dict(channel_id=CHANNEL,human_ids=[HUMAN],peers={B:'pi-peer'},
                      addressing={},allow_temporary_addressing=True,temporary_read_roots={'sample':str(repo)}))
        tasks,_=routes(cfg);self.project=tasks[0][1];self.owner_cfg=tasks[1][1];self.opts=tasks[1][2]
        self.mm=TestMattermost();self.dm=Pair();self.mm.who[A]['username']='hermes-peer'
        self.project_backend=QueueBackend(*[{'answer':'synthetic response'} for _ in range(12)])
        self.owner_backend=QueueBackend()
        project_client=self.mm.turn(A)
        self.bridge=Bridge(self.project,project_client,self.project_backend)
        self.addCleanup(self.bridge.lock.close);self.addCleanup(self.bridge.db.close);self.addCleanup(self.bridge.permissions.db.close)
        class Combined:
            def call(_,path,body=None,**kw):
                if path=='/users/me': return self.mm.who[A]
                if path=='/users/'+HUMAN: return {'id':HUMAN,'is_bot':False,'roles':'system_user'}
                if path.startswith('/channels/'+DM) or path=='/posts' or path.startswith('/posts/') and path.split('/')[-1] in self.dm.rows:
                    return self.dm.call(path,body)
                return project_client.call(path,body,**kw)
        self.owner=Dialog(self.owner_cfg,Combined(),self.owner_backend,'owner',self.opts)
        self.addCleanup(self.owner.lock.close);self.addCleanup(self.owner.db.close);self.addCleanup(self.owner.permissions.db.close)

    def project_post(self,text,root='',actor=HUMAN):
        p=self.mm.post(actor,'@hermes-peer '+text,root,create_at=int(time.time()*1000))
        self.bridge.handle(p);return p

    def owner_post(self,text):
        self.owner.handle(self.dm.send(text));return self.dm.replies[-1]['message']

    def approve(self,root):
        row=self.owner.permissions.db.execute("SELECT id FROM permissions WHERE root=? AND state='pending'",(root,)).fetchone();self.assertIsNotNone(row)
        rid=row[0];preview=self.owner_post('review grant '+rid)
        self.assertIn('exact recipients',preview);self.assertIn(B,preview)
        nonce=re.search(r'confirm grant [a-f0-9]{24} ([a-f0-9]{16})',preview)[1];self.assertTrue(nonce)
        self.assertIn('active',self.owner_post('confirm grant '+rid+' '+nonce))
        self.assertIn('No active matching preview',self.owner_post('confirm grant '+rid+' '+nonce))
        return rid

    def test_thread_address_then_read_exact_scope_owner_audit_and_revoke(self):
        self.project_post('ordinary question');self.assertFalse(self.project_backend.prompts)
        first=self.project_post('request permission address 15')
        self.owner.notify(int(time.time()));self.assertTrue(any('Permission preview' in x['message'] for x in self.dm.replies))
        addr=self.approve(first['id'])
        self.project_post('ordinary question',first['id']);self.assertTrue(self.project_backend.prompts)
        p=self.project_post('request permission sample 15',first['id']);grant=self.approve(first['id'])
        self.project_post('use grant sample read sample/data.txt',first['id'])
        self.assertIn('SYNTHETIC-438',self.project_backend.prompts[-1]);self.assertTrue(self.mm.published[-1]['props']['source_result'])
        before=len(self.project_backend.prompts)
        self.project_post('use grant sample read sample/data.txt');self.assertEqual(len(self.project_backend.prompts),before)
        audit=self.owner_post('permission audit');self.assertIn(grant,audit);self.assertIn('denied_rule',audit)
        self.assertIn('Revoked',self.owner_post('revoke grant '+grant))
        self.project_post('use grant sample read sample/data.txt',first['id']);self.assertEqual(len(self.project_backend.prompts),before)
        self.owner_post('revoke grant '+addr)
        self.project_post('ordinary question',first['id']);self.assertEqual(len(self.project_backend.prompts),before)
        self.assertFalse(self.owner_backend.prompts)

    def test_audience_change_and_expiry_fail_closed(self):
        first=self.project_post('request permission address')
        rid=self.owner.permissions.db.execute('SELECT id FROM permissions').fetchone()[0]
        preview=self.owner_post('review grant '+rid);nonce=re.search(r'confirm grant [a-f0-9]{24} ([a-f0-9]{16})',preview)[1]
        self.mm.members.remove(B)
        self.assertIn('denied',self.owner_post('confirm grant '+rid+' '+nonce))
        self.mm.members.add(B);self.approve(first['id'])
        with patch('permissions.time.time',return_value=time.time()+901):
            self.assertFalse(self.bridge.permissions.has_address(self.mm.turn(A),HUMAN,first['id']))
        self.assertFalse(self.owner_backend.prompts)

    def test_bot_cannot_request_grant_or_confirm_from_project(self):
        first=self.project_post('request permission address');self.approve(first['id'])
        peer=self.mm.post(B,'@hermes-peer request permission sample',first['id'],props={'peer_qa_v1':True},create_at=int(time.time()*1000))
        self.bridge.handle(peer)
        self.assertEqual(self.owner.permissions.db.execute('SELECT count(*) FROM permissions').fetchone()[0],1)
        count=len(self.owner_backend.prompts)
        self.owner.handle(self.dm.send('permission audit',user_id=B))
        self.assertEqual(len(self.owner_backend.prompts),count)

    def test_revoked_during_model_call_blocks_private_result_and_metadata_only(self):
        first=self.project_post('request permission address');self.approve(first['id'])
        self.project_post('request permission sample',first['id']);rid=self.approve(first['id'])
        original=self.project_backend.ask
        def ask(prompt):
            self.assertIn('SYNTHETIC-438',prompt)
            self.owner_post('revoke grant '+rid)
            return original(prompt)
        self.project_backend.ask=ask
        self.project_post('use grant sample read sample/data.txt',first['id'])
        self.assertEqual(self.mm.published[-1]['message'],'No confirmed grant read. Check with the owner.')
        metadata=' '.join(self.owner.permissions.db.iterdump())
        self.assertNotIn('SYNTHETIC-438',metadata)
        self.assertNotIn('data.txt',metadata)
        self.assertNotIn('read sample/',metadata)
        self.assertIn('denied_grant',metadata)

    def test_unknown_confirmation_and_wrong_owner_are_inert(self):
        first=self.project_post('request permission address')
        rid=self.owner.permissions.db.execute('SELECT id FROM permissions').fetchone()[0]
        preview=self.owner_post('review grant '+rid);nonce=re.search(r'confirm grant [a-f0-9]{24} ([a-f0-9]{16})',preview)[1]
        self.owner.handle(self.dm.send('confirm grant '+rid+' '+nonce,user_id=B))
        self.assertEqual(self.owner.permissions.get(rid)['state'],'pending')
        self.assertIn('No active matching preview',self.owner_post('confirm grant '+rid+' '+'0'*16))
        self.assertEqual(self.owner.permissions.get(rid)['state'],'pending')

    def test_static_actor_thread_exact_and_new_route_defaults(self):
        from permissions import addressing,allowed
        root='r'*26
        rules=addressing({'addressing':{HUMAN:[root],B:'all'}},[HUMAN],{B:'pi-peer'})
        self.assertTrue(allowed(rules,HUMAN,root));self.assertFalse(allowed(rules,HUMAN,CHANNEL))
        self.assertTrue(allowed(rules,B,CHANNEL));self.assertFalse(allowed(rules,OUTSIDE,root))
        cfg=dict(mattermost_url='http://127.0.0.1',bot_name='hermes-peer',mattermost_token_env='BOT',state_dir=str(Path(self.project['state_path']).parent),
            owner={'user_id':HUMAN,'channel_id':DM},project={'channel_id':CHANNEL})
        tasks,_=routes(cfg);project=tasks[0][1]
        self.assertEqual(project['human_ids'],[HUMAN]);self.assertEqual(project['peers'],{});self.assertEqual(project['addressing'],{HUMAN:'all'})

    def test_preview_expires_during_owner_verification(self):
        self.project_post('request permission address')
        store=self.owner.permissions
        rid=store.db.execute('SELECT id FROM permissions').fetchone()[0]
        preview=self.owner_post('review grant '+rid)
        nonce=re.search(r'confirm grant [a-f0-9]{24} ([a-f0-9]{16})',preview)[1]
        deadline=store.get(rid)['preview_until']
        with patch('permissions.time.time',return_value=deadline-1) as clock:
            store.confirm(self.mm.turn(A),rid,nonce,'x'*26,
                          lambda: setattr(clock,'return_value',deadline))
        self.assertEqual(store.get(rid)['state'],'pending')

    def test_address_revoked_during_live_checks(self):
        first=self.project_post('request permission address')
        rid=self.approve(first['id'])
        store=self.bridge.permissions
        verify=store.verify
        def revoke_after_lookup(mm,row):
            verify(mm,row)
            self.owner.permissions.revoke(rid,'x'*26)
        with patch.object(store,'verify',revoke_after_lookup):
            self.assertFalse(store.has_address(self.mm.turn(A),HUMAN,first['id']))

    def test_read_revoked_during_final_thread_check(self):
        first=self.project_post('request permission address')
        self.approve(first['id'])
        self.project_post('request permission sample',first['id'])
        rid=self.approve(first['id'])
        post=self.mm.post(HUMAN,'@hermes-peer use grant sample read sample/data.txt',
                          first['id'],create_at=int(time.time()*1000))
        mm=self.mm.turn(A)
        thread=Thread(mm,self.bridge.policy,post)
        verify=thread.verify
        def revoke_after_lookup():
            verify()
            self.owner.permissions.revoke(rid,'x'*26)
        with patch.object(thread,'verify',revoke_after_lookup), self.assertRaises(ValueError):
            self.bridge.permissions.usable(mm,thread,'sample')
