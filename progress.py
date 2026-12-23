"""Optional local Mattermost status posts; no prompts, progress percentages or logs."""
from contextlib import contextmanager
import sqlite3
import sys
import time
from urllib.error import HTTPError

from transport import ID, identifier

# Deliberately fixed captions: no user text, paths, private model trace or secrets.
CAPTIONS = {
    "working": "Working on the authorized request...",
    "waiting": "Waiting for the permitted peer to respond...",
    "complete": "Response posted. See the result in this conversation.",
    "unconfirmed": "No confirmed response. Check the conversation before retrying.",
    "expired": "Peer response window expired. No automatic retry.",
}
MARKER = {"peers_status_v1": True}
FAILURES = (OSError, ValueError, KeyError, sqlite3.Error)


def enabled(value):
    if type(value) is not bool and value != "reaction":
        raise ValueError("status_updates must be false, true (posts), or reaction")
    return value


def receipt(receipts, event, purpose):
    return receipts.db.execute(
        "SELECT channel,root,posted_id FROM delivery_receipts WHERE event=? AND purpose=?",
        (event,purpose)).fetchone()


def pending_peer(receipts, event):
    consult=receipt(receipts,event,"consult")
    return bool(consult and consult[2] and receipts.db.execute(
        "SELECT 1 FROM pending WHERE root=?",(consult[2],)).fetchone())


def update(receipts, mm, event, phase, verify, *, expected="working"):
    """Only edit the unique confirmed status post on its original verified route."""
    try:
        row=receipt(receipts,event,"status")
        if not row or not row[2]:
            return
        channel,root,ident=row
        identifier(ID, ident)
        verify()
        post=mm.call("/posts/"+ident)
        if (not isinstance(post, dict) or post.get("id") != ident or post.get("user_id") != receipts.bot
                or post.get("channel_id") != channel or (post.get("root_id") or "") != root
                or post.get("delete_at") or post.get("type")
                or (post.get("props") or {}).get("peers_status_v1") is not True
                or post.get("message") != CAPTIONS[expected]):
            raise ValueError("Status post no longer verifies")
        prior=next(k for k,v in CAPTIONS.items() if v==post["message"])
        # Terminal states are absorbing. At most two edits: working -> waiting
        # -> terminal, or one edit working -> terminal.
        if prior in ("complete","unconfirmed","expired") or phase==prior:
            return
        if phase not in ("waiting","complete","unconfirmed","expired") or (
            prior=="waiting" and phase=="waiting"):
            raise ValueError("Invalid progress transition")
        verify()
        sent=mm.call("/posts/"+ident+"/patch",{"message":CAPTIONS[phase]},method="PUT")
        if (not isinstance(sent, dict) or sent.get("id") != ident or sent.get("channel_id") != channel
                or sent.get("user_id") != receipts.bot or (sent.get("root_id") or "") != root
                or sent.get("message") != CAPTIONS[phase]):
            raise ValueError("Unverified status edit")
    except FAILURES as error:
        print("Status edit not confirmed:",type(error).__name__,file=sys.stderr)


# Reserved per-bot working emoji. The bridge owns only its exact user/post pair.
WORKING_EMOJI = "eyes"


def reactions(receipts, mm, event):
    rows=mm.call("/posts/"+identifier(ID,event)+"/reactions")
    # Mattermost can return null for an empty set.
    if rows is None: rows=[]
    if not isinstance(rows,list) or len(rows)>2000 or any(not isinstance(r,dict) for r in rows):
        raise ValueError("Unverified reaction response")
    return [r for r in rows if r.get("user_id")==receipts.bot and
            r.get("post_id")==event and r.get("emoji_name")==WORKING_EMOJI]


def reaction_table(receipts):
    receipts.db.execute("""CREATE TABLE IF NOT EXISTS working_reactions(
        event TEXT PRIMARY KEY, channel TEXT NOT NULL, root TEXT NOT NULL,
        bot TEXT NOT NULL, attempted INTEGER NOT NULL)""")
    receipts.db.commit()


