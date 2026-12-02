"""Settings → Team → "Members can use email and calendar".

One switch per tenant, off unless the owner or an admin turns it on. Off,
email and calendar are the owner's alone, as they always were. On, members
and admins may read and search their own Gmail, check their own calendar,
and propose emails and events from their own Google account.

WHERE IT IS ENFORCED
    skills authz      calendar.read, calendar.add, email.read and email.send
                      accept the internal role only while the team file says
                      on (identity.members_email_calendar). That is the gate
                      every gateway tool passes, and agent_status reads it too.
    the broker        a member's own-Google write is refused unless this is on.
Approvals do not change: every write from a person's own Google still waits in
the Approvals tab, decided by the owner, and the per-person "Sending email"
switch still applies.

The value lives in the tenant's settings table (threads DB, channel_settings)
and reaches skills through accounts.write_team_file. Turning it on is refused
where the skills checkout cannot read it, so the app never claims an access
the gateway would deny.
"""
import logging
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from . import config

log = logging.getLogger("jarvis.member_access")

KEY = "members_can_use_email_calendar"
ACTIONS = ("calendar.read", "calendar.add", "email.read", "email.send")


class NotSupported(RuntimeError):
    """This tenant's skills cannot enforce the switch, so it stays off."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        log.error("member_access: counter %s could not be bumped", name)


def _row() -> Optional[Any]:
    from . import threads  # noqa: PLC0415
    return threads._ensure().execute(
        "SELECT value, updated_by, updated_at FROM channel_settings WHERE key = ?", (KEY,)).fetchone()


def on() -> bool:
    """The stored choice; anything but "on" (including no row, or an unreadable
    database) is off."""
    try:
        row = _row()
    except Exception as exc:
        log.error("member_access: settings unreadable (%s); members' email and calendar read as off",
                  type(exc).__name__)
        _bump("member_access_unreadable")
        return False
    if row and row["value"] not in ("on", "off"):
        log.error("member_access: stored %s=%r is not on/off; reading it as off", KEY, row["value"])
        _bump("member_access_invalid")
    return bool(row) and row["value"] == "on"


def supported() -> bool:
    """The skills checkout reads the switch from the team file, and the app
    writes one. Without both, turning it on would change nothing the gateway
    enforces."""
    from . import accounts  # noqa: PLC0415
    if accounts.team_file() is None:
        return False
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))
    import identity  # noqa: PLC0415
    return hasattr(identity, "members_email_calendar")


def settings() -> Dict[str, Any]:
    row = None
    try:
        row = _row()
    except Exception:
        pass
    return {KEY: on(), "supported": supported(),
            "updated_by": row["updated_by"] if row else None,
            "updated_at": row["updated_at"] if row else None}


def set_on(value: bool, by: Optional[str]) -> Dict[str, Any]:
    from . import accounts, threads  # noqa: PLC0415
    if value and not supported():
        _bump("member_access_on_refused_unsupported")
        raise NotSupported("Members' email and calendar can't be turned on for this account yet.")
    conn = threads._ensure()
    before = _row()

    def store(v: str, who: Optional[str], at: str) -> None:
        with conn:
            conn.execute(
                """INSERT INTO channel_settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                     updated_by = excluded.updated_by, updated_at = excluded.updated_at""",
                (KEY, v, who, at))

    store("on" if value else "off", by, _now())
    if not accounts.write_team_file():
        _bump("member_access_team_file_stale")
        log.error("member_access: %s=%s saved but the team file was not rewritten", KEY, value)
        if value:
            # On must reach the gateway or not happen at all.
            if before:
                store(before["value"], before["updated_by"], before["updated_at"])
            else:
                with conn:
                    conn.execute("DELETE FROM channel_settings WHERE key = ?", (KEY,))
            raise NotSupported("That change did not save. Try again.")
    _bump(f"member_access_set_{'on' if value else 'off'}")
    log.warning("member_access: %s set %s by %s", KEY, "on" if value else "off", by)
    return settings()
