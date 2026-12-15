"""The email Yamin wrote in Ask Yamin, shown under the reply with Send and Edit.

A held personal Gmail send (gate_google, origin broker) is an approval like
any other; this is a second way to see and answer the same row, from the
conversation that asked for it. Nothing here sends: Send is
approvals.decide(), so who may send, the boundary, Sentinel and the ledger
are exactly the Approvals tab's.

- Seen by the owner and by the person whose Gmail it sends from.
- Edited while pending by either of them. Each edit bumps edit_rev, and Send
  names the rev it showed, so nobody sends text they have not seen.
- A reply keeps its thread: In-Reply-To, References and threadId survive
  every edit.
"""
import base64
import re
from email import message_from_bytes
from email.message import EmailMessage
from typing import Any, Dict, Optional

from . import approvals
from . import platform_store as store
from . import sentinel

PREFIX = "email:"
THREAD_HEADERS = ("In-Reply-To", "References")
MAX_BODY = 20000
_AID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class EditRefused(ValueError):
    """The edit or send cannot go ahead; .status is the HTTP answer."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


def action_for(approval_id: str) -> str:
    return PREFIX + approval_id


def approval_of(action: str) -> Optional[str]:
    if isinstance(action, str) and action.startswith(PREFIX):
        aid = action[len(PREFIX):]
        return aid if _AID.match(aid) else None
    return None


def is_email(row: Optional[Dict[str, Any]]) -> bool:
    a = (row or {}).get("action_json") or {}
    return bool(row) and row["origin"] == "broker" and a.get("type") == "google" \
        and a.get("api") == "gmail" and a.get("method") == "users.messages.send"


def _visible(row: Dict[str, Any], person: Optional[str], role: str) -> bool:
    return bool(person) and is_email(row) and (
        role == "owner" or (row["action_json"] or {}).get("person") == person)


def rev_of(row: Dict[str, Any]) -> int:
    try:
        return int((row["action_json"] or {}).get("edit_rev") or 0)
    except (TypeError, ValueError):
        return 0


def _message(row: Dict[str, Any]):
    raw = (((row["action_json"] or {}).get("params") or {}).get("body") or {}).get("raw") or ""
    return message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


def _text(msg) -> str:
    part = next((p for p in msg.walk() if p.get_content_type() == "text/plain"), None)
    if part is None:
        return ""
    return (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")


def card_ok(approval_id: str, person: Optional[str], role: str) -> bool:
    """Whether this reader gets the card at all; a card that would 404 is not drawn."""
    try:
        row = store.get_approval(approval_id)
    except Exception:
        return False
    return bool(row) and _visible(row, person, role)


def view(approval_id: str, person: Optional[str], role: str) -> Optional[Dict[str, Any]]:
    store.expire_due(sentinel.utcnow())
    row = store.get_approval(approval_id)
    if not row or not _visible(row, person, role):
        return None
    msg = _message(row)
    pending = row["status"] == approvals.PENDING
    can_send = pending and approvals.may_decide(row, approvals.APPROVED, person, role)
    decision = row.get("decision_json") or {}
    out = {
        "approval_id": row["id"], "status": row["status"], "rev": rev_of(row),
        "to": str(msg.get("To") or ""), "cc": str(msg.get("Cc") or ""),
        "subject": str(msg.get("Subject") or ""), "body": _text(msg)[:MAX_BODY],
        "reply": bool(msg.get("In-Reply-To")),
        "can_send": can_send, "can_edit": pending,
        "waiting_for_owner": pending and not can_send,
    }
    if not pending:
        execution = decision.get("execution") or {}
        out["sent"] = row["status"] == approvals.APPROVED and execution.get("state") == "executed"
        out["outcome"] = execution.get("reason") or execution.get("state") or row["status"]
    return out


def _rebuilt(row: Dict[str, Any], to: str, cc: str, subject: str, body: str) -> Dict[str, Any]:
    old = _message(row)
    msg = EmailMessage()
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    for h in ("From",) + THREAD_HEADERS:
        if old.get(h):
            msg[h] = str(old.get(h))
    msg.set_content(body)
    params = dict((row["action_json"] or {}).get("params") or {})
    send_body = dict(params.get("body") or {})
    send_body["raw"] = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    params["body"] = send_body
    return params


def edit(approval_id: str, person: Optional[str], role: str, *, rev: int, to: str, cc: str,
         subject: str, body: str) -> Dict[str, Any]:
    """Replace the draft while it waits. The recipients go through the same
    boundary and classification as a fresh send; the thread stays."""
    from fastapi import HTTPException  # noqa: PLC0415
    from . import broker  # noqa: PLC0415
    row = store.get_approval(approval_id)
    if not row or not _visible(row, person, role):
        raise LookupError(approval_id)
    if row["status"] != approvals.PENDING:
        raise EditRefused(409, f"already {row['status']}")
    if rev != rev_of(row):
        raise EditRefused(409, "the email changed since you opened it; reload it")
    to, cc, subject = " ".join(to.split()), " ".join(cc.split()), " ".join(subject.split())
    if not to or not subject or not body.strip():
        raise EditRefused(422, "an email needs a recipient, a subject and a message")
    params = _rebuilt(row, to, cc, subject[:300], body[:MAX_BODY])
    try:
        addrs, refusal = broker._recipients(params)
    except HTTPException as exc:
        raise EditRefused(422, str(exc.detail))
    if refusal:
        broker._bump("email_card_edit_recipient_refused")
        raise EditRefused(403, "a recipient is outside the outbound boundary")
    cls, dests = sentinel.classify_google("gmail", "users.messages.send", params, broker._org_domains(), addrs)
    summary = broker._describe_google("gmail", "users.messages.send", params, cls, dests, content=True)
    action = {**(row["action_json"] or {}), "params": params, "edit_rev": rev + 1, "edited_by": person}
    if not store.edit_pending_action(approval_id, action, summary[:1].upper() + summary[1:], cls, rev, person):
        raise EditRefused(409, "the email changed or was answered since you opened it; reload it")
    broker._bump("email_card_edited")
    return view(approval_id, person, role) or {}


def send(approval_id: str, person: Optional[str], role: str, *, rev: int) -> Dict[str, Any]:
    """Send is the Approvals tab's Approve, bound to the text this card showed."""
    from . import broker  # noqa: PLC0415
    row = store.get_approval(approval_id)
    if not row or not _visible(row, person, role):
        raise LookupError(approval_id)
    if rev != rev_of(row):
        raise EditRefused(409, "the email changed since you opened it; reload it")
    if not approvals.may_decide(row, approvals.APPROVED, person, role):
        broker._bump("email_card_send_refused")
        raise EditRefused(403, "only the owner can send this; it is waiting in the owner's Approvals")
    try:
        approvals.decide(approval_id, approvals.APPROVED, person, scope=sentinel.SCOPE_ONCE,
                         via="ask_inline", role=role, rev=rev)
    except PermissionError:
        broker._bump("email_card_send_refused")
        raise EditRefused(403, "only the owner can send this; it is waiting in the owner's Approvals")
    except ValueError as exc:
        raise EditRefused(409, str(exc))
    broker._bump("email_card_sent")
    return view(approval_id, person, role) or {}
