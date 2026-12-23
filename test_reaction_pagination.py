"""Synthetic Mattermost reaction lifecycle and token-free scoped continuations."""
import sqlite3
import unittest
from unittest.mock import patch
import re

import progress
import owner_files
import test_owner_files as base
import test_bridge
from test_bridge import A,B,CHANNEL,HUMAN,OUTSIDE
from transport import Receipts

UI={"current_team_id":"synthetic-team-id","disable_group_highlight":True}

class ReactionTests(unittest.TestCase):
    def setUp(self):
        self.mm=test_bridge.TestMattermost()
        self.event=self.mm.post(HUMAN,"synthetic",props=UI)["id"]
        self.db=sqlite3.connect(":memory:");self.addCleanup(self.db.close)
        self.receipts=Receipts(self.db,A)
        self.rows=[dict(user_id=B,post_id=self.event,emoji_name=progress.WORKING_EMOJI)]
        self.typing=[];self.fail=False
        outer=self
        class Client:
            def call(_,path,body=None,*,method=None):
                if path.endswith('/reactions') and path.startswith('/posts/'):
                    return outer.rows.copy()
                if path=='/reactions':
                    outer.rows.append(body)
                    if outer.fail: raise OSError('lost ack')
                    return body
                if path.endswith('/typing'):
                    outer.typing.append((path,body));return {'status':'OK'}
                if method=='DELETE':
                    assert path=='/users/'+A+'/posts/'+outer.event+'/reactions/'+progress.WORKING_EMOJI
                    outer.rows[:]=[r for r in outer.rows if r['user_id']!=A];return {'status':'OK'}
                return outer.mm.turn(A).call(path,body,method=method)
        self.client=Client()

    def test_reaction_is_visible_only_while_working_no_status_post(self):
        with progress.show('reaction',self.receipts,self.client,self.event,CHANNEL,self.event,lambda:None):
            self.assertEqual({r['user_id'] for r in self.rows},{A,B})
            self.assertEqual(self.typing[0][1],dict(channel_id=CHANNEL,parent_id=self.event))
            self.assertFalse(self.mm.published)
        self.assertEqual({r['user_id'] for r in self.rows},{B})
        self.assertEqual(self.db.execute('select count(*) from working_reactions').fetchone()[0],0)

    def test_ambiguous_creation_failure_and_restart_cleanup(self):
        self.fail=True
        with self.assertRaises(OSError):
            with progress.show('reaction',self.receipts,self.client,self.event,CHANNEL,self.event,lambda:None):
                raise OSError('synthetic model error')
        self.assertEqual({r['user_id'] for r in self.rows},{B})
        self.rows.append(dict(user_id=A,post_id=self.event,emoji_name=progress.WORKING_EMOJI))
        self.db.execute('insert into working_reactions values(?,?,?,?,?)',(self.event,CHANNEL,self.event,A,1));self.db.commit()
        progress.reconcile(self.receipts,self.client)
        self.assertEqual({r['user_id'] for r in self.rows},{B})
        self.assertEqual(self.db.execute('select count(*) from working_reactions').fetchone()[0],0)

    def test_foreign_route_preexisting_marker_and_revoked_access(self):
        self.rows.append(dict(user_id=A,post_id=self.event,emoji_name=progress.WORKING_EMOJI))
        with progress.show('reaction',self.receipts,self.client,self.event,CHANNEL,self.event,lambda:None): pass
        self.assertEqual({r['user_id'] for r in self.rows},{A,B})
        self.db.execute('insert into working_reactions values(?,?,?,?,?)',(self.event,OUTSIDE,self.event,A,1));self.db.commit()
        progress.reconcile(self.receipts,self.client)
        self.assertEqual({r['user_id'] for r in self.rows},{A,B})
        with self.assertRaises(ValueError):
            def deny(): raise ValueError('membership revoked')
            with progress.show('reaction',self.receipts,self.client,self.event,CHANNEL,self.event,deny): pass

