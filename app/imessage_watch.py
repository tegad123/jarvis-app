"""Turn Spencer's new texts into tasks and calendar holds, the way new email does.

Something he has to do at a set day and clock time goes on his calendar (it
waits in Approvals). Something he has to do with no set time goes on his task
list. Codes, machine texts, chit-chat, and things done within the next hour or
two ("call you back in 5", "on my way") are dropped. Nothing is sent back into
the thread.

A calendar hold needs the model to have found an appointment AND the new text
to carry a time, a day, or a confirmation; an old time earlier in the thread
does not make a new hold. An item already on the list, or an appointment
already filed for about the same time, is not filed again.

The first run records whatever is already synced and leaves it alone.
"""

import logging
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from . import broker, config, tasks_store
from .appointment_time import as_chicago, local_label, resolve_appointment
from .inbox_watch import _when, parse_plan

log = logging.getLogger("app.imessage_watch")

TICK_SECONDS = 45
FIRST_TICK_SECONDS = 25
PERSON = "owner"
_TAPBACK = re.compile(r"^(Liked|Loved|Disliked|Laughed at|Emphasized|Questioned) ", re.I)
_CLOCK = re.compile(
    r"\b(\d{1,2}:\d{2}\s*([ap]\.?m\.?)?|\d{1,2}\s*[ap]\.?m\b\.?|noon|midnight|o'clock)", re.I)
_DAY = re.compile(
    r"\b(today|tonight|tomorrow|tmrw?|mon(day)?|tues?(day)?|wed(nesday)?|thu(rs?)?(day)?|"
    r"fri(day)?|sat(urday)?|sun(day)?|next week|this week|\d{1,2}/\d{1,2})\b", re.I)
_CONFIRM = re.compile(
    r"\b(see you|works|confirm(ed)?|booked|scheduled|i'?ll be there|we'?re on|sounds good|"
    r"perfect|yes|yep|deal|locked in)\b", re.I)
# Another person's text is read only when it asks Spencer for something or
# names an appointment or a real clock time. "Ok" and "lol" are not read.
_ASK = re.compile(
    r"\b(can you|could you|would you|will you|please|pls|need you to|remind(er)?|don'?t forget|"
    r"make sure|to-?do|list items|send (me|over|it|the)|sign|approve|call me|meet(ing)?|"
    r"appointment|inspection|showing|closing|walk-?through)\b", re.I)
# Spencer saying he is doing it right now: done before a list could help.
_RIGHT_NOW = re.compile(
    r"\b(call(ing)? (you|u) (back|right back|in a (sec|bit|min(ute)?)|soon|now)|call you back|"
    r"about to call|calling (you|him|her|them|now)|i'?m calling|in (a )?(\d+|few|couple( of)?) ?"
    r"(min|mins|minutes)\b|give me \d+|otw|omw|on my way|on the way|pulling up|heading (out|over|there|to)|"
    r"be there in|leaving (now|soon)|getting in (the )?car|going in|order a car now)", re.I)
_RIGHT_NOW_TASK = re.compile(
    r"^(call|text|message|head|go|drive|meet|join|pass by|come by|vacate|order|leave|pick up)\b", re.I)
_ONLY_LINK = re.compile(r"^\s*(https?://\S+\s*)+$")
_SMALL_HOURS_OK = re.compile(r"\b\d{1,2}(:\d{2})?\s*a\.?m\b|midnight", re.I)
_STOP = frozenset(
    "a an the to and of for with on at in my me i is be will about re get it this that from by "
    "up out his her their our your spencer".split())
TASK_WINDOW = timedelta(days=7)
CALENDAR_WINDOW = timedelta(days=14)
SAME_TIME = timedelta(minutes=60)
FURTHEST = timedelta(days=90)
NOW_ISH = timedelta(minutes=15)
_HEDGE = re.compile(
    r"\?|\b(maybe|might|probably|prob|possibly|around|ish|tentative(ly)?|or so|tbd|tba|"
    r"if (that|it) works|let me (check|confirm|see)|not sure|depends)\b|"
    r"\d\s*(-|to|or)\s*\d{1,2}(:\d{2})?\s*([ap]\.?m)?\b", re.I)