def cleanup_reaction(receipts, mm, event):
    """Idempotent delete of our recorded working marker only; no answer is implied."""
    row=receipts.db.execute("SELECT channel,root,bot FROM working_reactions WHERE event=?",(event,)).fetchone()
    if not row: return
    channel,root,bot=row
    if bot!=receipts.bot: raise ValueError("Working marker belongs to another bot")
    if mm.call("/users/me").get("id")!=bot: raise ValueError("Working marker token changed")
    try:
        post=mm.call("/posts/"+identifier(ID,event))
        if (not isinstance(post,dict) or post.get("id")!=event or post.get("channel_id")!=channel
                or (post.get("root_id") or event)!= (root or event)):
            raise ValueError("Working marker route changed")
        if reactions(receipts,mm,event):
            mm.call("/users/"+bot+"/posts/"+event+"/reactions/"+WORKING_EMOJI,method="DELETE")
            if reactions(receipts,mm,event): raise ValueError("Working marker still present")
    except HTTPError as exc:
        # Not found/deleted source is no longer visible; 403/transport errors
        # keep the record for a later authorized cleanup attempt.
        if exc.code!=404: raise
    receipts.db.execute("DELETE FROM working_reactions WHERE event=?",(event,))
    receipts.db.commit()


def reconcile(receipts,mm):
    """At startup/reconnect, settle stale own markers without replaying requests."""
    reaction_table(receipts)
    for (event,) in receipts.db.execute("SELECT event FROM working_reactions ORDER BY attempted LIMIT 16").fetchall():
        try: cleanup_reaction(receipts,mm,event)
        except FAILURES as error:
            print("Working reaction cleanup pending:",type(error).__name__,file=sys.stderr)


@contextmanager
def react(receipts,mm,event,channel,root,verify):
    verify()
    reaction_table(receipts)
    claimed=False
    try:
        # Do not delete a pre-existing manual marker under our own bot identity.
        if not reactions(receipts,mm,event) and receipts.db.execute("SELECT count(*) FROM working_reactions").fetchone()[0]<128:
            verify()
            claimed=bool(receipts.db.execute("INSERT OR IGNORE INTO working_reactions VALUES(?,?,?,?,?)",
                           (identifier(ID,event),identifier(ID,channel),root,receipts.bot,int(time.time()))).rowcount)
            receipts.db.commit()
            if claimed:
                ack=mm.call("/reactions",dict(user_id=receipts.bot,post_id=event,emoji_name=WORKING_EMOJI))
                if not isinstance(ack,dict) or (ack.get("user_id"),ack.get("post_id"),ack.get("emoji_name"))!=(receipts.bot,event,WORKING_EMOJI):
                    raise ValueError("Working reaction acknowledgement uncertain")
    except FAILURES as error:
        print("Working reaction not confirmed:",type(error).__name__,file=sys.stderr)
    try:
        verify()
        # A transient typing signal expires server-side. Persistent reaction is
        # the actual long-turn indicator; no background heartbeat or new post.
        try:
            mm.call("/users/"+receipts.bot+"/typing",dict(channel_id=channel,parent_id=root or ""))
        except FAILURES as error:
            print("Typing event unavailable:",type(error).__name__,file=sys.stderr)
        yield
    finally:
        if claimed:
            try: cleanup_reaction(receipts,mm,event)
            except FAILURES as error:
                print("Working reaction cleanup pending:",type(error).__name__,file=sys.stderr)


@contextmanager
def show(active, receipts, mm, event, channel, root, verify, waiting=lambda:False):
    """Send a single opt-in status, and settle it only from observed receipts."""
    if not active:
        yield
        return
    if active == "reaction":
        with react(receipts,mm,event,channel,root,verify):
            yield
        return
    verify()  # never bypass authorization to display status
    started=False
    try:
        payload=dict(channel_id=channel,message=CAPTIONS["working"],props=MARKER.copy())
        if root:
            payload["root_id"]=root
        receipts.send(mm,event,"status",payload)
        started=True
    except FAILURES as error:
        print("Status creation not confirmed:",type(error).__name__,file=sys.stderr)
    try:
        yield
    finally:
        if started:
            try:
                result=receipt(receipts,event,"reply")
                phase=("waiting" if waiting() else "complete" if result and result[2]
                       else "unconfirmed")
                update(receipts,mm,event,phase,verify)
            except FAILURES as error:
                print("Status state not confirmed:",type(error).__name__,file=sys.stderr)
