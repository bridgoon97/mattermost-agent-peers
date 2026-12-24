"""Opt-in local durable FIFO. No in-flight process cancellation or source replay."""
import re
import time
from urllib.error import HTTPError
from transport import ID,identifier,same_post
from project_scope import digest
from thread_context import client_post

CANCEL=re.compile(r"(?:取消任务|cancel task|!cancel)(?:\s+([a-z0-9]{26}))?",re.I)
LIST=re.compile(r"(?:查看队列|我的任务|queue|!queue)",re.I)
EMOJI="hourglass"
TTL=180000

class Tasks:
    def __init__(self,db,receipts,mm,enabled):
        if type(enabled) is not bool: raise ValueError('task_queue must be boolean')
        self.db,self.receipts,self.mm,self.enabled=db,receipts,mm,enabled
        db.execute("""CREATE TABLE IF NOT EXISTS task_fifo(post TEXT PRIMARY KEY,actor TEXT NOT NULL,
               channel TEXT NOT NULL,root TEXT NOT NULL,scope TEXT NOT NULL,fingerprint TEXT NOT NULL,
               stamp INTEGER NOT NULL,state TEXT NOT NULL,mark INTEGER NOT NULL DEFAULT 0)""")
        # A crash during inference is ambiguous: never replay. Preserve the record.
        db.execute("UPDATE task_fifo SET state='uncertain' WHERE state='running'")
        if not enabled: db.execute("UPDATE task_fifo SET state='canceled' WHERE state='queued'")
        db.commit()

    def markers(self,event):
        rows=self.mm.call('/posts/'+identifier(ID,event)+'/reactions') or []
        if not isinstance(rows,list) or len(rows)>2000: raise ValueError('Invalid reaction list')
        return any(isinstance(r,dict) and r.get('user_id')==self.receipts.bot and r.get('post_id')==event and r.get('emoji_name')==EMOJI for r in rows)

    def clear(self,row):
        if not row['mark']: return
        event=row['post']; bot=self.receipts.bot
        try:
            if self.mm.call('/users/me').get('id')!=bot: raise ValueError('Bot identity changed')
            post=self.mm.call('/posts/'+event)
            if post.get('id')!=event or post.get('channel_id')!=row['channel'] or (post.get('root_id') or event)!=row['root'] and row['root']!='':
                raise ValueError('Queue reaction route changed')
            if self.markers(event):
                self.mm.call('/users/'+bot+'/posts/'+event+'/reactions/'+EMOJI,method='DELETE')
                if self.markers(event): raise ValueError('Queue reaction not removed')
        except HTTPError as exc:
            if exc.code!=404: raise
        self.db.execute('UPDATE task_fifo SET mark=0 WHERE post=?',(event,));self.db.commit()

    def rows(self,query,args=()):
        old=self.db.row_factory; self.db.row_factory=__import__('sqlite3').Row
        try:return self.db.execute(query,args).fetchall()
        finally:self.db.row_factory=old

    def expire_queued(self):
        cutoff=int(time.time()*1000)-TTL
        self.db.execute("UPDATE task_fifo SET state='expired' WHERE state='queued' AND stamp<?",(cutoff,));self.db.commit()

    def tidy(self):
        self.expire_queued()
        for row in self.rows("SELECT * FROM task_fifo WHERE mark=1 AND state<>'queued' ORDER BY stamp LIMIT 16"):
            try:self.clear(row)
            except (OSError,ValueError,KeyError):pass
        # Keep unresolved uncertain attempts durable; bounded history of other states.
        self.db.execute("DELETE FROM task_fifo WHERE mark=0 AND state NOT IN ('queued','running','uncertain') AND (stamp<? OR post NOT IN (SELECT post FROM task_fifo ORDER BY stamp DESC LIMIT 2000))",(int(time.time()*1000)-7*86400000,));self.db.commit()

    def receive(self,post,candidate,notice,seen):
        if not self.enabled:return
        event=identifier(ID,post.get('id'))
        if seen(event) or self.rows('SELECT post FROM task_fifo WHERE post=?',(event,)) or self.db.execute("SELECT 1 FROM delivery_receipts WHERE event=? AND purpose='queue-control'",(event,)).fetchone():return
        actor,root,scope,text,human=candidate(post) or (None,None,None,None,False)
        if not actor:return
        if not -5000<=int(time.time()*1000)-post['create_at']<=TTL:return
        cancel=CANCEL.fullmatch(text) if human and client_post(post) else None
        listing=LIST.fullmatch(text) if human and client_post(post) else None
        self.expire_queued()
        if cancel or listing:
            # Claim control message before side effects; no model call or replay.
            if self.receipts.db.execute("SELECT 1 FROM delivery_receipts WHERE event=? AND purpose='queue-control'",(event,)).fetchone():return
            # All pending tasks fit the queue limit, even after many cancellations.
            rows=self.rows("""SELECT * FROM task_fifo WHERE actor=? AND root=? AND channel=? AND scope=?
                              ORDER BY (state='queued') DESC, stamp DESC, post DESC LIMIT 16""",
                           (actor,root,post['channel_id'],scope))
            if listing:
                answer='Your route tasks: '+('\n'.join(r['post']+' '+r['state'] for r in rows) if rows else 'none')
            else:
                eligible=[r for r in rows if r['state']=='queued' and (not cancel[1] or r['post']==cancel[1])]
                if len(eligible)==1:
                    target=eligible[0]
                    # Recheck current sender/audience immediately before cancellation.
                    if candidate(post)!=(actor,root,scope,text,human):return
                    self.db.execute("UPDATE task_fifo SET state='canceled' WHERE post=? AND state='queued'",(target['post'],));self.db.commit()
                    try:self.clear(target)
                    except (ValueError,OSError,KeyError):pass
                    answer='Canceled queued task '+target['post']+'. No running invocation was interrupted.'
                elif len(eligible)>1: answer='Specify your queued task ID: '+', '.join(r['post'] for r in eligible)
                else: answer='No matching queued task. Running or uncertain tasks cannot be interrupted here.'
            notice(post,answer);return
        if self.db.execute("SELECT count(*) FROM task_fifo WHERE state='queued'").fetchone()[0]>=16 or self.db.execute("SELECT count(*) FROM task_fifo WHERE state='uncertain'").fetchone()[0]>=128:
            notice(post,'Queue full or unresolved uncertain-task limit reached; no model started.');return
        self.db.execute('INSERT OR IGNORE INTO task_fifo(post,actor,channel,root,scope,fingerprint,stamp,state) VALUES(?,?,?,?,?,?,?,?)',
                        (event,actor,post['channel_id'],root,scope,digest(post),post['create_at'],'queued'));self.db.commit()
        # Persist the mark intent before wire action; never remove another user's emoji.
        try:
            if not self.markers(event) and candidate(post)==(actor,root,scope,text,human):
                self.db.execute('UPDATE task_fifo SET mark=1 WHERE post=?',(event,));self.db.commit()
                self.mm.call('/reactions',dict(user_id=self.receipts.bot,post_id=event,emoji_name=EMOJI))
        except (ValueError,OSError,KeyError):pass

    def run_next(self,candidate,handle):
        self.tidy()
        if not self.enabled:return
        rows=self.rows("SELECT * FROM task_fifo WHERE state='queued' ORDER BY stamp,post LIMIT 1")
        if not rows:return
        row=rows[0];event=row['post']
        try:
            post=self.mm.call('/posts/'+event)
            proof=candidate(post)
            if digest(post)!=row['fingerprint'] or not proof or proof[:3]!=(row['actor'],row['root'],row['scope']):
                self.db.execute("UPDATE task_fifo SET state='expired' WHERE post=?",(event,));self.db.commit();return
        except (ValueError,KeyError):
            self.db.execute("UPDATE task_fifo SET state='expired' WHERE post=?",(event,));self.db.commit();return
        except OSError:
            # Leave queued for a bounded transport retry; no inference yet.
            return
        try:self.clear(row)
        except (ValueError,OSError,KeyError):pass
        # Fetch, authorization and reaction cleanup may have consumed the TTL.
        self.expire_queued()
        claimed=self.db.execute("UPDATE task_fifo SET state='running' WHERE post=? AND state='queued'",(event,)).rowcount
        self.db.commit()
        if not claimed:return
        try:
            handle(post)
        finally:
            confirmed=self.db.execute("SELECT posted_id FROM delivery_receipts WHERE event=? AND purpose='reply'",(event,)).fetchone()
            self.db.execute('UPDATE task_fifo SET state=? WHERE post=?',('done' if confirmed and confirmed[0] else 'uncertain',event));self.db.commit()