_PROMPT = (
    "You read one new text message from Spencer's phone. Spencer is the person marked me. "
    "Reply with JSON only, no markdown. "
    'Shape: {"tasks":[{"title":"","deadline":""}],"calendar":null}. '
    "Most texts need nothing: greetings, thanks, banter, social chat, codes, ads, delivery and "
    "bank notices, and anything Spencer is doing right now or within the next hour or two "
    "(call you back, on my way, give me 5, heading out). For those return no tasks and no calendar. "
    "calendar is for an appointment Spencer himself will attend at a specific day AND clock time: "
    "a meeting, call, showing, inspection, closing, walk-through, or similar. The new message must "
    "set, confirm, or accept that time; a time that only appears in older messages is not a new "
    "appointment. calendar is an object with title, start, end, and attendees. "
    "The calendar title says what it is, where, and with whom when the messages say so "
    "(Showing at 934 Dorothy St with Jena); never just Appointment or Meeting. "
    "Resolve today, tonight, tomorrow, tomorrow night, a weekday, or 'next <weekday>' "
    "against the timestamp of the message that says them (shown with each message). "
    "A clock time in the new message combines with a day stated in a recent message. "
    "start and end are ISO 8601 datetimes with the America/Chicago offset. "
    "end is one hour after start unless the messages say otherwise. "
    "attendees are email addresses actually written in the messages. "
    "If the time or the day is missing, calendar is null. Do not invent a time or a date. "
    "tasks are concrete things Spencer has to do later with no set clock time: what he says he "
    "will do or needs to do, or a specific request addressed to him that he has to act on. "
    "A short agreement such as ok or yes counts only when the recent messages asked him for "
    "something specific, and then the task is that thing. Anything that went in calendar is "
    "not also a task. Do not repeat anything listed under Already filed. "
    "A title is a short imperative with the names, addresses, or documents it is about. "
    "deadline is YYYY-MM-DD when a date is stated, else empty."
)


def _ledger() -> sqlite3.Connection:
    path = config.HERMES_HOME / "state" / "jarvis_imessage_log.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS seen (
            guid TEXT PRIMARY KEY, status TEXT NOT NULL, task_ids TEXT, note TEXT, created_at TEXT NOT NULL)"""
    )
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS filed_events (
            guid TEXT NOT NULL, chat TEXT, title TEXT, start TEXT NOT NULL, created_at TEXT NOT NULL)"""
    )
    conn.commit()
    return conn


def _count(name: str) -> None:
    from . import threads
    threads.bump_counter(name)


def _seen(guid: str) -> bool:
    return _ledger().execute("SELECT 1 FROM seen WHERE guid=?", (guid,)).fetchone() is not None


def _mark(guid: str, status: str, task_ids: str = "", note: str = "") -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn = _ledger()
    conn.execute(
        """INSERT INTO seen (guid, status, task_ids, note, created_at) VALUES (?,?,?,?,?)
           ON CONFLICT(guid) DO UPDATE SET status=excluded.status, task_ids=excluded.task_ids, note=excluded.note""",
        (guid, status, task_ids, note[:300], now),
    )
    conn.commit()


def _meta(key: str) -> str:
    row = _ledger().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return str(row["value"]) if row and row["value"] else ""


def _set_meta(key: str, value: str) -> None:
    conn = _ledger()
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()


def _guids() -> List[str]:
    from . import imessage
    return [str(r["guid"]) for r in imessage._db().execute(
        "SELECT guid FROM imessages WHERE person_key=?", (PERSON,))]


def _rows(since: str = "") -> List[sqlite3.Row]:
    from . import imessage
    sql = "SELECT guid, chat, sender, is_from_me, sent_at, text_cipher FROM imessages WHERE person_key=?"
    args: List[Any] = [PERSON]
    if since:
        sql += " AND sent_at>=?"
        args.append(since)
    sql += " ORDER BY sent_at"
    return list(imessage._db().execute(sql, args))


def _text(cipher: bytes) -> str:
    from . import imessage
    return imessage._fernet().decrypt(cipher).decode()


