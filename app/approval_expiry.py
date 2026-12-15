"""When a pending approval stops waiting.

Off (the default): 24 hours after it was filed, as before, whatever it is.

`app.approval_expiry_by_event.enabled`: an approval for an event at a set
time (a Google calendar insert or patch, or a producer's create_event with a
start) waits until that event has ended, then expires as "time passed".
Everything else waits until the owner approves or rejects it: sends,
documents, config changes, and a calendar hold whose title is a to-do ("Call
Steph back", "Sign DocuSign document for closing"), because a to-do is not
done just because its slot went by.

The approvals table needs an expires_at, so one that never expires stores
NEVER; the API shows it as no expiry.
"""
import logging
import re
import sys
from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

from . import config

log = logging.getLogger("app.approval_expiry")

LEGACY_TTL = timedelta(hours=24)
NEVER = datetime(9999, 12, 31, tzinfo=timezone.utc)
CALLBACK_WINDOW = timedelta(hours=24)
TIME_PASSED = "time_passed"
LABEL_TIME_PASSED = "Expired (time passed)"
LABEL_LEGACY = "Expired (not decided within 24 hours)"
LABEL_PLAIN = "Expired"

_TODO = re.compile(
    r"^\s*(?:call(?!\s+(?:with|w/)\b)|text|e-?mail|message|send|sign|review|follow[- ]?up|reply|respond|"
    r"submit|pay|file|finish|complete|prepare|draft|update|check|confirm|order|schedule|book|remind|"
    r"ask|tell|write|print|upload|request|look into|research|fix|renew|cancel|set up|reach out|"
    r"contact|share|forward|deliver|fill out|scan|approve|finalize|get back to|reschedule)\b", re.I)


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        pass


def on() -> bool:
    """`app.approval_expiry_by_event.enabled`, or `app.approval_rules.enabled`
    which takes it over. Off unless the tenant turned one on; unreadable is
    counted and treated as off (the 24-hour rule)."""
    from . import approval_rules  # noqa: PLC0415
    if approval_rules.on():
        return True
    try:
        if str(config.SHARED) not in sys.path:
            sys.path.insert(0, str(config.SHARED))
        import tenant_config  # noqa: PLC0415
        raw = tenant_config.get("app.approval_expiry_by_event", {}) or {}
    except Exception as exc:
        _bump("approval_expiry_setting_unreadable")
        log.error("approval_expiry: setting unreadable (%s); pending approvals expire after 24 hours",
                  type(exc).__name__)
        return False
    return isinstance(raw, dict) and raw.get("enabled") is True


def _parse(raw: Any, tz: str = "") -> Optional[datetime]:
    """An ISO datetime, or an all-day date read as the end of that day in tz."""
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            zone = ZoneInfo(tz) if tz else timezone.utc
            return datetime.combine(datetime.fromisoformat(s).date(), time.max, zone)
        moment = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, KeyError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=ZoneInfo(tz) if tz else timezone.utc)


def event(action: Any) -> Tuple[str, Optional[datetime], Optional[datetime]]:
    """(title, start, end) of the event an approval would put on a calendar;
    start is None when it is not an event at a set time."""
    if not isinstance(action, dict):
        return "", None, None
    if action.get("type") == "google" and action.get("api") == "calendar" \
            and action.get("method") in ("events.insert", "events.patch"):
        body = (action.get("params") or {}).get("body") or {}
        start, end = body.get("start") or {}, body.get("end") or {}
        tz = str(start.get("timeZone") or end.get("timeZone") or "")
        all_day_end = None
        if end.get("date") and not end.get("dateTime"):
            # Google's all-day end date is exclusive: the event is over when it begins.
            all_day_end = _parse(end.get("date"), tz)
            all_day_end = all_day_end - timedelta(days=1) if all_day_end else None
        return (str(body.get("summary") or ""),
                _parse(start.get("dateTime") or start.get("date"), tz),
                _parse(end.get("dateTime"), tz) or all_day_end)
    if action.get("action") == "create_event":
        return str(action.get("title") or ""), _parse(action.get("start")), _parse(action.get("end"))
    return "", None, None


def is_todo(title: str) -> bool:
    return bool(_TODO.match(title or ""))


def due(action: Any, created_at: datetime, by_event: bool) -> Optional[datetime]:
    """When this approval expires, or None for never."""
    if not by_event:
        return created_at + LEGACY_TTL
    title, start, end = event(action)
    if start is None or is_todo(title):
        return None
    return max(end or start, start)


def stored(when: Optional[datetime]) -> datetime:
    return when or NEVER


def shown(expires_at: Optional[datetime]) -> Optional[datetime]:
    """What the API reports: no expiry for NEVER."""
    if expires_at is None or expires_at.year >= NEVER.year:
        return None
    return expires_at


def callback_expiry(expires_at: Optional[datetime], now: datetime) -> datetime:
    """A signed callback needs an end; one for an approval that never expires
    is good for a day and is re-issued every time the queue is read."""
    return shown(expires_at) or now + CALLBACK_WINDOW


def label(status: str, decision: Optional[Dict[str, Any]], plain: bool = False) -> str:
    """`plain` (approval_rules): an approval nobody reviewed in time is just "Expired"."""
    if status == "approved":
        return "Approved"
    if status == "rejected":
        return "Rejected"
    if status == "expired":
        if plain:
            return LABEL_PLAIN
        return LABEL_TIME_PASSED if (decision or {}).get("expiry") == TIME_PASSED else LABEL_LEGACY
    return ""
