"""App-native task storage — the source of truth for tasks on app-native tenants.

WHY THIS EXISTS (slides 12, 14, 15)
    "One shared task list that you and your team can see, edit, and add to."
    The task-manager SKILL has kept a per-tenant SQLite list for months, but
    the app never read it: the app saw tasks only as feed events, never as
    records, and there was no Tasks surface at all. This store is the app's
    own list, in the app's own shape, following the leads store (W1) discipline
    line for line. The skill keeps writing its legacy list for tenants who are
    not app-native; for tenants who are, it writes HERE through
    _shared/app_tasks.py — one list, two front doors.

THREE DESIGN DECISIONS WORTH THE WORDS

  1. THE PRIMARY KEY IS OURS. The legacy list mints TASK-YYYYMMDD-NNNN by
     COUNTING today's rows, which collides the moment a row is deleted and
     another added. An opaque id that never changes, plus a nullable
     `external_ref` pointing back at wherever a row came from, is what makes
     import idempotent (the leads lesson, verbatim).

  2. ARCHIVE IS A STATUS, NOT A COLUMN. The status vocabulary is closed and
     `archived` is one of its words, so there is exactly one place a task's
     state lives. NEVER HARD-DELETE — archive, same as leads and threads.
     Delete is soft and IS a column (deleted_at), because it sits across every
     status: a deleted task is on no list, in no count, digest or calendar
     roll, get() treats it as missing, and restore() puts it back as it was.

  3. "OVERDUE" IS COMPUTED, NEVER STORED, AND COMPUTED IN THE TENANT'S DAY.
     A deadline is a calendar day where the tenant lives. SQLite's date('now')
     is UTC, which is a different day for five hours of every evening in
     Chicago; a stored flag would go stale at midnight. So overdue is derived
     at read time from client.timezone, and the sort that puts overdue work
     first happens in Python for the same reason.

STANDING DESIGN RULES, applied at creation because that is when it is free:
    assignee    — a PERSON KEY, never an address; NULL when unassigned, never
                  guessed (the migration-002 discipline).
    created_by  — a person key, or 'jarvis' when the assistant made it.
    source      — how the task arrived (manual | chat | email | meeting), so
                  PROMPT 4's email path and PROMPT 5's meeting path are values,
                  not migrations.
    stale       — a column with a SETTER but no writer yet: PROMPT 4's sweep
                  owns marking work quiet. Shipping the column now means the
                  digest, the tab and the feed already know what to do with it.

THE STORE EMITS, NOT THE CALL SITE. The API, the chat bridge and the digest
all create and complete tasks; if each announced its own events they would
drift apart within a week. Every lifecycle event and every counter is bumped
in here, once, and a per-caller emit is a per-caller chance to forget.
"""

import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from . import config

log = logging.getLogger("app.tasks")

DB_PATH = Path(
    os.environ.get("JARVIS_TASKS_DB", str(config.HERMES_HOME / "state" / "jarvis_tasks.db"))
).expanduser()

# Closed vocabularies. The CHECK constraints below ARE the enum; these tuples
# exist so the API and the UI can validate and chip without a schema read.
SOURCES = ("manual", "chat", "email", "meeting")
PRIORITIES = ("high", "medium", "low")
REVIEW_NOT_REQUIRED = "not_required"
REVIEW_KEEP = "keep"
REVIEW_DISMISS = "dismiss"
STATUSES = ("open", "in_progress", "done", "archived")
ACTIVE = ("open", "in_progress")
PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}

# Slug -> the word a person reads, for the created headline.
SOURCE_DISPLAY = {"manual": "by hand", "chat": "from chat",
                  "email": "from an email", "meeting": "from a meeting"}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_local = threading.local()
_INIT_LOCK = threading.Lock()
_initialised = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return "tk_" + secrets.token_hex(6)


