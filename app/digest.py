"""The daily task digest, built and sent by the app.

The digest used to run as its own systemd job (task-manager/scripts/
digest_tick.py). That job held no OAuth client, so from 2026-12-06 every tick
failed to refresh the tenant's Google grant and marked it needs_reauth for the
whole tenant, which also stopped the inbox watcher. Here it goes through the
broker like every other app send: the org mailbox, the owner-digest rule in
gate_google, the same ledger and switches.

app.digest in tenant config: {enabled, times_local, to, format}. Off unless
enabled. times_local falls back to skills.task-manager.digest_times_local, to
falls back to the owner's address. format: full (every open task, by
priority) or short (overdue, due today, high priority and new since the last
digest, then counts of the rest). Both keep the reply commands; a number
always means the task listed under it.

WHOSE TASKS: an owner's or admin's digest is the whole team, one block per
assignee with the recipient first, as the digest was before 2026-11-30. It
holds exactly what the recipient's Tasks list holds, so a private task (texts,
personal mail) is in it only for the person it came from, is assigned to or
was made by. A member's digest stays the work given to them. Past-due tasks
whose due date is more than HIDE_OVERDUE_AFTER_DAYS ago are left out of the
team-wide digest (both formats) and counted in its header; everything else the
recipient can see is in the full format.

THE SLOT STATE IS SHARED with digest_tick.py (hermes/state/digest_last_run.json):
whichever of the two sends a slot first records it and the other skips it, so
turning this on while the old timer still exists cannot double-send.

ONE SLOT, NOT A BACKLOG: only the latest passed time is served. A slot that
fails is retried every tick until it is sent or the next slot replaces it.
"""
import base64
import fcntl
import html as html_mod
import json
import logging
import os
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config, tasks_store
from . import threads as threads_mod

log = logging.getLogger("app.digest")

DEFAULT_TIMES = ["05:00", "15:00"]
TICK_SECONDS = 300
FIRST_TICK_SECONDS = 90
SKILL = "task-manager"
PRIORITIES = ("high", "medium", "low")
# A result that ends the slot. Anything else is retried on the next tick.
FINAL = ("sent", "shadowed", "writes_disabled", "sentinel_denied", "recipient_refused", "no_recipient")
FORMATS = ("full", "short")
TEAM_ROLES = ("owner", "admin")
# The team-wide digest leaves out tasks whose due date passed more than this
# many days ago, and says how many it left out.
HIDE_OVERDUE_AFTER_DAYS = 90


def _tc():
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))
    import tenant_config as tc  # noqa: PLC0415
    return tc


def _identity():
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))
    import identity  # noqa: PLC0415
    return identity


def settings() -> Dict[str, Any]:
    try:
        tc = _tc()
        raw = tc.get("app.digest", {}) or {}
        legacy = tc.get("skills.task-manager.digest_times_local", None)
    except Exception as exc:
        threads_mod.bump_counter("digest_config_unreadable")
        log.error("digest: config unreadable (%s); the digest is off", type(exc).__name__)
        return {"enabled": False, "times_local": DEFAULT_TIMES, "to": "", "format": "full"}
    raw = raw if isinstance(raw, dict) else {}
    times = raw.get("times_local") or legacy or DEFAULT_TIMES
    fmt = raw.get("format") or "full"
    if fmt not in FORMATS:
        threads_mod.bump_counter("digest_format_unknown")
        log.error("digest: format %r is not one of %s; sending the full digest", fmt, FORMATS)
        fmt = "full"
    return {"enabled": raw.get("enabled") is True, "times_local": list(times), "to": str(raw.get("to") or ""),
            "format": fmt}


def recipient(cfg: Optional[Dict[str, Any]] = None) -> str:
    cfg = cfg or settings()
    if cfg.get("to"):
        return cfg["to"].strip().lower()
    try:
        return (_identity().owner_address() or "").strip().lower()
    except Exception:
        return ""