class PaginationTests(unittest.TestCase):
    setUp=base.OwnerFilesTests.setUp
    open=base.OwnerFilesTests.open
    fixture=base.OwnerFilesTests.fixture

    def test_real_dialog_natural_next_no_model_or_token_and_alias_help(self):
        bot=self.fixture()
        for i in range(55): (self.root/f'part{i:02}.py').write_text('synthetic')
        bot.handle(self.mm.send(f'列出 "{self.root}"',props=UI))
        first=self.mm.replies[-1]['message'];self.assertIn('下一页',first);self.assertNotRegex(first,r'\b[0-9a-f]{20}\b')
        bot.handle(self.mm.send('下一页',props=UI));second=self.mm.replies[-1]['message']
        self.assertNotEqual(first,second);self.assertNotRegex(second,r'\b[0-9a-f]{20}\b')
        bot.handle(self.mm.send('继续列出',props=UI));self.assertFalse(self.backend.prompts)
        bot.handle(self.mm.send('帮助',props=UI));answer=self.mm.replies[-1]['message'];self.assertIn('当前会话权限',answer);self.assertNotIn(str(self.root),answer)

    def test_scope_expiry_legacy_token_and_directory_replacement(self):
        root=self.folder/'docs';root.mkdir();sub=root/'sub';sub.mkdir()
        for i in range(50): (sub/f'a{i:02}.py').write_text('test')
        b=owner_files.Browser({'repo':str(root)})
        page,_=b.query(owner_files.ACTION.fullmatch('列出 repo/sub'),('human','thread','grant-A'))
        self.assertNotRegex(page,r'\b[0-9a-f]{20}\b');token=b.cursor[2]
        for scope in [('other','thread','grant-A'),('human','other','grant-A'),('human','thread','grant-B')]:
            with self.assertRaises(ValueError): b.page(scope)
        b.page(('human','thread','grant-A'),token) # backwards-compatible explicit token
        with self.assertRaises(ValueError): b.page(('human','thread','grant-A'),token)
        with patch('owner_files.time.monotonic',return_value=b.cursor[0]+1):
            with self.assertRaises(ValueError): b.page(('human','thread','grant-A'))
        b.page(('human','thread','grant-A'),start=(root,sub,''))
        try:
            sub.rename(root/'old');sub.mkdir()
        except OSError:
            # Windows pinned open handle can prevent replacement; that's also fail-closed.
            b.expire(True);return
        with self.assertRaises(ValueError): b.page(('human','thread','grant-A'))


class GrantPagingTests(unittest.TestCase):
    import test_permissions as permissions_base
    setUp=permissions_base.TestPermissions.setUp
    project_post=permissions_base.TestPermissions.project_post
    owner_post=permissions_base.TestPermissions.owner_post
    approve=permissions_base.TestPermissions.approve

    def test_temporary_grant_continuation_scoped_and_revalidated(self):
        self.addCleanup(self.bridge.temporary['sample'].expire,True)
        root=self.bridge.temporary['sample'].aliases['sample']
        for i in range(60): (root/f'part{i:02}.py').write_text('test')
        first=self.project_post('request permission address');self.approve(first['id'])
        self.project_post('request permission sample',first['id']);grant=self.approve(first['id'])
        self.project_post('use grant sample list sample',first['id'])
        prior=self.mm.published[-1]['message'];self.assertIn('下一页',prior);self.assertNotRegex(prior,r'\b[0-9a-f]{20}\b')
        self.project_post('use grant sample 下一页',first['id']);self.assertNotEqual(self.mm.published[-1]['message'],prior)
        # New root must not continue the old directory, even with known alias.
        before=len(self.mm.published);self.project_post('use grant sample 下一页');self.assertEqual(len(self.mm.published),before)
        self.owner_post('revoke grant '+grant)
        self.project_post('use grant sample 下一页',first['id'])
        self.assertEqual(self.mm.published[-1]['message'],'No confirmed grant read. Check with the owner.')
        self.assertFalse(self.project_backend.prompts)
