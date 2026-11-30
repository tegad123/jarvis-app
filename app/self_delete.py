"""A non-owner permanently deletes their own account and personal data.

Leads and tasks stay with the team, and so do other people's messages.
What goes is the sign-in, the messages this person wrote (and the files
attached to them), and the data that existed for them alone: the Apple
link, their own Google connection, the browser profile and saved site
logins, synced iMessages, the private Ask line, and the phones signed in
as them.

Assistant replies in a shared channel stay. A reply that contains the full
text of a deleted message loses those words (threads.erase_authored). A
reply that only names the person is left as written. There is no parent
column on messages, so a deleted row does not break a thread and no
"message deleted" placeholder is inserted. If a parent column is present
and a message that is staying points at the deleted row, that row is kept
with its text replaced, because the reply would otherwise point at nothing.

The account_erasures row records labels and the sentences below. It does
not record message text.

An owner is refused. Deleting the team is the owner's path
(app/tenant_delete.py). Leaving without closing the team means transferring
ownership first, which this process cannot do: the host promotes another
owner, and only then can the former owner delete their own account.

The confirmation is the same shape as a team deletion. A fresh sign-in
(app/reauth.py, purpose self-deletion) and the typed phrase, plus a one-time
nonce. The phrase is checked before the sign-in is spent. The nonce is
consumed before anything is removed, so a captured request cannot be replayed.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from typing import Any, Dict, List

from . import accounts

log = logging.getLogger("app.self_delete")

PHRASE = "delete my account"
CONFIRM_HEADER = "delete-my-account"
_CHALLENGE_SECONDS = 600

OWNER_REFUSAL = (
    "You own this team, so deleting only your account is refused. "
    "Delete the team, or transfer ownership first: whoever runs the host "
    "promotes another owner, and after you are no longer an owner you can "
    "delete your account. Nothing was deleted."
)

# Always true of this action. The response lists these even when every
# personal row was removed, so the screen cannot call it a deletion of the
# team's business records or of Google.
KEPT = (
    "Leads and tasks stay with the team.",
    "Other people's channel messages stay, including replies to yours.",
    "The team's shared Google mailbox is not disconnected.",
    "Prompts already sent to the language-model provider are not deleted.",
    "Backups and the team's settings files on the host are not deleted by this action.",
)

REMOVES = (
    "Your sign-in on this team",
    "Your Apple link and this app's copy of your own Google connection",
    "Saved website logins, the browser profile, and synced iMessages",
    "Your private Ask conversation and the files attached to it",
    "Channel and chat messages you wrote, and the files attached to them",
    "This phone's saved sign-in for this team",
)


class SelfDeleteError(Exception):
    def __init__(self, message: str, status: int = 500):
        super().__init__(message)
        self.message = message
        self.status = status


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        log.error("self_delete: counter %s could not be bumped", name)


def _require_member(person_key: str) -> Dict[str, Any]:
    acct = accounts.get(person_key)
    if acct is None:
        raise SelfDeleteError("This account is already gone. Nothing was deleted.", 404)
    if acct.get("role") == "owner":
        raise SelfDeleteError(OWNER_REFUSAL, 403)
    return acct


def impact(person_key: str) -> Dict[str, Any]:
    """What deleting this person's own account would remove. No side effects."""
    _require_member(person_key)
    return {
        "action": "delete-my-account",
        "phrase": PHRASE,
        "removes": list(REMOVES),
        "not_removed": list(KEPT),
    }


def issue_challenge(person_key: str) -> Dict[str, Any]:
    info = impact(person_key)
    nonce = secrets.token_urlsafe(24)
    expires = int(time.time()) + _CHALLENGE_SECONDS
    conn = accounts._ensure()
    conn.execute(
        "INSERT INTO self_deletion_challenges (nonce, person_key, expires_at, consumed_at) "
        "VALUES (?,?,?,NULL)",
        (nonce, person_key, expires),
    )
    conn.commit()
    return {**info, "nonce": nonce, "expires_in": _CHALLENGE_SECONDS}


def _consume(nonce: str, person_key: str) -> bool:
    now = int(time.time())
    conn = accounts._ensure()
    cur = conn.execute(
        "UPDATE self_deletion_challenges SET consumed_at = ? "
        "WHERE nonce = ? AND person_key = ? AND consumed_at IS NULL AND expires_at >= ?",
        (accounts._now(), nonce, person_key, now),
    )
    conn.commit()
    return cur.rowcount == 1


