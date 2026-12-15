"""What waits in Approvals and what does not (Yamin phase one, 2026-12-15).

`app.approval_rules.enabled` (off unless the tenant turns it on):

- A calendar add never waits. One read from a text or an email goes on the
  person's own calendar with no guests invited (the guests are named in the
  description); one the person asked for in Ask Yamin keeps its guests. When
  the item is hedged, clashes with something already on the calendar, or its
  time reads two ways, the title starts with "Tentative: " instead of the
  event waiting.
- A to-do with a time ("Call Steph back at 3") is a task due that day, not
  a calendar event.
- Every approval saves why it was held, in words, and an approval nobody
  reviewed in time is shown as "Expired".
- A task read from a person's texts waits in their Approvals (tasks
  reviewed_at NULL) until they keep it or dismiss it; it is on no list, in
  no digest and in no sweep until kept.

It takes over `app.calendar_auto_add` and `app.approval_expiry_by_event`:
when it is on, both behave as on.

`app.approval_rules.invite_guests`: "ask_only" (the default; guests are
invited only when the person asked in Ask Yamin) or "never".
"""
import logging
import sys
from typing import Any, Dict, Optional

from . import config

log = logging.getLogger("app.approval_rules")

TENTATIVE = "Tentative: "
INVITE_ASK_ONLY = "ask_only"
INVITE_NEVER = "never"
INVITE_MODES = (INVITE_ASK_ONLY, INVITE_NEVER)
REASON_SEP = " · "


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        pass


def _setting() -> Dict[str, Any]:
    try:
        if str(config.SHARED) not in sys.path:
            sys.path.insert(0, str(config.SHARED))
        import tenant_config  # noqa: PLC0415
        raw = tenant_config.get("app.approval_rules", {}) or {}
    except Exception as exc:
        _bump("approval_rules_setting_unreadable")
        log.error("approval_rules: setting unreadable (%s); the earlier approval behaviour applies",
                  type(exc).__name__)
        return {}
    return raw if isinstance(raw, dict) else {}


def on() -> bool:
    return _setting().get("enabled") is True


def invite_guests() -> str:
    mode = str(_setting().get("invite_guests") or INVITE_ASK_ONLY)
    if mode not in INVITE_MODES:
        _bump("approval_rules_invite_mode_unknown")
        log.error("approval_rules: invite_guests %r is not one of %s; no guests are invited", mode, INVITE_MODES)
        return INVITE_NEVER
    return mode


def keep_guests(asked: bool) -> bool:
    return asked and invite_guests() == INVITE_ASK_ONLY


def strip_guests(params: Dict[str, Any]) -> list:
    """Take the guests off a calendar insert so nobody is invited; name them in
    the description. Returns the addresses taken off."""
    body = params.get("body") if isinstance(params.get("body"), dict) else None
    if body is None:
        return []
    guests = [str(a.get("email") or "") for a in body.pop("attendees", None) or [] if isinstance(a, dict)]
    guests = [g for g in guests if g]
    params["sendUpdates"] = "none"
    if guests:
        note = "Guests not invited: " + ", ".join(guests)
        desc = str(body.get("description") or "")
        body["description"] = (f"{desc}\n{note}" if desc else note)[:8000]
        _bump("calendar_add_guests_not_invited")
    return guests


def mark_tentative(params: Dict[str, Any], why: str) -> None:
    body = params.get("body") if isinstance(params.get("body"), dict) else None
    if body is None:
        return
    title = str(body.get("summary") or "")
    if not title.startswith(TENTATIVE):
        body["summary"] = (TENTATIVE + title)[:1024]
    if why:
        desc = str(body.get("description") or "")
        line = f"Tentative because {why}."
        body["description"] = (f"{desc}\n{line}" if desc else line)[:8000]
    _bump("calendar_add_tentative")


def held_reason(kind: str, action: Optional[Dict[str, Any]], action_class: Optional[str], raw: str) -> str:
    """Why a request waits for a person, in words a person reads on the card."""
    a = action if isinstance(action, dict) else {}
    raw = str(raw or "")
    typ = str(a.get("type") or "")
    if kind == "config-change":
        return "It changes a setting."
    if typ.startswith("browser"):
        return "It acts in a signed-in browser."
    if raw.startswith("tainted run"):
        return "Yamin read an email or text in the same conversation, so a person checks it first."
    personal = bool(a.get("person"))
    if action_class == "external_send":
        if a.get("api") == "calendar":
            return "It invites people outside the team."
        return "It goes to someone outside the team" + (" from your own account." if personal else ".")
    if action_class == "internal_send":
        return "It sends from your own account." if personal else "It sends a message."
    if action_class == "destructive":
        return "It deletes something and can't be undone."
    if action_class == "locked":
        return "This kind of action always needs a fresh OK."
    if action_class == "internal_write" and personal:
        return "It changes your own Google account."
    if a.get("action") == "send_email":
        return "It sends an email."
    return "It needs a person's OK."


def compose_reason(human: str, raw: str) -> str:
    raw = str(raw or "")
    if not human or raw.startswith(human):
        return raw
    return f"{human}{REASON_SEP}{raw}" if raw else human


def split_reason(stored: str) -> str:
    """The saved words from a stored reason ("" when it predates them)."""
    head, sep, _ = str(stored or "").partition(REASON_SEP)
    return head if head.endswith(".") and (sep or head[:1].isupper()) else ""