def _connect() -> sqlite3.Connection:
    """One connection per worker thread — uvicorn runs handlers on a pool."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        _local.conn = conn
    return conn


def init() -> None:
    """Create the schema. Idempotent."""
    global _initialised
    with _INIT_LOCK:
        conn = _connect()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                task_id      TEXT PRIMARY KEY,
                title        TEXT NOT NULL,
                detail       TEXT,

                -- A PERSON KEY. NULL = unassigned, never guessed.
                assignee     TEXT,
                -- A person key, or 'jarvis' when the assistant made it.
                created_by   TEXT NOT NULL,

                source       TEXT NOT NULL DEFAULT 'manual'
                             CHECK (source IN ('manual','chat','email','meeting')),
                -- Message / thread / event id the task was derived from. An
                -- internal identifier: it lives here and in `detail`, never
                -- in a headline.
                source_ref   TEXT,

                priority     TEXT NOT NULL DEFAULT 'medium'
                             CHECK (priority IN ('high','medium','low')),
                -- ISO calendar day (YYYY-MM-DD) in the tenant's own zone.
                deadline     TEXT,
                status       TEXT NOT NULL DEFAULT 'open'
                             CHECK (status IN ('open','in_progress','done','archived')),
                -- Set by the staleness sweep (PROMPT 4) through set_stale().
                stale        INTEGER NOT NULL DEFAULT 0,

                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL,
                completed_at TEXT,

                -- Where this row came from, when it came from somewhere. NULL
                -- for app-native tasks. Unique so re-import cannot duplicate.
                external_ref TEXT
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_external
                ON tasks(external_ref) WHERE external_ref IS NOT NULL;
            CREATE INDEX IF NOT EXISTS idx_tasks_status   ON tasks(status, priority, deadline);
            CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON tasks(assignee, status);
            CREATE INDEX IF NOT EXISTS idx_tasks_created  ON tasks(created_at);

            -- Digest positions, so a reply of "done 9" can be resolved against
            -- the digest that was actually sent. Lives beside the tasks it
            -- points at rather than in the legacy list, whose digest_map is
            -- keyed to the legacy ids.
            CREATE TABLE IF NOT EXISTS digest_map (
                digest_id      TEXT NOT NULL,
                recipient      TEXT,
                sent_at        TEXT,
                rfc_message_id TEXT NOT NULL,
                gmail_id       TEXT,
                position       INTEGER NOT NULL,
                task_id        TEXT,
                PRIMARY KEY (rfc_message_id, position)
            );
            CREATE INDEX IF NOT EXISTS idx_digest_map_digest ON digest_map(digest_id);

            -- A digest reply is acted on once. Gmail history can hand the
            -- poller the same message twice (a restart, a replayed history
            -- id); the second pass must find the claim and stop.
            CREATE TABLE IF NOT EXISTS digest_replies (
                reply_message_id TEXT PRIMARY KEY,
                claimed_at       TEXT NOT NULL
            );
            """
        )
        # FORWARD MIGRATIONS GO HERE, guarded on the live column set — the
        # same shape threads.py uses.
        # private + source_owner: a task taken from one person's texts, mail,
        # or calls. 0 is the shared team list. See can_see().
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
        if "private" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN private INTEGER NOT NULL DEFAULT 0")
        if "source_owner" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN source_owner TEXT")
        # reviewed_at: NULL is a task from texts waiting for its person's
        # review in Approvals (approval_rules); it is on no list until kept.
        # Rows written before the column, or that need no review, carry
        # REVIEW_NOT_REQUIRED, so adding it changes no existing row's meaning.
        if "reviewed_at" not in cols:
            conn.execute(f"ALTER TABLE tasks ADD COLUMN reviewed_at TEXT DEFAULT '{REVIEW_NOT_REQUIRED}'")
        # The task's all-day event on its person's own calendar (app/task_calendar.py).
        # Existing rows start off; only tasks created with task_board.calendar on
        # start on.
        if "calendar_on" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN calendar_on INTEGER NOT NULL DEFAULT 0")
        if "calendar_event_id" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN calendar_event_id TEXT")
        if "calendar_day" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN calendar_day TEXT")
        # Soft delete (soft_delete / restore). NULL is a task that was never
        # deleted, so adding the columns changes no existing row.
        if "deleted_at" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN deleted_at TEXT")
        if "deleted_by" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN deleted_by TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tasks_private ON tasks(private, source_owner)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_deleted ON tasks(deleted_at)")
        marked = _backfill_private(conn)
        conn.commit()
        if marked:
            log.info("tasks: marked %s existing private-source task(s)", marked)
            _bump("tasks_private_backfill", marked)
        _initialised = True


def _ensure() -> sqlite3.Connection:
    if not _initialised:
        init()
    return _connect()


class TaskError(Exception):
    pass


class TaskNotFound(TaskError):
    pass


# ── tenant facts, read lazily so the module imports with stdlib only ─────────
#
# The task-manager SKILL imports this module from the gateway's venv through
# _shared/app_tasks.py. Anything that touches _shared at import time would
# make that import order-sensitive, so identity and config are reached only
# from inside the functions that need them, and every one of them degrades.

def _shared():
    p = str(config.SHARED)
    if p not in sys.path:
        sys.path.insert(0, p)


def _tzinfo():
    """The tenant's zone, or UTC when config cannot say. Never raises."""
    try:
        _shared()
        import tenant_config as tc
        from zoneinfo import ZoneInfo
        name = tc.timezone_name()
        return ZoneInfo(name)
    except Exception:
        _bump("tasks_tz_fallback_utc")
        return timezone.utc


def tz_name() -> str:
    try:
        _shared()
        import tenant_config as tc
        return tc.timezone_name()
    except Exception:
        _bump("tasks_tz_fallback_utc")
        return "UTC"


def _today() -> date:
    return datetime.now(_tzinfo()).date()


def _display_name(person_key: Optional[str]) -> str:
    """THE STORE HOLDS KEYS; THE SCREEN SHOWS NAMES. Falls back to the key
    rather than to blank — an unresolvable person should still be visible as
    SOMETHING (leads_source._display_name, same reasoning)."""
    if not person_key:
        return ""
    if person_key == "jarvis":
        return "Jarvis"
    try:
        _shared()
        import identity
        return identity.display_name_for(person_key) or person_key
    except Exception:
        return person_key


def _person_ok(person_key: Optional[str]) -> bool:
    """Is this a key in the tenant's roster? Unknown registry -> refuse: an
    assignee the registry cannot name is a task nobody will ever see."""
    if person_key is None:
        return True
    try:
        _shared()
        import identity
        return person_key in identity.roster()
    except Exception:
        return False


# ── counters and feed, both in the store, both never raising ─────────────────

def _bump(name: str, by: int = 1) -> None:
    """Per-tenant usage counter. Lives in the tenant's own threads.db, which is
    what makes it per-tenant: HERMES_HOME decides which file that is."""
    try:
        from . import threads
        threads.bump_counter(name, by)
    except Exception:
        pass


def _emit(headline: str, detail: str, kind: str, task_id: str,
          assignee: Optional[str], owner_person: Optional[str]) -> None:
    """Humanised feed event. Never raises — the feed must not fail a write.

    The attachment carries `assignee` AND `owner_person` because W3 scopes the
    feed by who an event belongs to (app/feed.py:owner_keys reads both). A task
    with no assignee belongs to whoever created it; a task Jarvis created for
    nobody has no owner, and THAT EVENT IS OWNER/ADMIN-ONLY BY DESIGN — the
    feed's default is deny, and "we could not establish whose this is" is not
    the same as "everyone's".
    """
    try:
        _shared()
        import notify
        rec: Dict[str, Any] = {"type": "task", "task_id": task_id}
        if assignee:
            rec["assignee"] = assignee
        if owner_person and owner_person != "jarvis":
            rec["owner_person"] = owner_person
        notify.notify("tasks", headline, headline=headline, detail=detail,
                      kind=kind, skill="tasks", subject=None, attachments=[rec])
    except Exception:
        pass



