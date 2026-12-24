"""Synthetic durable FIFO tests; no real model or processes."""
import sqlite3
import time
import unittest
from task_queue import Tasks,EMOJI
from transport import Receipts
from test_bridge import A,B,HUMAN,CHANNEL,OUTSIDE

class Fake:
    def __init__(self):self.posts={};self.reactions=[];self.calls=[]
    def post(self,actor,text,root='r'*26):
        ident='p'+str(len(self.posts)+1).zfill(25)
        p=dict(id=ident,user_id=actor,channel_id=CHANNEL,root_id=root,message=text,create_at=int(time.time()*1000)+len(self.posts),props={})
        self.posts[ident]=p;return p
    def call(self,path,body=None,*,method=None):
        if path=='/users/me':return {'id':A}
        if path.startswith('/posts/') and path.endswith('/reactions'):return [x for x in self.reactions if x['post_id']==path.split('/')[2]]
        if path=='/reactions':self.reactions.append(body);return body
        if method=='DELETE':
            _,_,bot,_,event,_,emoji=path.split('/');self.reactions[:]=[r for r in self.reactions if (r['user_id'],r['post_id'],r['emoji_name'])!=(bot,event,emoji)];return {'status':'ok'}
        if path.startswith('/posts/'):return self.posts[path.split('/')[-1]]
        raise AssertionError(path)

class QueueTests(unittest.TestCase):
    def setUp(self):
        self.mm=Fake();self.db=sqlite3.connect(':memory:');self.addCleanup(self.db.close)
        self.receipts=Receipts(self.db,A);self.tasks=Tasks(self.db,self.receipts,self.mm,True)
        self.notices=[];self.started=[];self.scope='approved audience'
    def candidate(self,p):
        return (p['user_id'],p['root_id'],self.scope,p['message'],True) if p['user_id'] in (HUMAN,OUTSIDE) else None
    def notice(self,p,text):self.notices.append(text)
    def handle(self,p):
        self.started.append(p['id']);self.db.execute("INSERT INTO delivery_receipts(event,purpose,channel,root,attempted,posted_id,confirmed) VALUES(?,?,?,?,?,?,?)",(p['id'],'reply',CHANNEL,p['root_id'],1,'z'+p['id'][1:],2));self.db.commit()
    def offer(self,p):self.tasks.receive(p,self.candidate,self.notice,lambda _:False)
    def state(self,p):return self.db.execute('select state from task_fifo where post=?',(p['id'],)).fetchone()[0]
    def test_fifo_queued_marker_and_only_same_actor_root_cancel(self):
        one=self.mm.post(HUMAN,'first');two=self.mm.post(HUMAN,'second');three=self.mm.post(HUMAN,'third')
        for p in (one,two,three):self.offer(p)
        self.mm.reactions.append(dict(post_id=two['id'],user_id=B,emoji_name=EMOJI))
        self.offer(self.mm.post(OUTSIDE,'取消任务 '+two['id']));self.assertEqual(self.state(two),'queued')
        self.offer(self.mm.post(HUMAN,'取消任务 '+two['id'],'s'*26));self.assertEqual(self.state(two),'queued')
        self.offer(self.mm.post(HUMAN,'取消任务 '+two['id']));self.assertEqual(self.state(two),'canceled')
        self.assertTrue(any(r['user_id']==B for r in self.mm.reactions));self.assertFalse(any(r['user_id']==A and r['post_id']==two['id'] for r in self.mm.reactions))
        self.tasks.run_next(self.candidate,self.handle);self.tasks.run_next(self.candidate,self.handle)
        self.assertEqual(self.started,[one['id'],three['id']]);self.assertEqual(self.state(three),'done')
        self.offer(one);self.assertEqual(self.state(one),'done')
    def test_restart_only_never_started_and_edited_or_revoked_task(self):
        one=self.mm.post(HUMAN,'first');two=self.mm.post(HUMAN,'second');three=self.mm.post(HUMAN,'third')
        for p in (one,two,three):self.offer(p)
        self.db.execute("update task_fifo set state='running' where post=?",(one['id'],));self.db.commit()
        self.tasks=Tasks(self.db,self.receipts,self.mm,True)
        self.assertEqual(self.state(one),'uncertain');self.assertEqual(self.state(two),'queued')
        two['edit_at']=1
        self.tasks.run_next(self.candidate,self.handle);self.assertEqual(self.state(two),'expired')
        self.scope='membership changed';self.tasks.run_next(self.candidate,self.handle)
        self.assertEqual(self.state(three),'expired');self.assertFalse(self.started)
    def test_ambiguous_model_failure_never_replays(self):
        one=self.mm.post(HUMAN,'synthetic');self.offer(one)
        def fail(p):raise OSError('uncertain synthetic failure')
        with self.assertRaises(OSError):self.tasks.run_next(self.candidate,fail)
        self.assertEqual(self.state(one),'uncertain');self.tasks.run_next(self.candidate,self.handle);self.assertFalse(self.started)

    def test_cancel_sees_older_pending_tasks_beyond_recent_history(self):
        first=self.mm.post(HUMAN,'first')
        self.offer(first)
        for _ in range(16):
            p=self.mm.post(HUMAN,'later')
            self.offer(p)
            self.offer(self.mm.post(HUMAN,'取消任务 '+p['id']))
        second=self.mm.post(HUMAN,'second')
        self.offer(second)
        self.offer(self.mm.post(HUMAN,'取消任务'))
        self.assertEqual(self.state(second),'queued')
        self.offer(self.mm.post(HUMAN,'查看队列'))
        self.assertIn(first['id'],self.notices[-1])
        self.offer(self.mm.post(HUMAN,'取消任务 '+first['id']))
        self.assertEqual(self.state(first),'canceled')

    def test_expiry_during_candidate_check_prevents_dispatch(self):
        from unittest.mock import patch
        p=self.mm.post(HUMAN,'slow check')
        self.offer(p)
        with patch('task_queue.time.time',return_value=p['create_at']/1000) as clock:
            def slow_check(post):
                clock.return_value+=181
                return self.candidate(post)
            self.tasks.run_next(slow_check,self.handle)
        self.assertFalse(self.started)
        self.assertEqual(self.state(p),'expired')