def _context(chat: str, sent_at: str) -> str:
    from . import imessage
    f = imessage._fernet()
    rows = imessage._db().execute(
        """SELECT sender, is_from_me, sent_at, text_cipher FROM imessages
           WHERE person_key=? AND chat=? AND sent_at<? ORDER BY sent_at DESC LIMIT 6""",
        (PERSON, chat, sent_at),
    ).fetchall()
    lines = []
    for row in reversed(rows):
        who = "me" if row["is_from_me"] else (row["sender"] or "them")
        try:
            body = f.decrypt(row["text_cipher"]).decode()
            when = local_label(datetime.fromisoformat(str(row["sent_at"])))
        except Exception:
            continue
        lines.append(f"[{when}] {who}: {body[:500]}")
    return "\n".join(lines)


def _prior(chat: str, sent_at: str) -> List[tuple]:
    """Recent texts in this chat, oldest last, each with its own timestamp."""
    from . import imessage
    fernet = imessage._fernet()
    rows = imessage._db().execute(
        """SELECT is_from_me, sender, sent_at, text_cipher FROM imessages
           WHERE person_key=? AND chat=? AND sent_at<? ORDER BY sent_at DESC LIMIT 6""",
        (PERSON, chat, sent_at),
    ).fetchall()
    out = []
    for row in rows:
        try:
            body = fernet.decrypt(row["text_cipher"]).decode()
            moment = datetime.fromisoformat(str(row["sent_at"]))
        except Exception:
            continue
        who = "me" if row["is_from_me"] else (row["sender"] or "them")
        out.append((f"{who}: {body}", moment))
    return out


_GENERIC_TITLE = re.compile(
    r"^\s*(appointment|appt|meeting|meet|event|call|invite|invitation|calendar( event| hold)?|hold|"
    r"reminder|plans?|busy|tbd)?\s*[.!]?\s*$", re.I)
_KIND = re.compile(
    r"\b(showing|inspection|closing|walk-?through|appraisal|open house|listing appointment|signing|"
    r"photos?|photo shoot|meeting|call|dinner|lunch|breakfast|coffee|drinks|massage|haircut|"
    r"doctor|dentist|tour|site visit|property visit|consultation|interview)\b", re.I)
_NOT_STREET = (r"(?!(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun|Today|Tomorrow|Tonight|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|"
               r"Sep|Oct|Nov|Dec|Am|Pm|Min|Hour|Day|Week|People|Guests|With|At|For|And|Or|To)[a-z]*\b)")
_ADDRESS = re.compile(
    r"(?<![:\d/.$])\b\d{2,6}\s+(?:[NSEW]\.?\s+)?" + _NOT_STREET +
    r"(?:[A-Z][a-z]+|\d+(?:st|nd|rd|th))(?:\s+" + _NOT_STREET + r"[A-Z][a-z]+){0,2}\.?\b")
_WITH = re.compile(r"\bwith\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)")
_NOT_NAMES = frozenset("I You Me Us Them Him Her The A An My Your Our Their Spencer".split())


def generic_title(title: str) -> bool:
    return bool(_GENERIC_TITLE.match(title or ""))


def meaningful_title(title: str, task_titles: List[str], text: str) -> str:
    """The model's title when it names something; otherwise a task title from
    the same text, otherwise what, where and with whom the text itself says.
    "Appointment" only when the text names none of those."""
    if not generic_title(title):
        return title.strip()
    for t in task_titles:
        if t and not generic_title(t):
            return t.strip()
    kind = _KIND.search(text or "")
    where = _ADDRESS.search(text or "")
    who = next((m.group(1) for m in _WITH.finditer(text or "")
                if m.group(1).split()[0] not in _NOT_NAMES), "")
    if not (kind or where or who):
        return (title or "").strip() or "Appointment"
    head = kind.group(1).capitalize() if kind else ((title or "").strip().capitalize() or "Appointment")
    return head + (f" at {where.group(0).rstrip('.')}" if where else "") + (f" with {who}" if who else "")


def _tokens(title: str) -> set:
    return {w for w in re.findall(r"[a-z0-9']+", (title or "").lower()) if w not in _STOP}


def similar(a: str, b: str) -> float:
    """Word overlap of two titles, 0..1. A short title wholly inside a longer
    one counts as the same item."""
    x, y = _tokens(a), _tokens(b)
    if not x or not y:
        return 0.0
    small, big = (x, y) if len(x) <= len(y) else (y, x)
    if len(small) >= 3 and small <= big:
        return 1.0
    return len(x & y) / len(x | y)