def _push_assigned(task_id: str, assignee: str, by: Optional[str]) -> None:
    from . import push  # noqa: PLC0415
    push.task_assigned(task_id, assignee, by or "")


# ── row shaping ───────────────────────────────────────────────────────────────

def _due_label(deadline: Optional[str], status: str, today: date) -> str:
    if not deadline or status not in ACTIVE:
        return ""
    try:
        d = date.fromisoformat(deadline)
    except ValueError:
        return ""
    delta = (d - today).days
    if delta < 0:
        n = -delta
        return f"Overdue by {n} day{'s' if n != 1 else ''}"
    if delta == 0:
        return "Due today"
    if delta == 1:
        return "Due tomorrow"
    if delta <= 14:
        return f"Due in {delta} days"
    return "Due " + d.strftime("%b %-d")


def _with_flags(d: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    today = today or _today()
    d["stale"] = bool(d.get("stale"))
    status = d.get("status") or "open"
    deadline = d.get("deadline")
    overdue = False
    if deadline and status in ACTIVE:
        try:
            overdue = date.fromisoformat(deadline) < today
        except ValueError:
            overdue = False
    d["is_overdue"] = overdue
    d["due_label"] = _due_label(deadline, status, today)
    try:
        start = datetime.fromisoformat(d["created_at"])
        end = datetime.fromisoformat(d["completed_at"]) if d.get("completed_at") \
            else datetime.now(timezone.utc)
        d["days_open"] = max(0, (end - start).days)
    except Exception:
        d["days_open"] = 0
    d["assignee_name"] = _display_name(d.get("assignee"))
    d["created_by_name"] = _display_name(d.get("created_by"))
    if d.get("deleted_by"):
        d["deleted_by_name"] = _display_name(d["deleted_by"])
    return d


def _row(r: sqlite3.Row, today: Optional[date] = None) -> Dict[str, Any]:
    return _with_flags(dict(r), today)


# ── validation ────────────────────────────────────────────────────────────────

def _check_priority(v: Optional[str]) -> str:
    v = (v or "medium").strip().lower()
    if v not in PRIORITIES:
        raise TaskError("Priority must be high, medium or low.")
    return v


def _check_deadline(v: Optional[str]) -> Optional[str]:
    if v is None or v == "":
        return None
    v = str(v).strip()
    if not _DATE_RE.match(v):
        raise TaskError("A deadline is a calendar day, written YYYY-MM-DD.")
    try:
        date.fromisoformat(v)
    except ValueError:
        raise TaskError("That deadline is not a real calendar day.")
    return v


def _check_assignee(v: Optional[str]) -> Optional[str]:
    if v is None or v == "":
        return None
    v = str(v).strip()
    if not _person_ok(v):
        raise TaskError("No such person on this team.")
    return v


def normalise_title(title: str) -> str:
    """The key a duplicate check is made on: casefold, no punctuation, one
    space. Normalises FORM, never meaning — 'Call the bank' and 'Call the
    bank again' stay different tasks."""
    t = (title or "").casefold()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return " ".join(t.split())


# ── writes ────────────────────────────────────────────────────────────────────

EDITABLE = ("title", "detail", "priority", "deadline")


def create(title: str, created_by: str, **fields: Any) -> Dict[str, Any]:
    title = (title or "").strip()
    if not title:
        raise TaskError("A task needs a title.")
    created_by = (created_by or "").strip()
    if not created_by:
        raise TaskError("A task needs someone to have created it.")
    if created_by != "jarvis" and not _person_ok(created_by):
        raise TaskError("created_by must be a person on this team, or 'jarvis'.")

    source = (fields.get("source") or "manual").strip().lower()
    if source not in SOURCES:
        raise TaskError("source must be manual, chat, email or meeting.")
    priority = _check_priority(fields.get("priority"))
    deadline = _check_deadline(fields.get("deadline"))
    assignee = _check_assignee(fields.get("assignee"))
    detail = fields.get("detail")
    detail = (str(detail).strip() or None) if detail is not None else None
    external_ref = fields.get("external_ref")
    source_owner = (str(fields["source_owner"]).strip() if fields.get("source_owner") else "") or None
    private = 1 if fields.get("private") else 0
    # A text or personal-mail line is private even when the caller forgot the
    # flag. The source owner is the person whose inbox or phone it came from,
    # which for the watchers is the assignee.
    if not private and looks_private(detail, external_ref, 0):
        private = 1
        source_owner = source_owner or assignee
    elif private and not source_owner:
        source_owner = assignee

    needs_review = bool(fields.get("needs_review"))
    from . import task_board  # noqa: PLC0415
    calendar_on = 1 if task_board.calendar() else 0
    now = _now()
    task_id = _new_id()
    conn = _ensure()
    conn.execute(
        "INSERT INTO tasks (task_id, title, detail, assignee, created_by, source, source_ref, "
        "priority, deadline, status, stale, created_at, updated_at, external_ref, "
        "private, source_owner, reviewed_at, calendar_on) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', 0, ?, ?, ?, ?, ?, ?, ?)",
        (task_id, title, detail, assignee, created_by, source, fields.get("source_ref"),
         priority, deadline, now, now, external_ref, private, source_owner,
         None if needs_review else REVIEW_NOT_REQUIRED, calendar_on),
    )
    conn.commit()
    _bump(f"tasks_created.{source}")
    if needs_review:
        # Waiting in its person's Approvals: no feed line, no assignment push
        # until it is kept.
        _bump("tasks_review_waiting")
        return get(task_id)

    # "Created a task: Call the title company — for Omar Reyes". The id, the
    # source slug and the priority word are internal: they live in `detail`.
    by_name = _display_name(created_by)
    headline = f"Created a task: {title}"
    if assignee:
        headline += f" — for {_display_name(assignee)}"
    detail_line = (f"{task_id} · {SOURCE_DISPLAY.get(source, source)} · priority {priority}"
                   f" · added by {by_name}")
    if deadline:
        detail_line += f" · due {deadline}"
    owner = assignee or (created_by if created_by != "jarvis" else None)
    _emit(headline, detail_line, "task.created", task_id, assignee, owner)

    # Delegation is its own event: "follow-through" on the feed means seeing
    # that the work moved from one person to another, not just that it exists.
    #
    # ONLY WHEN A PERSON DELEGATED IT. When Jarvis files a task for someone the
    # created headline already says "— for Omar Fennick" and the detail says
    # "added by Jarvis", so a second "Assigned … from Jarvis" line states the
    # same fact twice — two rows in the tenant's feed for one thing that
    # happened. A person handing work to someone else is the case worth its
    # own row.
    if assignee and assignee != created_by and created_by != "jarvis":
        _emit(f"Assigned {title} to {_display_name(assignee)}, from {by_name}",
              f"{task_id} · assignee {assignee} · by {created_by}",
              "task.assigned", task_id, assignee, assignee)
        _push_assigned(task_id, assignee, created_by)
    return get(task_id)


def update(task_id: str, **fields: Any) -> Dict[str, Any]:
    """PARTIAL update over title/detail/priority/deadline. Only keys passed are
    touched — a whole-row write from the UI would silently revert a change the
    chat bridge made between the read and the save."""
    current = get(task_id)
    if current is None:
        raise TaskNotFound(task_id)
    sets: Dict[str, Any] = {}
    for k, v in fields.items():
        if k not in EDITABLE:
            continue
        if k == "title":
            v = (v or "").strip()
            if not v:
                raise TaskError("A task needs a title.")
        elif k == "priority":
            v = _check_priority(v)
        elif k == "deadline":
            v = _check_deadline(v)
        elif k == "detail":
            v = (str(v).strip() or None) if v is not None else None
        sets[k] = v
    if not sets:
        return current
    conn = _ensure()
    conn.execute(
        f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in sets)}, updated_at = ? WHERE task_id = ?",
        [*sets.values(), _now(), task_id],
    )
    conn.commit()
    return get(task_id)


