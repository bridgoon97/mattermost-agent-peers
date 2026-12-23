"""Conservative actor/thread follow-up and project reference metadata."""
import json
import hashlib
import re
import time
from thread_context import client_post, stamp
from transport import ID

CATALOG=re.compile(r"(?:资料库|共享资料|查看共享资料|查看资料库|list-references)",re.I)


def digest(post):
    fields=['id','channel_id','user_id','root_id','message','create_at','edit_at','delete_at','type','props','file_ids']
    return hashlib.sha256(json.dumps({**{k:post.get(k) for k in fields},'metadata_files':(post.get('metadata') or {}).get('files')},sort_keys=True,separators=(',',':')).encode()).hexdigest()


def audience(thread):
    return json.dumps(sorted(thread.audience),separators=(',',':'))


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS follow_bindings(actor TEXT NOT NULL, root TEXT NOT NULL,
                 source TEXT NOT NULL, fingerprint TEXT NOT NULL, audience TEXT NOT NULL,
                 PRIMARY KEY(actor,root))""")
    db.commit()


def record(db,thread):
    post=thread.post
    if not client_post(post) or post['user_id'] not in thread.policy.humans:
        return
    db.execute('INSERT OR REPLACE INTO follow_bindings VALUES(?,?,?,?,?)',
               (post['user_id'],thread.root,post['id'],digest(post),audience(thread)))
    db.commit()


def eligible(policy,post,started):
    text=post.get('message')
    return (policy.auto_follow and post.get('channel_id')==policy.channel and post.get('user_id') in policy.humans
            and bool(post.get('root_id')) and client_post(post) and isinstance(text,str)
            and 0<len(text.strip())<=1600 and '@' not in text and not text.lstrip().startswith(('!','/'))
            and type(post.get('create_at')) is int and post['create_at']>=started
            and -5000<=int(time.time()*1000)-post['create_at']<180000)


def verify(db,thread):
    """No guessing: an exact actor+root binding, confirmed prior answer, and complete
    bounded live thread with no other Bot's mention or participation. Any uncertainty fails closed.
    """
    p=thread.post
    row=db.execute('SELECT source,fingerprint,audience FROM follow_bindings WHERE actor=? AND root=?',(p['user_id'],thread.root)).fetchone()
    if not row or row[2]!=audience(thread): raise ValueError('No unambiguous follow binding')
    source_id,fp,_=row
    receipt=db.execute("SELECT posted_id FROM delivery_receipts WHERE event=? AND purpose='reply'",(source_id,)).fetchone()
    if not receipt or not receipt[0]: raise ValueError('Prior response not confirmed')
    thread.verify()
    response=thread.mm.call('/posts/'+thread.root+'/thread')
    rows=response.get('posts') if isinstance(response,dict) else None
    if not isinstance(rows,dict) or not 1<=len(rows)<100: raise ValueError('Incomplete or oversized thread')
    if thread.root not in rows or p['id'] not in rows or source_id not in rows or receipt[0] not in rows:
        raise ValueError('Thread evidence incomplete')
    root=rows[thread.root]
    count=root.get('reply_count')
    if count is not None and (type(count) is not int or count>len(rows)-1): raise ValueError('Thread reply count incomplete')
    source=rows[source_id]; reply=rows[receipt[0]]
    if digest(source)!=fp or not client_post(source) or source.get('user_id')!=p['user_id'] or stamp(source)>=stamp(p):
        raise ValueError('Follow binding edited or changed')
    if reply.get('user_id')!=thread.policy.own_id or reply.get('root_id')!=thread.root or reply.get('delete_at'):
        raise ValueError('Prior response changed')
    peers=set(thread.policy.peers.values())
    for ident,item in rows.items():
        if not isinstance(item,dict) or not ID.fullmatch(ident) or item.get('id')!=ident or item.get('channel_id')!=thread.policy.channel or (item.get('root_id') or ident)!=thread.root:
            raise ValueError('Foreign thread evidence')
        if item.get('user_id') in thread.policy.peers: raise ValueError('Multiple agents in thread')
        text=item.get('message')
        if (item.get('user_id') in thread.policy.humans or (item.get('user_id')==thread.policy.own_id and (item.get('props') or {}).get('peer_qa_v1') is True)) and isinstance(text,str):
            targets={v.casefold() for v in re.findall(r'@([a-zA-Z0-9_.-]+)',text)}
            if targets & {name.casefold() for name in peers}: raise ValueError('Another agent addressed')
    thread.verify()


def catalog(value,browser):
    if not isinstance(value,dict) or len(value)>32 or (value and (not browser or set(value)-set(browser.aliases))):
        raise ValueError('Reference catalog aliases must be authorized read_roots')
    import owner_files
    for alias,desc in value.items():
        if (not isinstance(desc,str) or not 1<=len(desc)<=160 or not desc.isprintable() or
                any(c in desc for c in '/\\:@') or owner_files.BLOCK.search(desc)):
            raise ValueError('Use short nonsensitive catalog descriptions, not paths or URLs')
    return value