def _anchored(text: str) -> bool:
    """The new text itself sets or accepts a time."""
    return bool(_CLOCK.search(text) or _DAY.search(text) or _CONFIRM.search(text))


def _complete_plan(plan: Dict[str, Any], text: str, sent_at: str, prior: List[tuple]) -> Dict[str, Any]:
    """Keep a calendar hold only when the model found an appointment (or an
    item to do) and the new text carries its time; fill the start from the
    thread when the day was said earlier. A time that only appears in older
    messages never makes a hold on its own."""
    existing = plan.get("calendar") if isinstance(plan.get("calendar"), dict) else None
    titles = [task["title"] for task in plan.get("tasks") or []]
    if existing is None:
        if not (titles and _CLOCK.search(text)):
            plan["calendar"] = None
            return plan
        existing = {"title": titles[0], "start": "", "end": "", "attendees": []}
        plan["calendar"] = existing
    if not _anchored(text):
        _count("imessage_calendar_unanchored_dropped")
        log.info("imessage_watch: left a calendar hold off; the new text sets no time")
        plan["calendar"] = None
        return plan
    try:
        moment = datetime.fromisoformat(sent_at)
    except ValueError:
        moment = None
    if not _when(str(existing.get("start") or "")):
        names = [str(existing.get("title") or "")] + titles
        span = resolve_appointment(text, moment, prior, names) if moment else None
        if not span:
            plan["calendar"] = None
            return plan
        existing["start"], existing["end"] = span[0].isoformat(), span[1].isoformat()
    start_iso = _when(str(existing.get("start") or ""))
    if start_iso and not _when(str(existing.get("end") or "")):
        existing["end"] = (datetime.fromisoformat(start_iso) + timedelta(hours=1)).isoformat()
    named = meaningful_title(str(existing.get("title") or ""), titles, text)
    if generic_title(str(existing.get("title") or "")):
        _count("imessage_calendar_title_filled" if not generic_title(named) else "imessage_calendar_title_generic")
    existing["title"] = named[:200]
    if start_iso:
        day = as_chicago(datetime.fromisoformat(start_iso)).date().isoformat()
        for task in plan.get("tasks") or []:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", task.get("deadline") or ""):
                task["deadline"] = day
    return plan


def _sane_start(start_iso: str, text: str, now: Optional[datetime] = None) -> str:
    """Why this start cannot be right, or "" when it can."""
    now = now or datetime.now(timezone.utc)
    start = datetime.fromisoformat(start_iso)
    if start < now - timedelta(minutes=5):
        return "past"
    if start > now + FURTHEST:
        return "too far out"
    if as_chicago(start).hour < 6 and not _SMALL_HOURS_OK.search(text):
        return "small hours"
    return ""