def set_status(task_id: str, status: str, by: str) -> Dict[str, Any]:
    """open | in_progress | done. Archiving is set_archived(); it is a status
    too, but a different kind of decision, so it has its own front door."""
    status = (status or "").strip().lower()
    if status not in ("open", "in_progress", "done"):
        raise TaskError("Status must be open, in_progress or done.")
    current = get(task_id)
    if current is None:
        raise TaskNotFound(task_id)
    now = _now()
    conn = _ensure()
    if status == "done":
        conn.execute("UPDATE tasks SET status = 'done', completed_at = ?, updated_at = ? "
                     "WHERE task_id = ?", (now, now, task_id))
        conn.commit()
        if current["status"] != "done":
            _bump("tasks_completed")
            try:
                opened = datetime.fromisoformat(current["created_at"])
                secs = int((datetime.fromisoformat(now) - opened).total_seconds())
                _bump("tasks_completion_seconds", max(0, secs))
                _bump("tasks_completion_count")
            except Exception:
                pass
            # The "zero missed deadlines" number: done on or before the day it
            # was due (tenant-local date compare; a deadline is a date, not a
            # moment), late, or no deadline to judge by.
            try:
                dl = (current.get("deadline") or "")[:10]
                if not dl:
                    _bump("tasks_completed_no_deadline")
                elif _today().isoformat() <= dl:
                    _bump("tasks_completed_on_time")
                else:
                    _bump("tasks_completed_late")
            except Exception:
                pass
            days = get(task_id)["days_open"]
            _emit(f"Completed: {current['title']}",
                  f"{task_id} · completed by {by} · open {days} day{'s' if days != 1 else ''}",
                  "task.completed", task_id, current.get("assignee"),
                  current.get("assignee") or (current["created_by"]
                                              if current["created_by"] != "jarvis" else None))
            try:
                from . import task_calendar
                task_calendar.drop(task_id)
                task_calendar.take_off(get(task_id))
            except Exception:
                _bump("task_calendar_drop_failed")
    else:
        # Leaving `done` clears completed_at: a reopened task is open again,
        # not a finished one with a stale timestamp. No feed event for a
        # status nudge — it is not something Jarvis did.
        conn.execute("UPDATE tasks SET status = ?, completed_at = NULL, updated_at = ? "
                     "WHERE task_id = ?", (status, now, task_id))
        conn.commit()
    return get(task_id)


def assign(task_id: str, assignee: Optional[str], by: str) -> Dict[str, Any]:
    current = get(task_id)
    if current is None:
        raise TaskNotFound(task_id)
    assignee = _check_assignee(assignee)
    if assignee != current.get("assignee") and current.get("calendar_event_id"):
        # The event is on the old person's calendar; the morning job (or the
        # next toggle) puts it on the new person's.
        try:
            from . import task_calendar
            task_calendar.take_off(current)
        except Exception:
            _bump("task_calendar_move_failed")
    conn = _ensure()
    conn.execute("UPDATE tasks SET assignee = ?, updated_at = ? WHERE task_id = ?",
                 (assignee, _now(), task_id))
    conn.commit()
    if assignee and assignee != current.get("assignee"):
        by_name = _display_name(by)
        headline = f"Assigned {current['title']} to {_display_name(assignee)}"
        if by != assignee:
            headline += f", from {by_name}"
        _emit(headline, f"{task_id} · assignee {assignee} · by {by}",
              "task.assigned", task_id, assignee, assignee)
        _push_assigned(task_id, assignee, by)
    return get(task_id)