def _try(label: str, fn, removed: List[str], still: List[str]) -> Any:
    try:
        value = fn()
    except Exception as exc:
        _bump("account_self_delete_partial")
        log.error("self_delete: %s failed (%s)", label, type(exc).__name__)
        still.append(f"{label} could not be removed. Sign-in is still deleted if the account row went.")
        return None
    removed.append(label)
    return value


def erase(person_key: str, nonce: str, phrase: str) -> Dict[str, Any]:
    """Delete this person's account and personal data. The nonce is consumed first."""
    info = impact(person_key)
    if phrase != info["phrase"]:
        raise SelfDeleteError("Type delete my account exactly. Nothing was deleted.", 422)
    if not _consume(nonce, person_key):
        raise SelfDeleteError(
            "That confirmation has already been used or has expired. Nothing was deleted.", 409)
    removed: List[str] = []
    still: List[str] = list(KEPT)
    partial = False

    from . import apple_signin, browser, devices, google_connection, imessage  # noqa: PLC0415
    from . import threads  # noqa: PLC0415

    apple = apple_signin.forget_person(person_key)
    if apple.get("removed"):
        removed.append("apple_link")
        if not apple.get("revoked_at_apple"):
            still.append(
                "Apple was not told. On the iPhone: Settings, your name, Sign in with Apple, "
                "then this app, then Stop Using Apple Account.")
    elif apple.get("linked"):
        partial = True
        _bump("account_self_delete_partial")
        still.append("The Apple link could not be removed. Sign-in for this account is still deleted.")
    else:
        removed.append("apple_link_none")

    def _google() -> int:
        return google_connection.clear_person(person_key)

    if _try("personal_google", _google, removed, still) is None:
        partial = True

    def _browser() -> Dict[str, Any]:
        return browser.erase_person(person_key, person_key)

    browser_out = _try("browser", _browser, removed, still)
    if browser_out is None:
        partial = True
    elif browser_out.get("failed"):
        partial = True
        _bump("account_self_delete_partial")
        still.append(
            "Part of the browser profile could not be removed: "
            + ", ".join(str(item) for item in browser_out["failed"]) + ".")

    if _try("imessage", lambda: imessage.erase_person(person_key), removed, still) is None:
        partial = True
    # Messages they wrote, before the private line is dropped. The label is
    # what the audit row stores. The text of the messages is not.
    if _try("messages_you_wrote", lambda: threads.erase_authored(person_key), removed, still) is None:
        partial = True
    if _try("ask_line", lambda: threads.erase_personal(person_key), removed, still) is None:
        partial = True
    if _try("phones", lambda: devices.revoke_person(person_key, person_key), removed, still) is None:
        partial = True

    try:
        accounts.erase_account(person_key)
    except accounts.AccountError as exc:
        _bump("account_self_delete_failed")
        log.error("self_delete: account row for %s was not removed (%s)", person_key, exc)
        raise SelfDeleteError(
            "Deletion stopped before the sign-in was removed. Nothing here was treated as deleted.",
            500)
    removed.append("account")

    import identity  # noqa: PLC0415
    try:
        people = (identity.load(force=True).get("people") or {})
        if person_key in people:
            still.append(
                "Your name stays in the team's settings file on the host. "
                "Whoever runs the host removes it. This app cannot.")
    except Exception:
        _bump("account_self_delete_partial")
        partial = True
        still.append("The team list could not be re-read after the account was removed.")

    erasure_id = "ade_" + secrets.token_hex(8)
    conn = accounts._ensure()
    conn.execute(
        "INSERT INTO account_erasures (erasure_id, person_key, erased_at, removed, still_exists) "
        "VALUES (?,?,?,?,?)",
        (erasure_id, person_key, accounts._now(), json.dumps(removed), json.dumps(still)),
    )
    conn.commit()
    _bump("account_self_deleted")
    if partial:
        log.warning("self_delete: %s deleted with leftovers named in the answer", person_key)
    else:
        log.warning("self_delete: %s deleted their account", person_key)
    return {
        "ok": True,
        "action": "account-deleted",
        "deleted": True,
        "deactivated": True,
        "person_key": person_key,
        "erasure_id": erasure_id,
        "removed": removed,
        "still_exists": still,
        "apple": {
            "unlinked": bool(apple.get("removed")),
            "revoked_at_apple": bool(apple.get("revoked_at_apple")),
        },
        "detail": (
            "Your account, the personal data stored for you, and the messages you wrote "
            "on this team were deleted. Leads, tasks, and other people's messages were not deleted. "
            "The list of what still exists is in still_exists."
        ),
    }
