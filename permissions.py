"""Bounded, metadata-only project thread permissions. No model controls grants."""
import hashlib
import json
import os
import stat
import re
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

import portable
from approval import ALIAS, REQUEST_ID
from thread_context import members, safe, Thread, client_post
from transport import ID, identifier, same_post

ASK = re.compile(r"(?:request permission|request read access|\u7533\u8bf7\u6743\u9650|\u7533\u8bf7\u8bfb\u53d6)\s+([a-z][a-z0-9_-]{0,30})(?:\s+(\d{1,3})\s*(?:minutes?|\u5206\u949f)?)?", re.I)
USE = re.compile(r"(?:use grant|\u4f7f\u7528\u6388\u6743)\s+([a-z][a-z0-9_-]{0,30})\s+(.+)", re.I|re.S)
OWNER = re.compile(r"(?:permissions|permission audit|\u6743\u9650\u5217\u8868|\u6743\u9650\u5ba1\u8ba1|\u67e5\u770b\u6743\u9650|\u67e5\u770b\u6388\u6743|(?:review grant|\u67e5\u770b\u7533\u8bf7)\s+([a-f0-9]{24})|(?:confirm grant|\u786e\u8ba4\u6388\u6743)\s+([a-f0-9]{24})\s+([a-f0-9]{16})|(?:revoke grant|\u64a4\u9500\u6388\u6743)\s+([a-f0-9]{24}))",re.I)
PAGE = re.compile(r"(?:permissions|permission audit|\u6743\u9650\u5217\u8868|\u6743\u9650\u5ba1\u8ba1)\s+(\d{1,3})", re.I)
SCHEMA = """
CREATE TABLE IF NOT EXISTS permission_scope(id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS permissions(id TEXT PRIMARY KEY, channel TEXT NOT NULL, root TEXT NOT NULL,
 actor TEXT NOT NULL, source TEXT UNIQUE NOT NULL, alias TEXT NOT NULL, audience TEXT NOT NULL,
 ceiling TEXT NOT NULL, ttl INTEGER NOT NULL, created INTEGER NOT NULL, until INTEGER NOT NULL,
 state TEXT NOT NULL, nonce TEXT, preview_until INTEGER, confirmed INTEGER);
CREATE TABLE IF NOT EXISTS permission_audit(n INTEGER PRIMARY KEY AUTOINCREMENT, stamp INTEGER NOT NULL,
 event TEXT NOT NULL, actor TEXT NOT NULL, channel TEXT NOT NULL, root TEXT NOT NULL,
 action TEXT NOT NULL, reason TEXT NOT NULL, UNIQUE(event,action,reason));
"""


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"))