def set_archived(task_id: str, archived: bool = True, by: Optional[str] = None) -> Dict[str, Any]:
    current = get(task_id)
    if current is None:
        raise TaskNotFound(task_id)
    conn = _ensure()
    if archived:
        conn.execute("UPDATE tasks SET status = 'archived', updated_at = ? WHERE task_id = ?",
                     (_now(), task_id))
        conn.commit()
        if current.get("calendar_event_id"):
            try:
                from . import task_calendar
                task_calendar.take_off(get(task_id))
            except Exception:
                _bump("task_calendar_drop_failed")
    else:
        conn.execute("UPDATE tasks SET status = 'open', updated_at = ? WHERE task_id = ?",
                     (_now(), task_id))
    conn.commit()
    return get(task_id)


def soft_delete(task_id: str, by: str) -> Dict[str, Any]:
    """Hide a task everywhere, recoverably. Returns the deleted row.

    The calendar event comes off FIRST: the broker proves a task's event write
    against the live row, and the morning job retries a removal that failed
    here (calendar_due still sees a deleted row that holds an event).
    """
    current = get(task_id)
    if current is None:
        raise TaskNotFound(task_id)
    if current.get("calendar_event_id"):
        try:
            from . import task_calendar
            task_calendar.take_off(current)
        except Exception:
            _bump("task_calendar_drop_failed")
    now = _now()
    conn = _ensure()
    conn.execute("UPDATE tasks SET deleted_at = ?, deleted_by = ?, updated_at = ? "
                 "WHERE task_id = ? AND deleted_at IS NULL", (now, by, now, task_id))
    conn.commit()
    _bump("tasks_deleted")
    log.info("tasks: %s deleted by %s", task_id, by)
    return get(task_id, include_deleted=True)


def restore(task_id: str, by: str) -> Dict[str, Any]:
    """Undo soft_delete. The task comes back with the status it had; a task
    switched onto the calendar is put back by the morning job."""
    current = get(task_id, include_deleted=True)
    if current is None:
        raise TaskNotFound(task_id)
    if not current.get("deleted_at"):
        raise TaskError("That task is not deleted.")
    conn = _ensure()
    conn.execute("UPDATE tasks SET deleted_at = NULL, deleted_by = NULL, updated_at = ? WHERE task_id = ?",
                 (_now(), task_id))
    conn.commit()
    _bump("tasks_restored")
    log.info("tasks: %s restored by %s (deleted by %s at %s)", task_id, by,
             current.get("deleted_by"), current.get("deleted_at"))
    return get(task_id)


def deleted_list(person: Optional[str], role: Optional[str], only_by: Optional[str] = None,
                 limit: int = 100) -> List[Dict[str, Any]]:
    """Recently deleted tasks this person may see, newest deletion first.
    only_by narrows to the ones that person deleted."""
    clause, args = _scope_sql(person, role, deleted=True)
    sql = f"SELECT * FROM tasks WHERE {clause}"
    if only_by:
        sql += " AND deleted_by = ?"
        args = [*args, only_by]
    sql += " ORDER BY deleted_at DESC LIMIT ?"
    today = _today()
    rows = _ensure().execute(sql, [*args, int(limit)]).fetchall()
    return [present(_row(r, today), person) for r in rows]


def set_calendar(task_id: str, on: bool) -> Dict[str, Any]:
    """The task's calendar switch. The event itself is task_calendar's."""
    if get(task_id) is None:
        raise TaskNotFound(task_id)
    conn = _ensure()
    conn.execute("UPDATE tasks SET calendar_on = ?, updated_at = ? WHERE task_id = ?",
                 (1 if on else 0, _now(), task_id))
    conn.commit()
    _bump("tasks_calendar_on" if on else "tasks_calendar_off")
    return get(task_id)


def set_calendar_event(task_id: str, event_id: Optional[str], day: Optional[str]) -> None:
    """Where the task's event is now; (None, None) once it is off the calendar.
    Not updated_at: the event moving is not the task changing."""
    conn = _ensure()
    conn.execute("UPDATE tasks SET calendar_event_id = ?, calendar_day = ? WHERE task_id = ?",
                 (event_id, day, task_id))
    conn.commit()


def calendar_due() -> List[Dict[str, Any]]:
    """Tasks the morning job looks at: unfinished, reviewed and switched on, or
    holding an event they should no longer have."""
    rows = _ensure().execute(
        "SELECT * FROM tasks WHERE (calendar_on = 1 AND status IN ('open','in_progress') AND " + _on_list() +
        ") OR calendar_event_id IS NOT NULL ORDER BY created_at").fetchall()
    return [_row(r) for r in rows]


def by_calendar_event(event_id: str) -> Optional[Dict[str, Any]]:
    r = _ensure().execute("SELECT * FROM tasks WHERE calendar_event_id = ?", (event_id,)).fetchone()
    return _row(r) if r else None


def set_stale(task_id: str, stale: bool = True, by: str = "jarvis") -> Dict[str, Any]:
    """The staleness sweep's entry point (PROMPT 4). Emits only on the flip to
    quiet — a sweep that re-marks the same task every night must not re-post."""
    current = get(task_id)
    if current is None:
        raise TaskNotFound(task_id)
    conn = _ensure()
    conn.execute("UPDATE tasks SET stale = ? WHERE task_id = ?", (1 if stale else 0, task_id))
    conn.commit()
    if stale and not current["stale"]:
        _emit(f"{current['title']} has gone quiet",
              f"{task_id} · no activity since {current['updated_at'][:10]} · flagged by {by}",
              "task.stale", task_id, current.get("assignee"),
              current.get("assignee") or (current["created_by"]
                                          if current["created_by"] != "jarvis" else None))
    return get(task_id)