def _keep_tasks(tasks: List[Dict[str, str]], text: str, from_me: bool,
                cal: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    out = []
    for task in tasks:
        title = task["title"]
        if cal and (similar(title, str(cal.get("title") or "")) >= 0.5 or _CLOCK.search(title)):
            _count("imessage_task_folded_into_calendar")
            continue
        if from_me and _RIGHT_NOW.search(text) and _RIGHT_NOW_TASK.match(title):
            _count("imessage_task_right_now_dropped")
            log.info("imessage_watch: left a right-now item off the list")
            continue
        out.append(task)
    return out


def todo_to_task(plan: Dict[str, Any], counter_prefix: str) -> Dict[str, Any]:
    """Under approval_rules a calendar item whose title is a to-do ("Call Steph
    back") is a task due that day, its time in the title, not an event."""
    from . import approval_expiry, approval_rules  # noqa: PLC0415
    cal = plan.get("calendar") if isinstance(plan.get("calendar"), dict) else None
    if not cal or not approval_expiry.is_todo(str(cal.get("title") or "")) or not approval_rules.on():
        return plan
    title = str(cal.get("title") or "").strip()
    start = _when(str(cal.get("start") or ""))
    deadline = ""
    if start:
        local = as_chicago(datetime.fromisoformat(start))
        deadline = local.date().isoformat()
        if not _CLOCK.search(title):
            title = f"{title} at {local.strftime('%I:%M %p').lstrip('0')}"
    tasks = [t for t in plan.get("tasks") or [] if similar(str(t.get("title") or ""), title) < 0.5]
    plan["tasks"] = tasks + [{"title": title[:200], "deadline": deadline}]
    plan["calendar"] = None
    _count(f"{counter_prefix}_todo_with_time_to_task")
    log.info("%s: a to-do with a time went on the task list instead of the calendar", counter_prefix)
    return plan


def _recent_task_titles(now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    since = (now - TASK_WINDOW).isoformat()
    return [t for t in tasks_store.created_since(since) if (t.get("assignee") or "") == PERSON]


def _duplicate_task(title: str, recent: List[Dict[str, Any]]) -> bool:
    return any(similar(title, str(t.get("title") or "")) >= 0.6 for t in recent)


def _filed_calendar(now: Optional[datetime] = None) -> List[Dict[str, str]]:
    """Calendar holds from texts and mail in the window: the watcher's own
    ledger plus the Approvals queue, which also holds ones filed before the
    ledger existed."""
    now = now or datetime.now(timezone.utc)
    since = now - CALENDAR_WINDOW
    out = [{"chat": r["chat"] or "", "title": r["title"] or "", "start": r["start"]}
           for r in _ledger().execute(
               "SELECT chat, title, start FROM filed_events WHERE created_at >= ?", (since.isoformat(),))]
    try:
        from . import platform_store
        rows = platform_store.recent_skill_approvals(["imessage", "inbox"], since)
    except Exception as exc:
        _count("imessage_calendar_dedupe_unavailable")
        log.warning("imessage_watch: Approvals could not be read for duplicates (%s); "
                    "checking this watcher's own ledger only", type(exc).__name__)
        return out
    for row in rows:
        action = row.get("action_json") or {}
        if isinstance(action, str):
            try:
                import json
                action = json.loads(action)
            except ValueError:
                continue
        body = ((action.get("params") or {}).get("body") or {}) if isinstance(action, dict) else {}
        start = ((body.get("start") or {}).get("dateTime")) or ""
        if not start:
            continue
        desc = str(body.get("description") or "")
        out.append({"chat": desc.split("chat:", 1)[1].strip() if "chat:" in desc else "",
                    "title": str(body.get("summary") or ""), "start": start})
    return out


def _duplicate_calendar(chat: str, title: str, start_iso: str, filed: List[Dict[str, str]]) -> bool:
    start = datetime.fromisoformat(start_iso)
    for item in filed:
        when = _when(item.get("start") or "")
        if not when or abs(datetime.fromisoformat(when) - start) > SAME_TIME:
            continue
        if (chat and item.get("chat") == chat) or similar(title, item.get("title") or "") >= 0.34:
            return True
    return False


def _extract(chat: str, new_text: str, prior: str, from_me: bool, sent_at: str = "",
             already: str = "") -> Dict[str, Any]:
    key = os.environ.get("API_SERVER_KEY", "")
    if not key:
        raise RuntimeError("no model key")
    who = "me" if from_me else "someone else"
    when = ""
    try:
        when = local_label(datetime.fromisoformat(sent_at))
    except ValueError:
        when = sent_at
    payload = {
        "model": "claude-sonnet-5-5",
        "max_tokens": 700,
        "system": _PROMPT,
        "messages": [{"role": "user", "content":
                      f"Chat: {chat}\nNew message local time: {when}\n\n"
                      f"Already filed:\n{already[:2000] or '(nothing)'}\n\n"
                      f"Recent messages:\n{prior[:6000]}\n\nNew message from {who}:\n{new_text[:2000]}"}],
    }
    resp = httpx.post(
        "http://127.0.0.1:8810/api/model/anthropic/v1/messages",
        json=payload,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    parts = [b.get("text") or "" for b in data.get("content") or [] if isinstance(b, dict)]
    return parse_plan("".join(parts))


def _already(chat: str, recent: List[Dict[str, Any]], filed: List[Dict[str, str]]) -> str:
    """What is already on the list from this chat, for the model to not repeat."""
    lines = [f"- task: {t.get('title')}" for t in recent if chat and (t.get("detail") or "").endswith(chat)]
    for item in filed:
        if chat and item.get("chat") == chat:
            when = _when(item.get("start") or "")
            label = local_label(datetime.fromisoformat(when)) if when else ""
            lines.append(f"- calendar: {item.get('title')} ({label})")
    return "\n".join(lines[-20:])


def _add_tasks(guid: str, chat: str, tasks: List[Dict[str, str]],
               recent: Optional[List[Dict[str, Any]]] = None) -> List[str]:
    from . import approval_rules  # noqa: PLC0415
    review = approval_rules.on()
    ids = []
    recent = list(recent or [])
    for i, task in enumerate(tasks):
        if _duplicate_task(task["title"], recent):
            _count("imessage_task_duplicate_skipped")
            log.info("imessage_watch: an item from a text is already on the list; not filed again")
            continue
        deadline = task["deadline"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", task["deadline"]) else None
        try:
            row = tasks_store.create(
                task["title"], "jarvis", source="chat", assignee="owner",
                detail=f"From Spencer's texts, chat: {chat}"[:2000],
                deadline=deadline, source_ref=guid, external_ref=f"imessage:{guid}:{i}",
                private=True, source_owner=PERSON, needs_review=review,
            )
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                continue
            log.error("imessage_watch: task was not filed (%s)", type(exc).__name__)
            continue
        ids.append(row["task_id"])
        recent.append({"title": task["title"], "detail": f"From Spencer's texts, chat: {chat}"})
    return ids


def auto_add_on() -> bool:
    """`app.calendar_auto_add.enabled`: a hold that passes every check goes
    straight onto Spencer's own calendar. Off unless the tenant turned it on,
    or turned on `app.approval_rules`, which takes it over."""
    from . import approval_rules  # noqa: PLC0415
    if approval_rules.on():
        return True
    try:
        if str(config.SHARED) not in sys.path:
            sys.path.insert(0, str(config.SHARED))
        import tenant_config  # noqa: PLC0415
        raw = tenant_config.get("app.calendar_auto_add", {}) or {}
    except Exception as exc:
        _count("imessage_calendar_auto_setting_unreadable")
        log.error("imessage_watch: calendar_auto_add unreadable (%s); invites wait in Approvals",
                  type(exc).__name__)
        return False
    return isinstance(raw, dict) and raw.get("enabled") is True


def _event_start(ev: Dict[str, Any]) -> Optional[datetime]:
    raw = str(((ev or {}).get("start") or {}).get("dateTime") or "")
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None
    except ValueError:
        return None


TENTATIVE_WHY = {
    "someone else's text": "someone else set the time",
    "the clock time is not in the new text": "the time came from earlier in the thread",
    "tentative wording": "the message hedges on it",
    "the time reads two ways": "the time reads two ways",
    "calendar could not be checked": "the calendar could not be checked for clashes",
    "something else is on the calendar then": "something else is on the calendar then",
}


def auto_verdict(title: str, start_iso: str, text: str, from_me: bool, sent_at: str = "",
                 prior: Optional[List[tuple]] = None, now: Optional[datetime] = None) -> Tuple[str, str]:
    """For a hold that already passed the plausibility, anchoring and 14-day
    checks: ("add", "") to put it on the calendar now, ("drop", why) to file
    nothing, ("hold", why) to leave it in Approvals. Anything not plainly one
    appointment at one stated time is held."""
    now = now or datetime.now(timezone.utc)
    start = datetime.fromisoformat(start_iso)
    if start <= now + NOW_ISH:
        return "drop", "starts now or has started"
    if not from_me:
        return "hold", "someone else's text"
    if not _CLOCK.search(text):
        return "hold", "the clock time is not in the new text"
    if _HEDGE.search(text):
        return "hold", "tentative wording"
    try:
        span = resolve_appointment(text, datetime.fromisoformat(sent_at), prior or [], [title])
    except (TypeError, ValueError):
        span = None
    if span and abs(span[0] - start) > timedelta(minutes=30):
        return "hold", "the time reads two ways"
    try:
        events = broker.person_calendar_events(
            PERSON, (start - SAME_TIME).isoformat(), (start + SAME_TIME).isoformat())
    except Exception as exc:
        _count("imessage_calendar_auto_check_failed")
        log.warning("imessage_watch: Spencer's calendar could not be checked (%s); the invite waits in Approvals",
                    type(exc).__name__)
        return "hold", "calendar could not be checked"
    for ev in events:
        if similar(title, str(ev.get("summary") or "")) >= 0.34:
            return "drop", "already on the calendar"
    for ev in events:
        when = _event_start(ev)
        if when and abs(when - start) <= timedelta(minutes=5):
            return "hold", "something else is on the calendar then"
    return "add", ""


def _calendar(guid: str, chat: str, cal: Optional[Dict[str, Any]], text: str = "",
              filed: Optional[List[Dict[str, str]]] = None, from_me: bool = False,
              sent_at: str = "", prior: Optional[List[tuple]] = None) -> str:
    if not cal:
        return ""
    start = _when(str(cal.get("start") or ""))
    if not start:
        return ""
    why = _sane_start(start, text)
    if why:
        _count("imessage_calendar_implausible_dropped")
        log.info("imessage_watch: left a calendar hold off (%s)", why)
        return ""
    title = meaningful_title(str(cal.get("title") or ""), [], text)[:200]
    if _duplicate_calendar(chat, title, start, filed if filed is not None else _filed_calendar()):
        _count("imessage_calendar_duplicate_skipped")
        log.info("imessage_watch: that appointment is already filed; not filed again")
        return "duplicate"
    from . import approval_rules  # noqa: PLC0415
    rules = approval_rules.on()
    verdict, reason = ("hold", "")
    auto = auto_add_on()
    if auto:
        verdict, reason = auto_verdict(title, start, text, from_me, sent_at, prior)
        if verdict == "drop":
            _count("imessage_calendar_auto_dropped")
            log.info("imessage_watch: left a calendar hold off (%s)", reason)
            return "duplicate" if reason == "already on the calendar" else ""
    end = _when(str(cal.get("end") or ""))
    if not end:
        end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
    body = {
        "summary": title,
        "description": f"From Spencer's texts, chat: {chat}"[:2000],
        "start": {"dateTime": start, "timeZone": "America/Chicago"},
        "end": {"dateTime": end, "timeZone": "America/Chicago"},
    }
    params: Dict[str, Any] = {"calendarId": "primary", "body": body}
    if rules and verdict == "hold":
        approval_rules.mark_tentative(params, TENTATIVE_WHY.get(reason, reason))
    status, content = broker.gate_google(
        "calendar", "v3", "events.insert", params,
        {"run": "", "session": "", "task": "", "skill": "imessage", "source": f"imessage:{guid}"},
        person="owner",
    )
    if rules:
        if status == 200 or content.get("error") == "approval_required":
            conn = _ledger()
            conn.execute("INSERT INTO filed_events (guid, chat, title, start, created_at) VALUES (?,?,?,?,?)",
                         (guid, chat, title, start, datetime.now(timezone.utc).isoformat()))
            conn.commit()
        if status == 200:
            _count("imessage_calendar_rules_added")
            log.info("imessage_watch: invite went onto Spencer's calendar%s",
                     " as tentative" if verdict == "hold" else "")
            return "calendar added"
        if content.get("error") == "approval_required":
            _count("imessage_calendar_rules_held_by_policy")
            log.warning("imessage_watch: a calendar add waited in Approvals although approval_rules is on "
                        "(a policy asks for it)")
            return "calendar"
        _count("imessage_calendar_rules_failed")
        log.error("imessage_watch: calendar add failed (%s)", content.get("error") or status)
        return ""
    if status == 200 or content.get("error") == "approval_required":
        log.info("imessage_watch: calendar invite for a text is %s", "on the calendar" if status == 200 else "waiting in Approvals")
        conn = _ledger()
        conn.execute("INSERT INTO filed_events (guid, chat, title, start, created_at) VALUES (?,?,?,?,?)",
                     (guid, chat, title, start, datetime.now(timezone.utc).isoformat()))
        conn.commit()
        if status == 200 or not auto:
            return "calendar"
        if verdict != "add" or not content.get("approval_id"):
            _count("imessage_calendar_auto_held")
            log.info("imessage_watch: invite left in Approvals (%s)", reason or "no approval to answer")
            return "calendar"
        from . import approvals
        try:
            out = approvals.auto_approve_calendar(str(content["approval_id"]))
        except Exception as exc:
            _count("imessage_calendar_auto_failed")
            log.error("imessage_watch: invite could not be added automatically (%s); it waits in Approvals",
                      type(exc).__name__)
            return "calendar"
        if out.get("state") == "executed":
            _count("imessage_calendar_auto_added")
            log.info("imessage_watch: invite went straight onto Spencer's calendar")
            return "calendar added"
        _count("imessage_calendar_auto_failed")
        log.error("imessage_watch: invite was approved automatically but not created (%s)",
                  out.get("reason") or out.get("state"))
        return "calendar"
    log.error("imessage_watch: calendar was not filed (%s)", content.get("error") or status)
    return ""


def _handle(row: sqlite3.Row) -> None:
    guid = str(row["guid"])
    try:
        text = _text(row["text_cipher"]).strip()
    except Exception as exc:
        log.error("imessage_watch: could not read a text (%s)", type(exc).__name__)
        _mark(guid, "failed", note="could not read")
        return
    if not text or _TAPBACK.match(text):
        _mark(guid, "skipped", note="not a commitment")
        return
    from . import text_followup
    from_me = bool(row["is_from_me"])
    if text_followup.is_code(text) or (
            not from_me and text_followup.is_automated(str(row["sender"] or ""), text, str(row["chat"] or ""))):
        _mark(guid, "skipped", note="automated text")
        return
    if _ONLY_LINK.match(text) or not re.sub(r"[\uFFFC\s]", "", text):
        _mark(guid, "skipped", note="not a commitment")
        return
    if not from_me and not (_ASK.search(text) or _CLOCK.search(text)):
        _mark(guid, "skipped", note="not from Spencer")
        return
    chat = str(row["chat"] or "")
    sent_at = str(row["sent_at"] or "")
    prior = _prior(chat, sent_at)
    recent = _recent_task_titles()
    filed = _filed_calendar()
    try:
        plan = _extract(chat, text, _context(chat, sent_at), from_me, sent_at, _already(chat, recent, filed))
    except Exception as exc:
        log.error("imessage_watch: could not read what the text committed to (%s)", type(exc).__name__)
        _mark(guid, "failed", note="could not read the commitment")
        return
    plan = _complete_plan(plan, text, sent_at, prior)
    plan = todo_to_task(plan, "imessage")
    cal = _calendar(guid, chat, plan["calendar"], text, filed, from_me, sent_at, prior)
    kept = _keep_tasks(plan["tasks"], text, from_me, plan["calendar"])
    task_ids = _add_tasks(guid, chat, kept, recent)
    note = []
    if task_ids:
        note.append(f"{len(task_ids)} task(s)")
    if cal == "calendar":
        note.append("calendar")
    elif cal == "calendar added":
        note.append("added to calendar")
    elif cal == "duplicate":
        note.append("calendar already filed")
    _mark(guid, "handled", task_ids=",".join(task_ids), note=", ".join(note) or "nothing to file")
    if task_ids or cal in ("calendar", "calendar added"):
        log.info("imessage_watch: filed %s from a text in %s", ", ".join(note), chat[:80] or "a chat")


def tick() -> None:
    cutoff = _meta("watermark")
    if not cutoff:
        present = _guids()
        now = datetime.now(timezone.utc).isoformat()
        conn = _ledger()
        conn.executemany(
            "INSERT INTO seen (guid, status, task_ids, note, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(guid) DO NOTHING",
            [(guid, "seeded", "", "", now) for guid in present],
        )
        conn.commit()
        _set_meta("watermark", now)
        log.info("imessage_watch: left %d texts already on the Mac alone; only new ones are read", len(present))
        return
    fresh = [row for row in _rows(cutoff) if not _seen(str(row["guid"]))]
    for row in fresh[:5]:
        arrived = str(row["sent_at"] or "")
        if arrived < cutoff:
            _mark(str(row["guid"]), "seeded")
            continue
        try:
            _handle(row)
        except Exception as exc:
            log.error("imessage_watch: a text was not handled (%s)", type(exc).__name__)
            _mark(str(row["guid"]), "failed", note="handling failed")


def _loop() -> None:
    time.sleep(FIRST_TICK_SECONDS)
    while True:
        try:
            tick()
        except Exception as exc:
            log.exception("imessage_watch: tick failed (%s)", type(exc).__name__)
        time.sleep(TICK_SECONDS)


def start() -> None:
    threading.Thread(target=_loop, name="imessage-watch", daemon=True).start()
    log.info("imessage_watch: watching Spencer's texts for commitments")