def _zone() -> Tuple[Any, str]:
    try:
        name = str(_tc().get("client.timezone", "") or "").strip()
        return ZoneInfo(name), name
    except (ZoneInfoNotFoundError, ValueError, KeyError, Exception):
        threads_mod.bump_counter("digest_timezone_fallback")
        log.warning("digest: no usable tenant timezone; using UTC")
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
    passed = [now_local.replace(year=d.year, month=d.month, day=d.day, hour=h, minute=m, second=0, microsecond=0)
              for d in (now_local.date(), now_local.date() - timedelta(days=1)) for h, m in _slots(cfg)]
    passed = [p for p in passed if p <= now_local]
    return max(passed) if passed else None


def label_for(dt: datetime) -> str:
    """'5AM' / '3PM', the label the subject has always used."""
    hour = dt.hour % 12 or 12
    return f"{hour}{'' if dt.minute == 0 else ':%02d' % dt.minute}{'AM' if dt.hour < 12 else 'PM'}"


# ── what goes in it ──────────────────────────────────────────────────────────

def person_for(address: str) -> Optional[Dict[str, Any]]:
    """The active account behind the digest address, or None (no digest)."""
    from . import accounts  # noqa: PLC0415
    acct = accounts.get_by_email(address) if address else None
    if not acct or acct.get("disabled"):
        return None
    return {"person_key": acct["person_key"], "role": acct.get("role")}


def reviewed_private(row: Dict[str, Any], person_key: str) -> bool:
    """A task from this person's own texts that they kept in Approvals."""
    return (row.get("source_owner") == person_key
            and row.get("reviewed_at") not in (None, tasks_store.REVIEW_NOT_REQUIRED))


def eligible(row: Dict[str, Any], person_key: str, assigners: set) -> bool:
    """Open team work the owner (or Jarvis) gave this person. From one
    person's phone or mailbox, only what that person kept in review."""
    return (row.get("assignee") == person_key
            and row.get("created_by") in assigners
            and (not tasks_store.looks_private(row.get("detail"), row.get("external_ref"), row.get("private"))
                 or reviewed_private(row, person_key)))


def team_wide(role: Optional[str]) -> bool:
    """The owner's and admins' digest covers the whole team, as it did before
    the in-app digest; a member's covers only the work given to them."""
    return role in TEAM_ROLES


def tasks_for(person_key: str, role: Optional[str]) -> List[Dict[str, Any]]:
    if team_wide(role):
        # Exactly the recipient's own Tasks list: everyone's open team work,
        # and private (texts, personal mail) tasks only where the recipient is
        # their source, assignee or creator. tasks_store._scope_sql enforces it.
        rows, _, _ = tasks_store.query_page(status=tasks_store.ACTIVE, person=person_key, role=role, limit=None)
        return rows
    assigners = {"jarvis", _identity().owner_key()} - {None, ""}
    rows, _, _ = tasks_store.query_page(status=tasks_store.ACTIVE, assignee=person_key,
                                        person=person_key, role=role, limit=None)
    return [r for r in rows if eligible(r, person_key, assigners)]


UNASSIGNED = "Unassigned"