def record_digest(digest_id: str, recipient: str, rfc_message_id: str,
                  gmail_id: Optional[str], positions: Iterable[Tuple[int, str]]) -> None:
    conn = _ensure()
    now = _now()
    for position, task_id in positions:
        conn.execute(
            "INSERT OR REPLACE INTO digest_map "
            "(digest_id, recipient, sent_at, rfc_message_id, gmail_id, position, task_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (digest_id, recipient, now, rfc_message_id, gmail_id, position, task_id))
    conn.commit()


def latest_digest_rfc_message_id() -> Optional[str]:
    """The Message-ID of the most recently sent digest, or None if none has
    been sent. What a test reply threads onto when it says "the latest one"."""
    row = _ensure().execute(
        "SELECT rfc_message_id FROM digest_map ORDER BY sent_at DESC LIMIT 1").fetchone()
    return row["rfc_message_id"] if row else None


def digest_positions(rfc_message_id: str) -> List[Tuple[int, str, str]]:
    """(position, task_id, digest_id) for the digest sent under this RFC
    Message-ID — what a "done 3" reply resolves against for a store tenant."""
    rows = _ensure().execute(
        "SELECT position, task_id, digest_id FROM digest_map WHERE rfc_message_id = ? "
        "ORDER BY position", (rfc_message_id,)).fetchall()
    return [(int(r["position"]), r["task_id"], r["digest_id"]) for r in rows]


def claim_digest_reply(reply_message_id: str) -> bool:
    """True the first time this reply is seen; False ever after."""
    if not reply_message_id:
        return True
    conn = _ensure()
    cur = conn.execute("INSERT OR IGNORE INTO digest_replies (reply_message_id, claimed_at) "
                       "VALUES (?, ?)", (reply_message_id, _now()))
    conn.commit()
    return cur.rowcount == 1


# ── reads ─────────────────────────────────────────────────────────────────────

def get(task_id: str, include_deleted: bool = False) -> Optional[Dict[str, Any]]:
    """A deleted task is None unless asked for, so every write and every
    caller that looks a task up by id treats it as gone."""
    sql = "SELECT * FROM tasks WHERE task_id = ?" + ("" if include_deleted else f" AND {_NOT_DELETED}")
    r = _ensure().execute(sql, (task_id,)).fetchone()
    return _row(r) if r else None


def find_by_source_ref(source: str, source_ref: str) -> List[Dict[str, Any]]:
    """Every task derived from this source record, ANY status, deleted too.

    The sweep's "already converted" check. Any status on purpose: a thread
    whose task was done, archived or deleted has still been converted, and
    converting it again would hand the team the same work twice.
    """
    rows = _ensure().execute(
        "SELECT * FROM tasks WHERE source = ? AND source_ref = ? ORDER BY created_at ASC",
        (source, source_ref)).fetchall()
    return [_row(r) for r in rows]


def find_open_by_title(title: str) -> List[Dict[str, Any]]:
    """Active tasks whose title normalises to the same key — the chat bridge's
    duplicate check. A LIST: the caller decides what a match means."""
    key = normalise_title(title)
    if not key:
        return []
    out = []
    for r in _ensure().execute(
        f"SELECT * FROM tasks WHERE status IN ('open','in_progress') AND {_NOT_DELETED} "
        "ORDER BY created_at ASC"
    ).fetchall():
        row = _row(r)
        if normalise_title(row["title"]) == key:
            out.append(row)
    return out


def created_since(ts: str, source: Optional[str] = None) -> List[Dict[str, Any]]:
    """Tasks written since `ts` (an ISO UTC timestamp), oldest first.

    Deliberately NOT built on query(): this has to see a task that was created
    AND archived (or deleted) inside the same window, because the question it
    answers is "did anything get written just now", not "what is on the list".
    The watchers' duplicate checks rely on that: a task someone just deleted
    is not filed again from the same message.
    """
    sql = "SELECT * FROM tasks WHERE created_at >= ?"
    args: List[Any] = [ts]
    if source:
        sql += " AND source = ?"
        args.append(source)
    sql += " ORDER BY created_at ASC"
    return [_row(r) for r in _ensure().execute(sql, args).fetchall()]


def query(status: Union[None, str, Sequence[str]] = None,
          priority: Optional[str] = None, assignee: Optional[str] = None,
          stale: Optional[bool] = None, archived: bool = False) -> List[Dict[str, Any]]:
    """The team list. Filters are SQL. Newest open work is first and finished
    work sinks, so a task added today sits above one from last month."""
    sql = ["SELECT * FROM tasks WHERE status " + ("= 'archived'" if archived else "!= 'archived'"),
           f"AND {_on_list()}"]
    args: List[Any] = []
    if status:
        wanted = [status] if isinstance(status, str) else list(status)
        sql.append(f"AND status IN ({', '.join('?' for _ in wanted)})")
        args.extend(wanted)
    if priority:
        sql.append("AND priority = ?"); args.append(priority)
    if assignee:
        sql.append("AND assignee = ?"); args.append(assignee)
    if stale is not None:
        sql.append("AND stale = ?"); args.append(1 if stale else 0)
    sql.append("ORDER BY created_at DESC")
    today = _today()
    rows = [_row(r, today) for r in _ensure().execute(" ".join(sql), args).fetchall()]
    # Newest work at the top. Finished work stays underneath, still newest first
    # among itself. Priority and deadline stay on the row; they do not reorder it.
    rows.sort(key=lambda t: t["created_at"], reverse=True)
    rows.sort(key=lambda t: t["status"] == "done")
    return rows


def counts() -> Dict[str, int]:
    """Unscoped totals. The screen uses counts_for(), which hides private rows."""
    return counts_for(None, None, unscoped=True)


# ── who may see a task ────────────────────────────────────────────────────────
#
# A task taken from one person's texts, personal mail, or calls is private to
# the source owner, plus anyone it is explicitly assigned to, plus a real
# person who created it. Another admin or owner does not see it by role.
# A break-glass operator does not see it at all. Everything else is the
# shared team list.
#
# Someone who can see the row but is not the source owner gets the source
# line replaced with PRIVATE_LINE. Chat names, phone numbers, and subjects
# do not leave the source owner's session.

PRIVATE_LINE = "From a private source"
_RANK = "CASE WHEN status = 'done' THEN 1 ELSE 0 END"


def looks_private(detail: Optional[str], external_ref: Optional[str], private: Any = 0) -> bool:
    if int(private or 0) == 1:
        return True
    ref = external_ref or ""
    text = detail or ""
    if ref.startswith("imessage:") or ref.startswith("gmail:"):
        return True
    if "texts, chat:" in text:
        return True
    if text.startswith("From ") and ", subject:" in text:
        return True
    return False


def _private_sql() -> str:
    """Rows whose source is one person's phone or mailbox."""
    return (
        "(COALESCE(private, 0) = 1 "
        "OR IFNULL(external_ref, '') LIKE 'imessage:%' "
        "OR IFNULL(external_ref, '') LIKE 'gmail:%' "
        "OR IFNULL(detail, '') LIKE '%texts, chat:%' "
        "OR (IFNULL(detail, '') LIKE 'From %' AND IFNULL(detail, '') LIKE '%, subject:%'))"
    )


def _scope_sql(person: Optional[str], role: Optional[str], unscoped: bool = False,
               deleted: bool = False) -> Tuple[str, List[Any]]:
    """The WHERE fragment for one viewer. unscoped is the internal full table.
    A task waiting for review (reviewed_at NULL) or deleted is on no list;
    deleted=True is the Recently deleted list instead."""
    base = f"{_REVIEWED} AND deleted_at IS NOT NULL" if deleted else _on_list()
    if unscoped:
        return base, []
    shape = _private_sql()
    if not person or role == "operator":
        return f"{base} AND NOT {shape}", []
    return (
        f"{base} AND (NOT {shape} OR source_owner = ? OR assignee = ? "
        f"OR (created_by = ? AND created_by != 'jarvis'))",
        [person, person, person],
    )


_REVIEWED = "reviewed_at IS NOT NULL"
_NOT_DELETED = "deleted_at IS NULL"


def _on_list() -> str:
    """Reviewed and not deleted. Built per call, so a canary that swaps either
    clause is the clause every list actually runs."""
    return f"{_REVIEWED} AND {_NOT_DELETED}"


def review_queue(person: Optional[str]) -> List[Dict[str, Any]]:
    """Tasks from this person's texts waiting for them to keep or dismiss,
    oldest first. Only the source owner reviews: the texts were theirs."""
    if not person:
        return []
    rows = _ensure().execute(
        "SELECT * FROM tasks WHERE reviewed_at IS NULL AND status IN ('open','in_progress') "
        f"AND {_NOT_DELETED} AND source_owner = ? ORDER BY created_at ASC", (person,)).fetchall()
    return [present(_row(r), person) for r in rows]


def review(task_id: str, decision: str, by: str) -> Dict[str, Any]:
    """Keep (it joins the list, with its feed line) or dismiss (archived).
    TaskNotFound for an unknown id; TaskError when it is not waiting or the
    decision is unknown. Recorded once: the update is conditional on NULL."""
    decision = (decision or "").strip().lower()
    if decision not in (REVIEW_KEEP, REVIEW_DISMISS):
        raise TaskError("Decision must be keep or dismiss.")
    current = get(task_id)
    if current is None:
        raise TaskNotFound(task_id)
    now = _now()
    conn = _ensure()
    status_sql = ", status = 'archived'" if decision == REVIEW_DISMISS else ""
    cur = conn.execute(f"UPDATE tasks SET reviewed_at = ?, updated_at = ?{status_sql} "
                       "WHERE task_id = ? AND reviewed_at IS NULL", (now, now, task_id))
    conn.commit()
    if cur.rowcount != 1:
        raise TaskError("That task is not waiting for review.")
    _bump(f"tasks_review_{decision}")
    if decision == REVIEW_KEEP:
        assignee = current.get("assignee")
        line = f"{task_id} · {SOURCE_DISPLAY.get(current['source'], current['source'])} · priority " \
               f"{current['priority']} · kept from texts by {_display_name(by)}"
        if current.get("deadline"):
            line += f" · due {current['deadline']}"
        headline = f"Created a task: {current['title']}"
        if assignee:
            headline += f" — for {_display_name(assignee)}"
        _emit(headline, line, "task.created", task_id, assignee, assignee)
    return get(task_id)


def can_see(task: Dict[str, Any], person: Optional[str], role: Optional[str]) -> bool:
    if not looks_private(task.get("detail"), task.get("external_ref"), task.get("private")):
        return True
    if role == "operator" or not person:
        return False
    if person == task.get("source_owner"):
        return True
    if task.get("assignee") and person == task.get("assignee"):
        return True
    created = task.get("created_by")
    return bool(created and created != "jarvis" and person == created)


def present(task: Dict[str, Any], person: Optional[str]) -> Dict[str, Any]:
    """The row a session may be given. Source lines stay with the source owner."""
    row = dict(task)
    private = looks_private(row.get("detail"), row.get("external_ref"), row.get("private"))
    if private and person != row.get("source_owner"):
        row["detail"] = PRIVATE_LINE
        row["source_ref"] = None
        row["external_ref"] = None
    return row


def _backfill_private(conn: sqlite3.Connection) -> int:
    """Mark existing text and personal-mail tasks private. Idempotent.

    Does not delete anything. A second run matches nothing because those
    rows are already private = 1. source_owner stays the assignee, which is
    the person the watcher filed the task for.
    """
    cur = conn.execute(
        f"""UPDATE tasks
               SET private = 1,
                   source_owner = COALESCE(source_owner, assignee)
             WHERE COALESCE(private, 0) = 0
               AND assignee IS NOT NULL
               AND {_private_sql()}"""
    )
    return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0


def backfill_private() -> int:
    """The same update init() runs, for a one-shot after an upgrade."""
    conn = _ensure()
    marked = _backfill_private(conn)
    conn.commit()
    if marked:
        log.info("tasks: marked %s existing private-source task(s)", marked)
        _bump("tasks_private_backfill", marked)
    return marked


def _split_cursor(cursor: str) -> Tuple[int, str, str]:
    parts = (cursor or "").split("\t")
    if len(parts) != 3:
        raise TaskError("The page cursor is not one this list issued.")
    try:
        rank = int(parts[0])
    except ValueError:
        raise TaskError("The page cursor is not one this list issued.")
    if rank not in (0, 1) or not parts[1] or not parts[2]:
        raise TaskError("The page cursor is not one this list issued.")
    return rank, parts[1], parts[2]


def _cursor_of(row: Dict[str, Any]) -> str:
    rank = 1 if row.get("status") == "done" else 0
    return f"{rank}\t{row['created_at']}\t{row['task_id']}"


def _where(status: Union[None, str, Sequence[str]] = None,
           priority: Optional[str] = None, assignee: Optional[str] = None,
           stale: Optional[bool] = None, archived: bool = False,
           person: Optional[str] = None, role: Optional[str] = None,
           unscoped: bool = False) -> Tuple[str, List[Any]]:
    sql = ["status " + ("= 'archived'" if archived else "!= 'archived'")]
    args: List[Any] = []
    if status:
        wanted = [status] if isinstance(status, str) else list(status)
        sql.append(f"status IN ({', '.join('?' for _ in wanted)})")
        args.extend(wanted)
    if priority:
        sql.append("priority = ?")
        args.append(priority)
    if assignee:
        sql.append("assignee = ?")
        args.append(assignee)
    if stale is not None:
        sql.append("stale = ?")
        args.append(1 if stale else 0)
    clause, cargs = _scope_sql(person, role, unscoped=unscoped)
    sql.append(clause)
    args.extend(cargs)
    return " AND ".join(sql), args


def _after_cursor(cursor: str) -> Tuple[str, List[Any]]:
    rank, created_at, task_id = _split_cursor(cursor)
    return (
        f"({_RANK} > ? OR ({_RANK} = ? AND created_at < ?) "
        f"OR ({_RANK} = ? AND created_at = ? AND task_id < ?))",
        [rank, rank, created_at, rank, created_at, task_id],
    )


def query_page(status: Union[None, str, Sequence[str]] = None,
               priority: Optional[str] = None, assignee: Optional[str] = None,
               stale: Optional[bool] = None, archived: bool = False,
               person: Optional[str] = None, role: Optional[str] = None,
               limit: Optional[int] = None, cursor: Optional[str] = None
               ) -> Tuple[List[Dict[str, Any]], Optional[str], int]:
    """One page of the tasks this person may see, plus the next cursor.

    Order matches the unpaged list: open work first, newest first, finished
    work underneath. The cursor is that order, so a page never skips or
    repeats. `count` is the full filtered total, not the page length.
    """
    where, args = _where(status, priority, assignee, stale, archived, person, role)
    page_where, page_args = where, list(args)
    if cursor:
        extra, extra_args = _after_cursor(cursor)
        page_where = f"{where} AND {extra}"
        page_args.extend(extra_args)
    conn = _ensure()
    today = _today()
    total = conn.execute(f"SELECT COUNT(*) FROM tasks WHERE {where}", args).fetchone()[0]
    sql = (
        f"SELECT * FROM tasks WHERE {page_where} "
        f"ORDER BY {_RANK}, created_at DESC, task_id DESC"
    )
    qargs = page_args
    if limit:
        sql += " LIMIT ?"
        qargs.append(int(limit) + 1)
    fetched = [_row(r, today) for r in conn.execute(sql, qargs).fetchall()]
    next_cursor = None
    if limit and len(fetched) > limit:
        fetched = fetched[:limit]
        next_cursor = _cursor_of(fetched[-1])
    return [present(r, person) for r in fetched], next_cursor, int(total)


def counts_for(person: Optional[str], role: Optional[str], unscoped: bool = False) -> Dict[str, int]:
    """Counts over the rows this person may see, not the page and not the table."""
    clause, args = _scope_sql(person, role, unscoped=unscoped)
    conn = _ensure()
    today = _today().isoformat()

    def one(extra: str, extra_args: Sequence[Any] = ()) -> int:
        return conn.execute(
            f"SELECT COUNT(*) FROM tasks WHERE {clause} AND {extra}",
            list(args) + list(extra_args),
        ).fetchone()[0]

    return {
        "open": one("status = 'open'"),
        "in_progress": one("status = 'in_progress'"),
        "done": one("status = 'done'"),
        "stale": one("stale = 1 AND status IN ('open','in_progress')"),
        "overdue": one("deadline < ? AND status IN ('open','in_progress')", (today,)),
        "archived": one("status = 'archived'"),
    }


def assignee_choices(person: Optional[str], role: Optional[str]) -> List[Dict[str, str]]:
    """Who-chips for the visible list, not just the page on screen."""
    clause, args = _scope_sql(person, role)
    rows = _ensure().execute(
        f"SELECT DISTINCT assignee FROM tasks WHERE {clause} "
        "AND status != 'archived' AND assignee IS NOT NULL ORDER BY assignee",
        args,
    ).fetchall()
    return [{"person_key": r[0], "name": _display_name(r[0]) or r[0]} for r in rows]


def hidden_task_ids(task_ids: Iterable[str], person: Optional[str], role: Optional[str]) -> set:
    """Task ids in this batch that this person must not see, including titles.
    A deleted task's feed lines are hidden from everyone until it is restored."""
    ids = [str(t) for t in task_ids if t]
    if not ids:
        return set()
    marks = ", ".join("?" for _ in ids)
    rows = _ensure().execute(
        f"SELECT * FROM tasks WHERE task_id IN ({marks})", ids).fetchall()
    hidden = set()
    for r in rows:
        task = dict(r)
        if task.get("deleted_at") or not can_see(task, person, role):
            hidden.add(task["task_id"])
    return hidden


def open_for(person: Optional[str], role: Optional[str], limit: int = 50) -> List[Dict[str, Any]]:
    """Open work this person may see. The digest and Ask must use this, not query()."""
    rows, _, _ = query_page(status=ACTIVE, person=person, role=role, limit=limit)
    return rows
