"""Optional local Mattermost status posts; no prompts, progress percentages or logs."""
from contextlib import contextmanager
import sqlite3
import sys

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
    if type(value) is not bool:
        raise ValueError("status_updates must be true or false")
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


@contextmanager
def show(active, receipts, mm, event, channel, root, verify, waiting=lambda:False):
    """Send a single opt-in status, and settle it only from observed receipts."""
    if not active:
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