def by_person(rows: List[Dict[str, Any]], me: Optional[str]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """(heading, rows) per assignee: the recipient first, then everyone else
    by name, unassigned last. Row order inside a group is kept."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    names: Dict[str, str] = {}
    for r in rows:
        key = r.get("assignee") or ""
        groups.setdefault(key, []).append(r)
        names[key] = (r.get("assignee_name") or key or UNASSIGNED) if key else UNASSIGNED
    order = sorted(groups, key=lambda k: (k != me, k == "", names[k].lower(), k))
    return [(names[k], groups[k]) for k in order]


def split_long_overdue(rows: List[Dict[str, Any]], today) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(kept, hidden): hidden are past due by more than HIDE_OVERDUE_AFTER_DAYS."""
    cutoff = (today - timedelta(days=HIDE_OVERDUE_AFTER_DAYS)).isoformat()
    kept, hidden = [], []
    for r in rows:
        due = str(r.get("deadline") or "")[:10]
        (hidden if r.get("is_overdue") and due and due < cutoff else kept).append(r)
    return kept, hidden


def _hidden_note(hidden: List[Dict[str, Any]]) -> str:
    return f" - +{len(hidden)} older than {HIDE_OVERDUE_AFTER_DAYS} days hidden" if hidden else ""


def _people_counts(people: Dict[str, Dict[str, int]], hidden: List[Dict[str, Any]], me: Optional[str],
                   grouped: bool) -> Dict[str, Dict[str, int]]:
    if not grouped:
        return people
    out = {name: dict(v, hidden=0) for name, v in people.items()}
    for name, group in by_person(hidden, me):
        out.setdefault(name, {"open": 0, "listed": 0, "hidden": 0})["hidden"] = len(group)
    return out


def _groups(rows: List[Dict[str, Any]], me: Optional[str], grouped: bool):
    return by_person(rows, me) if grouped else [(None, rows)]


def _person_heading(plain: List[str], page: List[str], name: Optional[str], text: str) -> None:
    if name is None:
        return
    plain.append(f"\n=== {name.upper()} - {text} ===")
    page.append(f"<h2 style='border-bottom:1px solid #ccc'>{html_mod.escape(name)} "
                f"<small style='color:#666'>{html_mod.escape(text)}</small></h2>")


def build(rows: List[Dict[str, Any]], time_label: str, now: datetime,
          me: Optional[str] = None, grouped: bool = False,
          hidden: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """subject, plain, html and the position map (#n -> task id).

    grouped: one block per assignee (by_person), priorities inside each;
    the numbers run on across the blocks. hidden: open tasks left out of the
    list (split_long_overdue), counted in the subject and the header."""
    hidden = hidden or []
    by = {p: [r for r in rows if r.get("priority") == p] for p in PRIORITIES}
    stale = sum(1 for r in rows if r.get("stale"))
    date_str = now.strftime("%B %d, %Y").replace(" 0", " ")
    subject = f"[JARVIS] {len(rows) + len(hidden)} Open Tasks \u2014 {time_label} {now.strftime('%m/%d/%Y')}"
    head = (f"{len(rows)} open tasks - {len(by['high'])} high / {len(by['medium'])} medium / "
            f"{len(by['low'])} low - {stale} gone quiet{_hidden_note(hidden)}")
    plain = [f"Daily Task Digest - {time_label}, {date_str}", head, ""]
    page = [f"<h1>Daily Task Digest &mdash; {html_mod.escape(time_label)}, {date_str}</h1>",
            f"<p><strong>{html_mod.escape(head)}</strong></p>"]
    positions: List[Tuple[int, str]] = []
    people: Dict[str, Dict[str, int]] = {}
    hl = "h3" if grouped else "h2"
    pos = 1
    for name, group in _groups(rows, me, grouped):
        _person_heading(plain, page, name, f"{len(group)} open")
        listed_before = pos
        for p in PRIORITIES:
            mine = [r for r in group if r.get("priority") == p]
            if not mine:
                continue
            plain.append(f"\n--- {p.upper()} PRIORITY ---")
            page.append(f"<{hl}>{p.upper()} PRIORITY ({len(mine)} tasks)</{hl}><ol start='{pos}'>")
            for r in mine:
                marks = ("[STALE] " if r.get("stale") else "") + ("OVERDUE " if r.get("is_overdue") else "")
                due = f" | due {r['deadline']}" if r.get("deadline") else ""
                who = r.get("assignee_name") or "\u2014"
                plain.append(f"  #{pos} {marks}{r['title']} | {who}{due} | {r.get('days_open', 0)}d open | {r['task_id']}")
                page.append(f"<li>{html_mod.escape(marks + r['title'])} &mdash; {html_mod.escape(who)}"
                            f"{html_mod.escape(due)} &mdash; {r.get('days_open', 0)}d open"
                            f" <small style='color:#999'>{r['task_id']}</small></li>")
                positions.append((pos, r["task_id"]))
                pos += 1
            page.append("</ol>")
        if name is not None:
            people[name] = {"open": len(group), "listed": pos - listed_before}
    plain += REPLY_PLAIN
    page.append(REPLY_HTML)
    return {"subject": subject, "plain": "\n".join(plain) + "\n",
            "html": "<!DOCTYPE html><html><body style='font-family:Arial,sans-serif'>" + "".join(page) + "</body></html>",
            "positions": positions, "people": _people_counts(people, hidden, me, grouped),
            "counts": {**{p: len(by[p]) for p in PRIORITIES}, "total": len(rows) + len(hidden), "stale": stale,
                       "listed": len(positions), "hidden": len(hidden)}}


REPLY_PLAIN = ["", "Reply to update tasks:", "  done 9              \u2192 mark #9 complete",
               "  done 1, 2, 14       \u2192 mark multiple complete", "  priority 7 high     \u2192 change priority"]
REPLY_HTML = ("<hr><p>Reply to update tasks: <code>done 9</code>, <code>done 1, 2, 14</code>, "
              "<code>priority 7 high</code></p>")
SHORT_SECTIONS = (("overdue", "Overdue"), ("today", "Due today"), ("high", "High priority"),
                  ("new", "New since the last digest"))


def _local_today(now: datetime):
    tz, _ = _zone()
    return now.astimezone(tz).date()


def _arrived(row: Dict[str, Any]) -> Optional[datetime]:
    """When the task reached the list: made, or kept in review if later."""
    out = None
    for key in ("created_at", "reviewed_at"):
        try:
            t = datetime.fromisoformat(str(row.get(key) or ""))
        except ValueError:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        out = t if out is None or t > out else out
    return out


def section_of(row: Dict[str, Any], today, since: Optional[datetime]) -> Optional[str]:
    """The first short-digest section a task belongs in, or None (counted only)."""
    if row.get("is_overdue"):
        return "overdue"
    if (row.get("deadline") or "")[:10] == today.isoformat():
        return "today"
    if row.get("priority") == "high":
        return "high"
    arrived = _arrived(row)
    if since is not None and arrived is not None and arrived > since:
        return "new"
    return None


def _sections(rows: List[Dict[str, Any]], today, since: Optional[datetime]):
    groups: Dict[str, List[Dict[str, Any]]] = {k: [] for k, _ in SHORT_SECTIONS}
    rest: List[Dict[str, Any]] = []
    for r in sorted(rows, key=lambda r: (PRIORITIES.index(r.get("priority") or "medium"), r.get("deadline") or "9999")):
        sec = section_of(r, today, since)
        (groups[sec] if sec else rest).append(r)
    return groups, rest


def build_short(rows: List[Dict[str, Any]], time_label: str, now: datetime,
                since: Optional[datetime], me: Optional[str] = None, grouped: bool = False,
                hidden: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The short digest: what needs doing now, numbered; the rest as counts.

    grouped: one block per assignee (by_person), each with its own sections
    and its own count of the rest; the numbers run on across the blocks.
    hidden: as in build()."""
    hidden = hidden or []
    today = _local_today(now)
    groups, rest = _sections(rows, today, since)
    listed = sum(len(v) for v in groups.values())
    stale = sum(1 for r in rows if r.get("stale"))
    date_str = now.strftime("%B %d, %Y").replace(" 0", " ")
    subject = f"[JARVIS] {len(rows) + len(hidden)} Open Tasks \u2014 {time_label} {now.strftime('%m/%d/%Y')}"
    head = (f"{len(groups['overdue'])} overdue - {len(groups['today'])} due today - "
            f"{len(groups['high'])} high priority - {len(groups['new'])} new{_hidden_note(hidden)}")
    plain = [f"Daily Task Digest - {time_label}, {date_str}", head]
    page = [f"<h1>Daily Task Digest &mdash; {html_mod.escape(time_label)}, {date_str}</h1>",
            f"<p><strong>{html_mod.escape(head)}</strong></p>"]
    positions: List[Tuple[int, str]] = []
    people: Dict[str, Dict[str, int]] = {}
    hl = "h3" if grouped else "h2"
    pos = 1
    for name, group in _groups(rows, me, grouped):
        mine, theirs_rest = _sections(group, today, since) if grouped else (groups, rest)
        n_listed = sum(len(v) for v in mine.values())
        _person_heading(plain, page, name, f"{len(group)} open, {n_listed} listed")
        for key, title in SHORT_SECTIONS:
            if not mine[key]:
                continue
            plain.append(f"\n--- {title.upper()} ({len(mine[key])}) ---")
            page.append(f"<{hl}>{html_mod.escape(title)} ({len(mine[key])})</{hl}><ol start='{pos}'>")
            for r in mine[key]:
                due = f" | due {r['deadline']}" if r.get("deadline") and key != "today" else ""
                who = r.get("assignee_name") or "\u2014"
                plain.append(f"  #{pos} {r['title']} | {who}{due}")
                page.append(f"<li>{html_mod.escape(r['title'])} &mdash; {html_mod.escape(who)}{html_mod.escape(due)}</li>")
                positions.append((pos, r["task_id"]))
                pos += 1
            page.append("</ol>")
        if name is not None:
            people[name] = {"open": len(group), "listed": n_listed}
            if theirs_rest:
                line = f"Plus {len(theirs_rest)} more open for {name}."
                plain.append(f"\n  {line}")
                page.append(f"<p style='color:#666'>{html_mod.escape(line)}</p>")
    if not listed:
        plain.append("\nNothing overdue, due today, high priority or new.")
        page.append("<p>Nothing overdue, due today, high priority or new.</p>")
    by_rest = {p: sum(1 for r in rest if r.get("priority") == p) for p in PRIORITIES}
    rest_line = (f"Plus {len(rest)} more open: {by_rest['medium']} medium, {by_rest['low']} low"
                 f"{', ' + str(by_rest['high']) + ' high' if by_rest['high'] else ''}"
                 f" - {stale} gone quiet overall. The full list is in the app.")
    plain += ["", rest_line] + REPLY_PLAIN
    page.append(f"<p>{html_mod.escape(rest_line)}</p>" + REPLY_HTML)
    return {"subject": subject, "plain": "\n".join(plain) + "\n",
            "html": "<!DOCTYPE html><html><body style='font-family:Arial,sans-serif'>" + "".join(page) + "</body></html>",
            "positions": positions, "people": _people_counts(people, hidden, me, grouped),
            "counts": {**{p: sum(1 for r in rows if r.get("priority") == p) for p in PRIORITIES},
                       "total": len(rows) + len(hidden), "stale": stale, "listed": listed, "rest": len(rest),
                       "hidden": len(hidden),
                       **{k: len(v) for k, v in groups.items()}}}


def _sent_path():
    return config.HERMES_HOME / "state" / "digest_sent_by_recipient.json"


def _sent_log() -> Dict[str, str]:
    try:
        raw = json.loads(_sent_path().read_text())
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        threads_mod.bump_counter("digest_last_sent_unreadable")
        log.error("digest: the last-sent file is unreadable; nothing counts as new until the next digest")
        return {}


def _note_sent(to: str, at: datetime) -> None:
    data = _sent_log()
    data[to] = at.astimezone(timezone.utc).isoformat()
    p = _sent_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, p)


def last_sent(to: str) -> Optional[datetime]:
    """When this address was last sent a digest (any format), or the latest
    digest_map row for it from before this was recorded. None before the first."""
    best = None
    try:
        if _sent_log().get(to):
            best = datetime.fromisoformat(_sent_log()[to])
        else:
            row = tasks_store._ensure().execute(
                "SELECT MAX(sent_at) AS t FROM digest_map WHERE recipient = ?", (to,)).fetchone()
            if row and row["t"]:
                best = datetime.fromisoformat(row["t"])
    except Exception as exc:
        threads_mod.bump_counter("digest_last_sent_unreadable")
        log.error("digest: last digest time unreadable (%s)", type(exc).__name__)
    if best is not None and best.tzinfo is None:
        best = best.replace(tzinfo=timezone.utc)
    return best


# ── sending ──────────────────────────────────────────────────────────────────

def _message_id(gmail_id: str) -> str:
    from . import broker  # noqa: PLC0415
    out = broker._execute("gmail", "v1", "users.messages.get",
                          {"userId": "me", "id": gmail_id, "format": "metadata", "metadataHeaders": ["Message-ID"]},
                          broker.READ)
    if not isinstance(out, dict):
        return ""
    for h in ((out.get("result") or {}).get("payload") or {}).get("headers") or []:
        if str(h.get("name", "")).lower() == "message-id":
            return str(h.get("value") or "")
    return ""


def send(time_label: str, now: Optional[datetime] = None, to: Optional[str] = None) -> Dict[str, Any]:
    """Build and send one digest. Returns {result, ...}; result 'sent' on success."""
    from . import broker, google_connection  # noqa: PLC0415
    now = now or datetime.now(timezone.utc)
    to = (to or recipient()).strip().lower()
    if not to:
        threads_mod.bump_counter("digest_no_recipient")
        log.error("digest: no recipient (app.digest.to and the owner's address are both empty)")
        return {"result": "no_recipient"}
    who = person_for(to)
    if who is None:
        threads_mod.bump_counter("digest_no_account")
        log.error("digest: %s is not an active account on this team; no digest for it", to)
        return {"result": "no_recipient"}
    st = google_connection.status_public()
    mailbox = str(st.get("google_email") or "").strip()
    if st.get("status") != google_connection.STATUS_CONNECTED or not mailbox:
        threads_mod.bump_counter("digest_not_connected")
        log.error("digest: the team mailbox is not connected (%s); nothing was sent", st.get("status"))
        return {"result": "not_connected"}
    rows = tasks_for(who["person_key"], who["role"])
    grouped = team_wide(who["role"])
    rows, hidden = split_long_overdue(rows, _local_today(now)) if grouped else (rows, [])
    if settings().get("format") == "short":
        since = last_sent(to)
        if since is None:
            threads_mod.bump_counter("digest_first_short")
            log.info("digest: no earlier digest to %s; nothing counts as new this time", to)
        built = build_short(rows, time_label, now, since, me=who["person_key"], grouped=grouped,
                            hidden=hidden)
    else:
        built = build(rows, time_label, now, me=who["person_key"], grouped=grouped, hidden=hidden)
    digest_id = f"digest-{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    msg = EmailMessage()
    msg["To"], msg["From"], msg["Subject"] = to, mailbox, built["subject"]
    msg.set_content(built["plain"])
    msg.add_alternative(built["html"], subtype="html")
    params = {"userId": "me", "body": {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")}}
    status, content = broker.gate_google("gmail", "v1", "users.messages.send", params,
                                         {"run": "", "session": "", "task": "", "skill": SKILL,
                                          "source": f"digest:{digest_id}"})
    if status != 200:
        result = content.get("error") or f"http_{status}"
        threads_mod.bump_counter(f"digest_{result}")
        log.error("digest: not sent (%s: %s)", result, content.get("detail") or "")
        return {"result": result, "digest_id": digest_id, "status": status}
    gmail_id = str((content.get("result") or {}).get("id") or "")
    rfc = _message_id(gmail_id) if gmail_id else ""
    if not rfc:
        threads_mod.bump_counter("digest_message_id_missing")
        log.error("digest: sent, but its Message-ID could not be read; replies key on the Gmail id instead")
    tasks_store.record_digest(digest_id, to, rfc or gmail_id or digest_id, gmail_id or None, built["positions"])
    try:
        _note_sent(to, datetime.now(timezone.utc))
    except OSError as exc:
        threads_mod.bump_counter("digest_last_sent_write_failed")
        log.error("digest: could not record when %s was sent (%s)", digest_id, type(exc).__name__)
    threads_mod.bump_counter("digests_delivered")
    _announce(now, built, digest_id, to, who["person_key"])
    log.info("digest: sent %s to %s (%d tasks, %s listed)", digest_id, to, built["counts"]["total"],
             built["counts"].get("listed", built["counts"]["total"]))
    return {"result": "sent", "digest_id": digest_id, "gmail_id": gmail_id, "subject": built["subject"],
            "counts": built["counts"]}


def _announce(now: datetime, built: Dict[str, Any], digest_id: str, to: str, person_key: str) -> None:
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))
    try:
        import notify  # noqa: PLC0415
        tz, _ = _zone()
        part = "morning" if now.astimezone(tz).hour < 12 else "afternoon"
        c = built["counts"]
        headline = f"Sent the {part} task digest \u2014 {c['total']} open, {c['stale']} gone quiet"
        notify.notify("tasks", headline, headline=headline, detail=f"{digest_id} \u00b7 to {to} \u00b7 sent",
                      kind="digest.sent", skill="tasks",
                      attachments=[{"type": "digest", "digest_id": digest_id, "owner_person": person_key}])
    except Exception as exc:
        threads_mod.bump_counter("digest_feed_write_failed")
        log.error("digest: feed line not written (%s)", type(exc).__name__)


# ── the schedule ─────────────────────────────────────────────────────────────

def state_path():
    return config.HERMES_HOME / "state" / "digest_last_run.json"


def load_state() -> Dict[str, Any]:
    try:
        return json.loads(state_path().read_text())
    except FileNotFoundError:
        return {}
    except Exception:
        threads_mod.bump_counter("digest_state_unreadable")
        log.error("digest: state file unreadable; starting it again")
        return {}


def _save_state(state: Dict[str, Any]) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".app.tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    os.replace(tmp, p)


def tick(now: Optional[datetime] = None) -> Dict[str, Any]:
    from . import tenant_delete  # noqa: PLC0415
    if tenant_delete.closed():
        return {"result": "tenant_closed"}
    cfg = settings()
    if not cfg.get("enabled"):
        return {"result": "off"}
    tz, tz_name = _zone()
    now = now or datetime.now(timezone.utc)
    due = due_slot(now.astimezone(tz), cfg)
    if due is None:
        return {"result": "no_slot"}
    key = due.strftime("%Y-%m-%dT%H:%M")
    with open(state_path().with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load_state()
        if state.get("last_slot") == key:
            return {"result": "already_sent", "slot": key}
        out = send(label_for(due), now, recipient(cfg))
        attempt = {"slot": key, "result": out["result"], "at": now.isoformat()}
        if out["result"] in FINAL:
            state.update({"last_slot": key, "timezone": tz_name, "ran_at": now.astimezone(tz).isoformat(),
                          "result": out["result"], "label": label_for(due), "by": "app"})
        else:
            if (state.get("last_attempt") or {}).get("slot") != key:
                _alert_failure(label_for(due), out["result"])
        state["last_attempt"] = attempt
        _save_state(state)
    return {**out, "slot": key}


def _alert_failure(time_label: str, result: str) -> None:
    """Once per slot: the owner sees that the digest did not go, and why."""
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))
    try:
        import notify  # noqa: PLC0415
        notify.notify("ops", kind="digest.failed", skill="tasks",
                      headline=f"The {time_label} task digest did not send",
                      detail=f"{result} \u00b7 retried every {TICK_SECONDS // 60} minutes until the next digest time")
    except Exception as exc:
        threads_mod.bump_counter("digest_feed_write_failed")
        log.error("digest: failure alert not written (%s)", type(exc).__name__)


def _loop() -> None:
    import time  # noqa: PLC0415
    time.sleep(FIRST_TICK_SECONDS)
    while True:
        try:
            tick()
        except Exception as exc:
            threads_mod.bump_counter("digest_tick_failed")
            log.exception("digest: tick failed (%s)", type(exc).__name__)
        time.sleep(TICK_SECONDS)


def start() -> None:
    cfg = settings()
    if not cfg.get("enabled"):
        log.info("digest: the in-app digest is off for this tenant")
        return
    threading.Thread(target=_loop, name="digest", daemon=True).start()
    log.info("digest: in-app digest on at %s to %s", ", ".join(cfg["times_local"]), recipient(cfg) or "nobody")
