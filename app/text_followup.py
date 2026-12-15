"""Texts waiting for a reply, emailed to the person at set local times.

For each person with a Mac connected: every conversation (group chats too)
whose newest message is from someone else, older than `older_than_hours` and
newer than `lookback_days`. At each of `times_local` (the tenant's timezone)
the person gets one email: that list, or "you're all caught up". It comes
from their own Gmail to themselves (send_from: self, broker.send_to_self), or
from Jarvis's mailbox to their address (send_from: assistant,
broker.send_reminder_from_assistant) so it stays out of their Sent folder.
Machine notices and cold sales pitches are left off. A real person's text
stays, including a short "Ok" / "Thanks" / "Got it" and a photo with no caption.

app.text_followup in tenant config: {enabled, times_local, older_than_hours,
lookback_days, send_from}. Off unless enabled; send_from defaults to self.

ONE SLOT, NOT A BACKLOG: only the latest passed time is served, and not at
all once it is more than GRACE old (the app was down). Which slot each person
was served is a small JSON file beside the accounts database.
"""
import fcntl
import html
import json
import logging
import os
import re
import sys
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import accounts, broker, config, imessage
from . import threads as threads_mod

log = logging.getLogger("app.text_followup")

DEFAULTS = {"enabled": False, "times_local": ["07:00", "17:00"], "older_than_hours": 2, "lookback_days": 7,
            "send_from": "self"}
SEND_FROM = ("self", "assistant")
GRACE = timedelta(hours=2)
TICK_SECONDS = 300
FIRST_TICK_SECONDS = 60
MAX_LISTED = 40
LINE_CHARS = 140
STATE_PATH = accounts.DB_PATH.with_name("text_followup_state.json")


def _tc():
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))
    import tenant_config as tc  # noqa: PLC0415
    return tc


def settings() -> Dict[str, Any]:
    out = dict(DEFAULTS)
    try:
        raw = _tc().get("app.text_followup", {}) or {}
    except Exception as exc:
        threads_mod.bump_counter("text_followup_config_unreadable")
        log.error("text_followup: config unreadable (%s); reminders are off", type(exc).__name__)
        return {**out, "enabled": False}
    if isinstance(raw, dict):
        out.update({k: raw[k] for k in DEFAULTS if k in raw})
    if out["send_from"] not in SEND_FROM:
        threads_mod.bump_counter("text_followup_send_from_invalid")
        log.error("text_followup: send_from=%r is not self or assistant; sending from the person's own Gmail",
                  out["send_from"])
        out["send_from"] = "self"
    return out


def _zone() -> Tuple[Any, str]:
    try:
        name = _tc().timezone_name()
        return ZoneInfo(name), name
    except (ZoneInfoNotFoundError, ValueError, KeyError, Exception):
        threads_mod.bump_counter("text_followup_timezone_fallback")
        log.warning("text_followup: no usable tenant timezone; using UTC")
        return timezone.utc, "UTC"


def _slots(cfg) -> List[Tuple[int, int]]:
    out = []
    for item in cfg.get("times_local") or []:
        try:
            h, m = str(item).split(":")
            out.append((int(h), int(m)))
        except ValueError:
            continue
    return sorted(out)


def due_slot(now_local: datetime, cfg) -> Optional[datetime]:
    """The latest configured time that has passed, today or yesterday."""
    passed = [now_local.replace(year=d.year, month=d.month, day=d.day, hour=h, minute=m, second=0, microsecond=0)
              for d in (now_local.date(), now_local.date() - timedelta(days=1)) for h, m in _slots(cfg)]
    passed = [p for p in passed if p <= now_local]
    return max(passed) if passed else None