def checksum(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def root_digest(browser):
    # Bind grants to the originally validated filesystem object, not just its name.
    return checksum([(str(path),key) for path,key in browser.roots.items()])


def addressing(cfg, humans, peers):
    """Existing explicit allowlists remain valid; opt-in maps are deny by default."""
    rules=cfg.get('addressing')
    if rules is None:
        return {u:'all' for u in set(humans)|set(peers)}
    if not isinstance(rules,dict) or set(rules)-set(humans)-set(peers):
        raise ValueError('Addressing rules require configured verified IDs')
    for actor, roots in rules.items():
        if roots != 'all' and (not isinstance(roots,list) or len(roots)>128 or len(set(roots))!=len(roots)
                or any(not isinstance(r,str) or not ID.fullmatch(r) for r in roots)):
            raise ValueError('Expected all or exact thread IDs')
    return rules


def allowed(rules, actor, root):
    value=rules.get(actor,[])
    return value=='all' or root in value


class Store:
    def __init__(self, cfg, bot):
        self.cfg=cfg
        self.bot=identifier(ID,bot)
        self.owner=identifier(ID,cfg['owner'])
        self.channel=identifier(ID,cfg['channel'])
        self.aliases=cfg['aliases']
        if any(not ALIAS.fullmatch(a) for a in self.aliases):
            raise ValueError('Invalid grant aliases')
        self.ceiling=checksum(dict(bot=bot, owner=self.owner, channel=self.channel,
                                  aliases=self.aliases, humans=cfg['humans'], peers=cfg['peers'], rules=cfg['rules']))
        path=Path(cfg['path'])
        if portable.WINDOWS:
            self.db=portable.winfiles.database(path)
        else:
            fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
            try:
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid!=os.getuid() or info.st_nlink!=1:
                    raise ValueError('Grant store must be private and owned by this account')
                self.db=sqlite3.connect(path,timeout=10)
            finally: os.close(fd)
        self.db.row_factory=sqlite3.Row
        self.db.executescript(SCHEMA)
        scope=':'.join((bot,self.owner,self.channel))
        self.db.execute('INSERT OR IGNORE INTO permission_scope VALUES(?)',(scope,))
        if list(self.db.execute('SELECT id FROM permission_scope'))[0][0]!=scope or self.db.execute('SELECT count(*) FROM permission_scope').fetchone()[0]!=1:
            self.db.close();raise ValueError('Grant store scope mismatch')
        self.db.commit()

    def tidy(self):
        now=int(time.time())
        for row in self.db.execute("SELECT source,actor,root,state FROM permissions WHERE until<=? AND state IN ('pending','active')",(now,)).fetchall():
            self.db.execute("INSERT OR IGNORE INTO permission_audit(stamp,event,actor,channel,root,action,reason) VALUES(?,?,?,?,?,'expire',?)",(now,row['source'],row['actor'],self.channel,row['root'],row['state']))
        self.db.execute("UPDATE permissions SET state='expired',nonce=NULL WHERE until<=? AND state IN ('pending','active')",(now,))
        for row in self.db.execute("SELECT source,actor,root FROM permissions WHERE ceiling<>? AND state IN ('pending','active')",(self.ceiling,)).fetchall():
            self.db.execute("INSERT OR IGNORE INTO permission_audit(stamp,event,actor,channel,root,action,reason) VALUES(?,?,?,?,?,'revoke','config_changed')",(now,row['source'],row['actor'],self.channel,row['root']))
        self.db.execute("UPDATE permissions SET state='revoked',nonce=NULL WHERE ceiling<>? AND state IN ('pending','active')",(self.ceiling,))
        self.db.execute("DELETE FROM permissions WHERE until<? OR (state NOT IN ('pending','active') AND id NOT IN (SELECT id FROM permissions ORDER BY created DESC LIMIT 2000))",(now-30*86400,))
        self.db.execute("DELETE FROM permission_audit WHERE stamp<? OR n NOT IN (SELECT n FROM permission_audit ORDER BY n DESC LIMIT 2000)",(now-30*86400,))
        self.db.commit()

    def audit(self, event, actor, root, action, reason):
        self.tidy()
        self.db.execute('INSERT OR IGNORE INTO permission_audit(stamp,event,actor,channel,root,action,reason) VALUES(?,?,?,?,?,?,?)',
                        (int(time.time()),identifier(ID,event),identifier(ID,actor),self.channel,identifier(ID,root),action,reason))
        self.db.commit()

    def verify(self, mm, row):
        if row['ceiling']!=self.ceiling or row['channel']!=self.channel or row['alias'] not in self.aliases:
            raise ValueError('Grant configuration changed')
        ch=mm.call('/channels/'+self.channel)
        if ch.get('type')!='P' or ch.get('id')!=self.channel or ch.get('delete_at'):
            raise ValueError('Project channel changed')
        from types import SimpleNamespace
        policy=SimpleNamespace(channel=self.channel,own_id=self.bot,name=self.cfg['bot_name'],
                               humans=set(self.cfg['humans']),peers=self.cfg['peers'])
        source=mm.call('/posts/'+row['source'])
        if not client_post(source) or source.get('user_id')!=row['actor'] or row['actor'] not in policy.humans or (row['alias']!='address' and not allowed(self.cfg['rules'],row['actor'],row['root']) and not self.has_address(mm,row['actor'],row['root'])):
            raise ValueError('Grant requester or source changed')
        thread=Thread(mm,policy,source)
        thread.verify()
        if thread.root!=row['root'] or canonical(sorted(thread.audience))!=row['audience']:
            raise ValueError('Grant audience changed')
        for actor in thread.audience:
            thread.verify_identity(actor)
        match=ASK.fullmatch(source['message'].strip().split(None,1)[-1])
        if not match or match[1]!=row['alias'] or (int(match[2])*60 if match[2] else 900)!=row['ttl']:
            raise ValueError('Grant request changed')
        return thread

    def request(self,thread,alias,ttl):
        self.tidy(); now=int(time.time()); p=thread.post
        if (p['user_id'] not in thread.policy.humans or not client_post(p) or alias not in self.aliases
                or len(thread.audience)>12 or not 60<=ttl<=3600 or (alias!='address' and not allowed(self.cfg['rules'],p['user_id'],thread.root) and not self.has_address(thread.mm,p['user_id'],thread.root))
                or self.db.execute("SELECT count(*) FROM permissions WHERE state='pending'").fetchone()[0]>=12 or self.db.execute("SELECT count(*) FROM permissions WHERE state IN ('pending','active')").fetchone()[0]>=64):
            self.audit(p['id'],p['user_id'],thread.root,'request','denied_bounds'); return None
        rid=uuid4().hex[:24]
        self.db.execute('INSERT OR IGNORE INTO permissions(id,channel,root,actor,source,alias,audience,ceiling,ttl,created,until,state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                        (rid,self.channel,thread.root,p['user_id'],p['id'],alias,canonical(sorted(thread.audience)),self.ceiling,ttl,now,now+900,'pending'))
        self.db.commit();self.audit(p['id'],p['user_id'],thread.root,'request','pending');return rid

    def get(self,rid):
        self.tidy(); return self.db.execute('SELECT * FROM permissions WHERE id=?',(rid,)).fetchone()

    def preview(self,mm,rid):
        row=self.get(rid)
        if not row or row['state']!='pending': return 'No pending request with that ID.'
        thread=self.verify(mm,row)
        people=[]
        for uid in sorted(thread.audience):
            profile=mm.call('/users/'+uid)
            name=profile.get('username')
            people.append((name+' ('+uid+')') if isinstance(name,str) and re.fullmatch(r'[a-z0-9_.-]{1,64}',name) else uid)
        nonce=uuid4().hex[:16]; now=int(time.time())
        self.db.execute("UPDATE permissions SET nonce=?,preview_until=? WHERE id=? AND state='pending'",(checksum(nonce),now+300,rid));self.db.commit()
        return ('Permission preview; '+('ADDRESS BOT ONLY' if row['alias']=='address' else 'READ ONLY')+'; request '+rid+'; channel '+row['channel']+'; thread '+row['root']+
                '; requester '+row['actor']+'; exact recipients '+', '.join(people)+
                '; capability/root alias '+row['alias']+'; duration '+str(row['ttl']//60)+' min. Existing posts remain visible after expiry/revocation. '
                'If correct, reply: confirm grant '+rid+' '+nonce+' (expires in 5 min; one use).')

    def confirm(self,mm,rid,nonce,event,owner_verify=lambda:None):
        row=self.get(rid); now=int(time.time())
        if not row or row['state']!='pending' or row['nonce']!=checksum(nonce) or not row['preview_until'] or now>=row['preview_until']:
            if row: self.audit(event,self.owner,row['root'],'confirm','invalid_preview')
            return 'No active matching preview. Request a fresh review.'
        self.verify(mm,row)
        owner_verify()
        now=int(time.time())  # Live checks can outlast either deadline.
        changed=self.db.execute("UPDATE permissions SET state='active',until=?,confirmed=?,nonce=NULL WHERE id=? AND state='pending' AND nonce=? AND preview_until>? AND until>?",
                                (now+row['ttl'],now,rid,checksum(nonce),now,now)).rowcount; self.db.commit()
        if not changed: return 'Preview expired or already used.'
        self.audit(event,self.owner,row['root'],'grant','approved');return 'Thread grant active: '+rid

    def revoke(self,rid,event,owner_verify=lambda:None):
        row=self.get(rid)
        if not row or row['state'] not in ('pending','active'): return 'No active or pending grant.'
        owner_verify()
        self.db.execute("UPDATE permissions SET state='revoked',nonce=NULL WHERE id=? AND state IN ('pending','active')",(rid,));self.db.commit()
        self.audit(event,self.owner,row['root'],'revoke','owner');return 'Revoked: '+rid

    def report(self,page=1):
        self.tidy()
        if not 1<=page<=500: return 'Permission audit page out of range.'
        grants=self.db.execute("SELECT id,root,actor,alias,state,until FROM permissions ORDER BY CASE WHEN state IN ('pending','active') THEN 0 ELSE 1 END,created DESC LIMIT 6 OFFSET ?",((page-1)*6,)).fetchall()
        changes=self.db.execute('SELECT stamp,action,reason,actor,root FROM permission_audit ORDER BY n DESC LIMIT 4 OFFSET ?',((page-1)*4,)).fetchall()
        return 'Current/recent grants (UTC expiry epoch), page '+str(page)+':\n'+ '\n'.join(' '.join(map(str,r)) for r in grants)+'\nRecent audit metadata:\n'+'\n'.join(' '.join(map(str,r)) for r in changes)+'\nMore: permission audit '+str(page+1)

    def _still_active(self,row):
        # Owner DM can revoke through a separate connection during network I/O.
        return self.db.execute(
            "SELECT 1 FROM permissions WHERE id=? AND state='active' AND until>? AND ceiling=?",
            (row['id'],int(time.time()),self.ceiling)).fetchone() is not None

    def usable(self,mm,thread,alias):
        self.tidy(); rows=self.db.execute("SELECT * FROM permissions WHERE actor=? AND root=? AND alias=? AND state='active' AND until>? ORDER BY confirmed DESC LIMIT 1",(thread.post['user_id'],thread.root,alias,int(time.time()))).fetchall()
        if not rows: raise ValueError('No active grant')
        row=rows[0]; self.verify(mm,row); thread.verify()
        if canonical(sorted(thread.audience))!=row['audience']: raise ValueError('Audience changed')
        if not self._still_active(row): raise ValueError('Grant expired or revoked')
        return row['id']

    def has_address(self,mm,actor,root):
        if 'address' not in self.aliases: return False
        row=self.db.execute("SELECT * FROM permissions WHERE actor=? AND root=? AND alias='address' AND state='active' AND until>? ORDER BY confirmed DESC LIMIT 1",(actor,root,int(time.time()))).fetchone()
        if row is None: return False
        try: self.verify(mm,row)
        except (ValueError,OSError,KeyError): return False
        return self._still_active(row)