def label(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    return f"{hour}{'' if dt.minute == 0 else ':%02d' % dt.minute} {'AM' if dt.hour < 12 else 'PM'}"


# ── what is waiting ──────────────────────────────────────────────────────────

# Codes and bank warnings, whoever the sender claims to be. A saved person
# still gets these left off: they are the bank, not a reply.
_HARD_AUTO = re.compile(
    r"(verification code|security code|one[- ]time (code|pin|passcode)|"
    r"your (pin|code) is|code is\s*:?\s*\d{4,}|do not share this|"
    r"payment code|provide this pin|pick-?up w/?code|use code\s*\d{4,}|sign[- ]in code|"
    r"\b\d{4,8} is your\b|\bOTP\b)",
    re.I,
)
# Machine copy that is safe to drop from a number or a place-named contact
# ("CAR- Hanover BLVD", OpenTable) and unsafe to drop from a saved person
# ("your car will be ready" from Mike is a person; the same line from the
# valet booth is not).
_MACHINE_TEXT = re.compile(
    r"^\s*booked\s*:|your (?:car|vehicle) will be ready",
    re.I,
)
# Cold pitches and blasts. Only an unsaved number is judged by these.
# A saved person can talk about ARV or say "hop on a call" and stay listed.
_STRONG_PITCH = re.compile(
    r"off-?market[\s\S]{0,200}?(?:\bARV\b|want pics|asking \$)"
    r"|\bARV\b|wholesal(?:e|er|ing)|we buy (?:houses|homes)"
    r"|gutters?\s+(?:service|services|cleaning|installation|installs?|repair|guards?)"
    r"|reply\s+stop\b|reply\s+yes\s+for\b|opt-?\s?out|\bunsubscribe\b|open enrollment"
    r"|package ready|gopuff|luxer|driver is almost|your order"
    r"|how would you rate|rate our|%\s*off|black friday"
    r"|no code needed|election day|ballot box|bit\.ly/",
    re.I,
)
# "Hop on a call" is how cold outreach opens, and also how a real inspector
# or neighbor writes. The personal words keep the second kind.
_WEAK_PITCH = re.compile(
    r"\b(?:hop on a (?:quick )?call|jump on a (?:quick )?call)\b",
    re.I,
)
_PERSONAL_MATTER = re.compile(
    r"\b(?:inspections?|inspector|garage|birthday|rotary|neighbors?|neighbours?"
    r"|lockbox|showing|closing|amendment|driveway)\b",
    re.I,
)
# A whole message that is only a human acknowledgement, or only the
# attachment placeholder iMessage inserts (U+FFFC).
_ACK = re.compile(
    r"(?i)(?:thank you|thanks|thx|ty|got it|gotcha|okay|ok+(?:[\s,]+thanks?)?)[.!~?,]*"
)
_GUID_CHAT = re.compile(r"^[0-9a-fA-F]{32}$")
_STREET = re.compile(r"\b(?:BLVD|AVE|AVENUE|STREET|ROAD|DRIVE|LANE|PKWY|HWY|WAY)\b", re.I)
_BOT_NAME = re.compile(r"\b(?:opentable|open table)\b", re.I)


def _digit_len(value: str) -> int:
    compact = re.sub(r"[\s()+.-]", "", value or "")
    return len(compact) if compact.isdigit() else 0


def _is_short_code(value: str) -> bool:
    """3–6 digits: a carrier short code, not a person. 7–8 digits are not
    included; an account notice from one of those is matched by its text."""
    return 3 <= _digit_len(value) <= 6


def _is_guid(value: str) -> bool:
    return bool(_GUID_CHAT.fullmatch((value or "").strip()))


def _is_human_keep(text: str) -> bool:
    body = (text or "").strip()
    if not body:
        return False
    if "\uFFFC" in body and re.sub("[\uFFFC\\s]", "", body) == "":
        return True
    return bool(_ACK.fullmatch(body))


def _short_name(sender: str) -> str:
    """'Henry (+15555550141)' is Henry. A bare number stays a number."""
    sender = (sender or "").strip()
    m = re.fullmatch(r"(.+?)\s*\(([^()]*)\)", sender)
    if not m:
        return sender
    name, handle = m.group(1).strip(), m.group(2).strip()
    if name and ("@" in handle or _digit_len(handle) >= 7):
        return name
    return sender


def _saved_name(value: str) -> bool:
    """A Contacts label, not a phone number, a short code, or a group id."""
    value = (value or "").strip()
    if not value or _is_guid(value) or _is_short_code(value) or _digit_len(value) >= 7:
        return False
    if re.fullmatch(r"[+\d\s().-]+", value):
        return False
    return len(re.sub(r"[^A-Za-z]", "", value)) >= 2


def _business_label(value: str) -> bool:
    """A place or a bot saved in Contacts: 'CAR- Hanover BLVD', 'OpenTable'.
    '11 Tiel Way' and 'Cartier' are not this. The name is not enough to drop
    a text; it only stops the saved-person exemption."""
    name = _short_name(value)
    if re.match(r"(?i)^(?:car|valet|parking)\b", name):
        return True
    if _BOT_NAME.search(name):
        return True
    if _STREET.search(name):
        letters = re.sub(r"[^A-Za-z]", "", name)
        if len(letters) >= 4 and letters.isupper():
            return True
    return False


def _person(value: str) -> bool:
    return _saved_name(value) and not _business_label(value)


def _account_sender(value: str) -> bool:
    """7–8 digit sender. Long enough to be a person in some countries, so the
    text has to read as a carrier notice before it is dropped. An 'Ok' from
    one of these stays."""
    return _digit_len(value) in (7, 8)


def _account_notice(text: str) -> bool:
    return bool(re.search(
        r"(?:service|account|wireless).{0,60}(?:suspend|suspended|suspension|disconnected)"
        r"|(?:payment|bill).{0,40}past due|will be suspended",
        text or "", re.I | re.S))


def _is_pitch(text: str) -> bool:
    if _STRONG_PITCH.search(text or ""):
        return True
    if _WEAK_PITCH.search(text or "") and not _PERSONAL_MATTER.search(text or ""):
        return True
    return False


def is_code(text: str) -> bool:
    """A verification code or bank warning, even one Spencer forwarded himself."""
    return bool(_HARD_AUTO.search(text or ""))


def is_automated(sender: str, text: str, chat: str = "") -> bool:
    """True when this text is a machine notice or a cold pitch.

    A saved person stays, unless the text is a code or a bank warning.
    A place saved in Contacts ('CAR- Hanover BLVD') stays too, except the
    valet and reservation lines those booths send. An unknown 10-digit
    number is not spam by itself: an inspector, a neighbor, and a birthday
    note stay. Short replies and attachment-only notes stay, including from
    a number that is not a saved contact. A 3–6 digit short code does not.
    """
    body = text or ""
    who = sender or ""
    where = chat or ""
    short = _is_short_code(who) or _is_short_code(where)
    if _is_human_keep(body) and not short:
        return False
    if _HARD_AUTO.search(body):
        return True
    if _person(who) or (not who.strip() and _person(where)):
        return False
    if _business_label(who) or (not who.strip() and _business_label(where)):
        return bool(_MACHINE_TEXT.search(body))
    if short:
        return True
    if (_account_sender(who) or _account_sender(where)) and _account_notice(body):
        return True
    return bool(_MACHINE_TEXT.search(body) or _is_pitch(body))


def _format_participants(names: List[str]) -> str:
    if not names:
        return "Group chat"
    shown = names[:4]
    title = ", ".join(shown)
    extra = len(names) - len(shown)
    if extra:
        title += f" +{extra}"
    return title


def _participant_titles(person: str, guids: List[str]) -> Dict[str, str]:
    """Names of people who have texted in each unnamed group, newest first."""
    marks = ",".join("?" * len(guids))
    rows = imessage._db().execute(
        f"SELECT chat, sender, MAX(sent_at) AS last_at FROM imessages "
        f"WHERE person_key = ? AND chat IN ({marks}) AND is_from_me = 0 "
        f"AND sender IS NOT NULL AND sender != '' GROUP BY chat, sender",
        (person, *guids)).fetchall()
    by: Dict[str, List[Tuple[str, str]]] = {}
    for r in rows:
        by.setdefault(r["chat"], []).append((r["last_at"] or "", r["sender"] or ""))
    out = {}
    for chat, pairs in by.items():
        pairs.sort(reverse=True)
        names, seen = [], set()
        for _, sender in pairs:
            name = _short_name(sender)
            key = name.casefold()
            if not name or key in seen:
                continue
            seen.add(key)
            names.append(name)
        out[chat] = _format_participants(names)
    return out


def _relabel_groups(person: str, items: List[Dict[str, Any]]) -> None:
    """An unnamed group is stored under its 32-character id. Show the
    participants instead. The id stays the stored key; only the email changes."""
    guids = [it["chat"] for it in items if _is_guid(it.get("chat") or "")]
    if not guids:
        return
    try:
        titles = _participant_titles(person, guids)
    except Exception:
        threads_mod.bump_counter("text_followup_group_title_failed")
        log.warning("text_followup: group chat titles left as stored ids")
        return
    for it in items:
        raw = it.get("chat") or ""
        if _is_guid(raw):
            it["chat"] = titles.get(raw) or "Group chat"


def waiting(person: str, now: Optional[datetime] = None, cfg: Optional[dict] = None) -> List[Dict[str, Any]]:
    """Conversations whose newest message is someone else's, inside the window.
    Newest first. Message text is the first line only."""
    cfg = cfg or settings()
    now = now or datetime.now(timezone.utc)
    newest = (now - timedelta(hours=float(cfg["older_than_hours"]))).isoformat()
    oldest = (now - timedelta(days=float(cfg["lookback_days"]))).isoformat()
    f = imessage._fernet()
    rows = imessage._db().execute(
        "SELECT chat, sender, is_from_me, sent_at, text_cipher FROM imessages i WHERE person_key = ? "
        "AND sent_at = (SELECT MAX(sent_at) FROM imessages j WHERE j.person_key = i.person_key AND j.chat = i.chat) "
        "ORDER BY sent_at DESC", (person,)).fetchall()
    out, seen, skipped = [], set(), 0
    for r in rows:
        if r["chat"] in seen:
            continue
        seen.add(r["chat"])
        if r["is_from_me"] or not (oldest <= r["sent_at"] <= newest):
            continue
        try:
            text = f.decrypt(r["text_cipher"]).decode("utf-8", "replace")
        except Exception:
            threads_mod.bump_counter("text_followup_decrypt_failed")
            text = ""
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        if is_automated(r["sender"] or "", text, r["chat"] or ""):
            skipped += 1
            continue
        if len(first) > LINE_CHARS:
            first = first[:LINE_CHARS - 1].rstrip() + "…"
        out.append({"chat": r["chat"] or r["sender"], "sender": r["sender"], "sent_at": r["sent_at"], "line": first})
    _relabel_groups(person, out)
    if skipped:
        threads_mod.bump_counter("text_followup_spam_skipped", skipped)
        log.info("text_followup: left %d automated texts off the reply list", skipped)
    return out


def _ago(sent: datetime, now: datetime) -> str:
    hours = int((now - sent).total_seconds() // 3600)
    if hours < 24:
        return f"{hours}h ago"
    return f"{hours // 24}d ago"


FOOTNOTE = "Jarvis reads your texts to make this list; it can't send one."
SECTIONS = (("Waiting less than a day", "#e3f2fd", 0, 24, "under a day"),
            ("Waiting 1–3 days", "#fff9c4", 24, 72, "for 1–3 days"),
            ("Waiting 3+ days", "#fce4ec", 72, None, "for 3+ days"))
_esc = html.escape


def _who_html(it: Dict[str, Any]) -> str:
    if it["sender"] and it["sender"] != it["chat"]:
        return (f'<strong>{_esc(it["chat"])}</strong><br>'
                f'<small style="color:#888;">{_esc(it["sender"])} &middot; group chat</small>')
    return f'<strong>{_esc(it["chat"])}</strong>'


def _table_html(rows, header_color: str, now: datetime, tz, position: int) -> Tuple[str, int]:
    out = (f'<table border="1" cellpadding="8" cellspacing="0" '
           f'style="border-collapse:collapse;width:100%;margin-bottom:20px;border-color:#ddd;">'
           f'<thead style="background-color:{header_color};"><tr>'
           f'<th align="center" style="width:6%;font-size:0.85em;">#</th>'
           f'<th align="left" style="width:62%;">Conversation</th>'
           f'<th align="left" style="width:20%;">Received</th>'
           f'<th align="left" style="width:12%;">Waiting</th>'
           f'</tr></thead><tbody>')
    for it in rows:
        sent = datetime.fromisoformat(it["sent_at"])
        line = (f'<br><em style="color:#555;">&ldquo;{_esc(it["line"])}&rdquo;</em>' if it["line"] else "")
        out += (f'<tr><td align="center" style="font-weight:bold;color:#555;">#{position}</td>'
                f'<td>{_who_html(it)}{line}</td>'
                f'<td>{_esc(sent.astimezone(tz).strftime("%a %-I:%M %p"))}</td>'
                f'<td>{_esc(_ago(sent, now))}</td></tr>')
        position += 1
    return out + "</tbody></table>", position


def _html(items: List[Dict[str, Any]], slot_label: str, now: datetime, tz) -> str:
    n = len(items)
    day = now.astimezone(tz).strftime("%A, %b %-d")
    head = (f'<h1 style="color:#1565c0;font-size:22px;">&#128172; Texts Waiting for Your Reply '
            f'&mdash; {_esc(slot_label)}, {_esc(day)}</h1>')
    if not items:
        body = ('<p style="font-size:16px;"><strong>You\'re all caught up.</strong> '
                'No conversation is waiting on a reply from you.</p>')
    else:
        ages = [(now - datetime.fromisoformat(it["sent_at"])).total_seconds() / 3600 for it in items]
        counts = [sum(1 for a in ages if lo <= a and (hi is None or a < hi)) for _, _, lo, hi, _ in SECTIONS]
        parts = [f"{c} {short}" for (_, _, _, _, short), c in zip(SECTIONS, counts) if c]
        body = (f'<p style="font-size:16px;"><strong>{n} conversation{"s" if n != 1 else ""}</strong> '
                f'waiting for your reply &middot; {_esc(" · ".join(parts))}</p>'
                f'<hr style="border:none;border-top:2px solid #eee;margin:20px 0;">')
        listed = list(zip(items[:MAX_LISTED], ages))
        position = 1
        for name, color, lo, hi, _ in SECTIONS:
            rows = [it for it, a in listed if lo <= a and (hi is None or a < hi)]
            if not rows:
                continue
            body += f'<h2 style="font-size:17px;margin:16px 0 8px;">{_esc(name)} ({len(rows)})</h2>'
            table, position = _table_html(rows, color, now, tz, position)
            body += table
        if n > MAX_LISTED:
            body += (f'<p style="color:#888;font-style:italic;">&hellip;and {n - MAX_LISTED} more, '
                     f'waiting longest.</p>')
    return (f'<!DOCTYPE html><html><body style="font-family:Arial,sans-serif;max-width:760px;'
            f'margin:0 auto;padding:16px;color:#222;">{head}{body}'
            f'<hr style="border:none;border-top:1px solid #ddd;margin:20px 0;">'
            f'<p style="color:#666;font-size:13px;">Reply from your phone or your Mac. {_esc(FOOTNOTE)}</p>'
            f'<p style="color:#888;font-size:0.85em;">Jarvis reply reminders &mdash; '
            f'{_esc(now.astimezone(tz).strftime("%Y-%m-%d %-I:%M %p"))}</p></body></html>')


def compose(items: List[Dict[str, Any]], slot_label: str, now: datetime, tz) -> Tuple[str, str, str]:
    """Subject, plain text, and the HTML version of the same list."""
    page = _html(items, slot_label, now, tz)
    if not items:
        return (f"{slot_label}: you're all caught up on texts",
                f"No conversation is waiting on a reply from you.\n\n{FOOTNOTE}\n", page)
    n = len(items)
    lines = [f"{n} conversation{'s' if n != 1 else ''} {'are' if n != 1 else 'is'} waiting for your reply:", ""]
    for it in items[:MAX_LISTED]:
        sent = datetime.fromisoformat(it["sent_at"])
        who = it["chat"]
        if it["sender"] and it["sender"] != it["chat"]:
            who = f"{it['sender']} in {it['chat']}"
        lines.append(f"• {who} · {_ago(sent, now)} ({sent.astimezone(tz).strftime('%a %-I:%M %p')})")
        if it["line"]:
            lines.append(f"  “{it['line']}”")
    if n > MAX_LISTED:
        lines.append(f"…and {n - MAX_LISTED} more.")
    lines += ["", f"Reply from your phone or your Mac. {FOOTNOTE}"]
    return f"{slot_label}: {n} text{'s' if n != 1 else ''} waiting for your reply", "\n".join(lines) + "\n", page


def send_now(person: str, now: Optional[datetime] = None, kind: str = "now",
             slot: Optional[datetime] = None) -> Dict[str, Any]:
    tz, _ = _zone()
    now = now or datetime.now(timezone.utc)
    items = waiting(person, now)
    subject, body, page = compose(items, label((slot or now).astimezone(tz)), now, tz)
    if settings()["send_from"] == "assistant":
        status, content = broker.send_reminder_from_assistant(person, subject, body, kind, html=page)
    else:
        status, content = broker.send_to_self(person, subject, body, kind, html=page)
    result = "sent" if status == 200 else (content.get("error") or f"http_{status}")
    threads_mod.bump_counter("text_followup_sent" if status == 200 else f"text_followup_{result}")
    if status != 200:
        log.warning("text_followup: reminder for a person not sent (%s)", result)
    return {"result": result, "waiting": len(items), "status": status}


# ── the schedule ─────────────────────────────────────────────────────────────

def _people() -> List[str]:
    rows = imessage._db().execute(
        "SELECT DISTINCT person_key FROM mac_devices WHERE revoked_at IS NULL").fetchall()
    return [r["person_key"] for r in rows]


def _load_state() -> Dict[str, Any]:
    try:
        return json.loads(STATE_PATH.read_text())
    except FileNotFoundError:
        return {}
    except Exception:
        threads_mod.bump_counter("text_followup_state_unreadable")
        log.error("text_followup: state file unreadable; starting it again")
        return {}


def _save_state(state: Dict[str, Any]) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE_PATH)


def tick(now: Optional[datetime] = None) -> Dict[str, str]:
    """Serve the latest passed slot to everyone not yet served it. Returns
    {person: what happened} for this tick."""
    from . import tenant_delete  # noqa: PLC0415
    if tenant_delete.closed():
        log.warning("text_followup: skipped because this team was deleted")
        return {"_": "tenant_closed"}
    cfg = settings()
    if not cfg.get("enabled"):
        return {}
    tz, _ = _zone()
    now = now or datetime.now(timezone.utc)
    due = due_slot(now.astimezone(tz), cfg)
    if due is None:
        return {}
    key = due.strftime("%Y-%m-%dT%H:%M")
    done: Dict[str, str] = {}
    with open(STATE_PATH.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _load_state()
        for person in _people():
            mine = state.get(person) or {}
            if mine.get("slot") == key:
                continue
            if not (accounts.feature_on(person, "imessage")):
                done[person] = "imessage_off"
            elif now - due.astimezone(timezone.utc) > GRACE:
                threads_mod.bump_counter("text_followup_slot_missed")
                log.warning("text_followup: the %s reminder was more than %s late; skipped", label(due), GRACE)
                done[person] = "missed"
            else:
                done[person] = send_now(person, now, kind=key, slot=due)["result"]
                if done[person] not in ("sent", "not_connected", "feature_off", "shadowed", "writes_disabled",
                                        "sentinel_denied", "recipient_refused", "not_self", "no_address"):
                    continue
            state[person] = {"slot": key, "result": done[person], "at": now.isoformat()}
        _save_state(state)
    return done


def last(person: str) -> Optional[Dict[str, Any]]:
    return _load_state().get(person)


def _loop() -> None:
    import time  # noqa: PLC0415
    time.sleep(FIRST_TICK_SECONDS)
    while True:
        try:
            tick()
        except Exception as exc:
            threads_mod.bump_counter("text_followup_tick_failed")
            log.exception("text_followup: tick failed (%s)", type(exc).__name__)
        time.sleep(TICK_SECONDS)


def start() -> None:
    if not settings().get("enabled"):
        log.info("text_followup: reply reminders are off for this account")
        return
    threading.Thread(target=_loop, name="text-followup", daemon=True).start()
    log.info("text_followup: reply reminders on at %s", ", ".join(settings()["times_local"]))
