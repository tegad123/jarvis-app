"""Calendar events that belong to a task.

Two kinds. Older links live in a small file beside the task database; marking
the task done takes those events off Spencer's calendar.

The task board's own event (task_board.calendar): a switched-on task sits on
its person's own calendar as an all-day event. Each morning roll() moves an
unfinished task's event to today; done, archived or switched off takes it off.
The event id and day live on the task row (calendar_event_id, calendar_day).
The person is the assignee, or the person who made it; a task Yamin filed for
nobody goes on no one's calendar. A person without Google connected is
skipped and counted, and picked up the morning after they connect.

A removal or move that does not happen is logged and counted; the task still
changes.
"""
import fcntl
import json
import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

log = logging.getLogger("app.task_calendar")


def _path():
    from . import config
    return config.HERMES_HOME / "state" / "task_calendar.json"


def _load() -> Dict[str, List[str]]:
    path = _path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        log.error("task_calendar: the link file could not be read (%s)", type(exc).__name__)
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): [str(i) for i in v] for k, v in raw.items() if isinstance(v, list)}


def _save(data: Dict[str, List[str]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def remember(task_id: str, event_id: str) -> None:
    data = _load()
    ids = data.setdefault(task_id, [])
    if event_id not in ids:
        ids.append(event_id)
    _save(data)


def drop(task_id: str) -> None:
    """Take this task's events off the calendar. Never raises."""
    data = _load()
    ids = data.get(task_id) or []
    if not ids:
        return
    from . import approvals, broker
    from . import threads as threads_mod
    kept = []
    for event_id in ids:
        try:
            status, content = broker.gate_google(
                "calendar", "v3", "events.delete",
                {"calendarId": "primary", "eventId": event_id},
                {"run": "", "session": "", "task": task_id, "skill": "tasks",
                 "source": f"task:{task_id}"},
                person="owner",
            )
        except Exception as exc:
            threads_mod.bump_counter("task_calendar_remove_failed")
            log.error("task_calendar: could not remove an event for %s (%s)", task_id, type(exc).__name__)
            kept.append(event_id)
            continue
        if status != 200 and content.get("error") == "approval_required":
            try:
                approvals.decide(content["approval_id"], "approved", "owner", via="task_completed")
                status = 200
            except Exception as exc:
                threads_mod.bump_counter("task_calendar_remove_failed")
                log.error("task_calendar: the removal for %s was not approved (%s)", task_id, type(exc).__name__)
                kept.append(event_id)
                continue
        if status == 200:
            threads_mod.bump_counter("task_calendar_removed")
            log.info("task_calendar: took an event off the calendar because %s was completed", task_id)
        else:
            threads_mod.bump_counter("task_calendar_remove_failed")
            log.error("task_calendar: an event for %s stayed on the calendar (%s)", task_id, content.get("error") or status)
            kept.append(event_id)
    if kept:
        data[task_id] = kept
    else:
        data.pop(task_id, None)
    try:
        _save(data)
    except OSError as exc:
        log.error("task_calendar: could not update the link file (%s)", type(exc).__name__)


# ── the task board's own event ───────────────────────────────────────────────

EVENT_NOTE = "On your task list. It moves to today each morning until the task is done."
TICK_SECONDS = 600
FIRST_TICK_SECONDS = 60
UNFINISHED = ("open", "in_progress")


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        pass


def person_for(task: Dict[str, Any]) -> Optional[str]:
    if task.get("assignee"):
        return task["assignee"]
    made = task.get("created_by")
    return made if made and made != "jarvis" else None


def _wanted(task: Dict[str, Any]) -> bool:
    from . import task_board  # noqa: PLC0415
    return (task_board.calendar() and bool(task.get("calendar_on")) and task.get("status") in UNFINISHED
            and task.get("reviewed_at") is not None and not task.get("deleted_at")
            and person_for(task) is not None)


def _connected(person: str) -> bool:
    from . import google_connection  # noqa: PLC0415
    try:
        return google_connection.person_status(person)["status"] == google_connection.STATUS_CONNECTED
    except Exception:
        return False


def _gate(task: Dict[str, Any], method: str, params: Dict[str, Any], person: str):
    from . import broker  # noqa: PLC0415
    return broker.gate_google("calendar", "v3", method, params,
                              {"run": "", "session": "", "task": task["task_id"], "skill": "tasks",
                               "source": f"task:{task['task_id']}"}, person=person)


def _body(task: Dict[str, Any], day: date) -> Dict[str, Any]:
    return {"summary": task["title"], "description": EVENT_NOTE,
            "start": {"date": day.isoformat()}, "end": {"date": (day + timedelta(days=1)).isoformat()},
            "transparency": "transparent"}


def put_on(task: Dict[str, Any], day: date) -> str:
    """Add the task's event, or move it to `day`. Returns what happened."""
    from . import tasks_store  # noqa: PLC0415
    person = person_for(task)
    if not person or not _connected(person):
        _bump("task_calendar_not_connected")
        return "not_connected"
    if task.get("calendar_event_id") and task.get("calendar_day") == day.isoformat():
        return "already"
    if task.get("calendar_event_id"):
        status, content = _gate(task, "events.patch",
                                {"calendarId": "primary", "eventId": task["calendar_event_id"],
                                 "body": {k: v for k, v in _body(task, day).items() if k in ("start", "end")}},
                                person)
        if status == 200:
            tasks_store.set_calendar_event(task["task_id"], task["calendar_event_id"], day.isoformat())
            _bump("task_calendar_moved")
            return "moved"
        if content.get("status") not in (404, 410):
            _bump("task_calendar_move_failed")
            log.error("task_calendar: could not move the event for %s (%s)", task["task_id"],
                      content.get("error") or status)
            return "failed"
        # Deleted by hand in Google: add it again.
        tasks_store.set_calendar_event(task["task_id"], None, None)
        task = {**task, "calendar_event_id": None}
        _bump("task_calendar_event_gone")
    status, content = _gate(task, "events.insert", {"calendarId": "primary", "body": _body(task, day)}, person)
    event_id = ((content.get("result") or {}).get("id")) if status == 200 else None
    if not event_id:
        _bump("task_calendar_add_failed")
        log.error("task_calendar: could not add the event for %s (%s)", task["task_id"],
                  content.get("error") or status)
        return "failed"
    tasks_store.set_calendar_event(task["task_id"], event_id, day.isoformat())
    _bump("task_calendar_added")
    return "added"


def take_off(task: Optional[Dict[str, Any]]) -> str:
    """Remove the task's event. Never raises."""
    if not task or not task.get("calendar_event_id"):
        return "none"
    from . import tasks_store  # noqa: PLC0415
    person = person_for(task)
    if not person:
        _bump("task_calendar_remove_failed")
        log.error("task_calendar: the event for %s has no person to remove it from", task["task_id"])
        return "failed"
    try:
        status, content = _gate(task, "events.delete",
                                {"calendarId": "primary", "eventId": task["calendar_event_id"]}, person)
    except Exception as exc:
        status, content = 0, {"error": type(exc).__name__}
    if status == 200 or content.get("status") in (404, 410):
        tasks_store.set_calendar_event(task["task_id"], None, None)
        _bump("task_calendar_removed")
        return "removed"
    _bump("task_calendar_remove_failed")
    log.error("task_calendar: the event for %s stayed on the calendar (%s)", task["task_id"],
              content.get("error") or status)
    return "failed"


def sync(task: Dict[str, Any], today: Optional[date] = None) -> str:
    """Make one task's calendar match its row: on today, or off."""
    from . import tasks_store  # noqa: PLC0415
    if _wanted(task):
        return put_on(task, today or tasks_store._today())
    return take_off(task)


def roll(today: Optional[date] = None) -> Dict[str, int]:
    """The morning job: every switched-on unfinished task on today, every
    other task's event off."""
    from . import broker, task_board, tasks_store  # noqa: PLC0415
    if not task_board.calendar():
        return {"result": "off"}
    if broker.sentinel_mode() == broker.SHADOW:
        _bump("task_calendar_roll_shadowed")
        log.warning("task_calendar: practice mode; the morning calendar job did nothing")
        return {"result": "shadow"}
    today = today or tasks_store._today()
    counts: Dict[str, int] = {}
    for task in tasks_store.calendar_due():
        try:
            out = sync(task, today)
        except Exception as exc:
            out = "failed"
            _bump("task_calendar_sync_failed")
            log.error("task_calendar: %s failed (%s)", task["task_id"], type(exc).__name__)
        counts[out] = counts.get(out, 0) + 1
    _bump("task_calendar_rolls")
    log.info("task_calendar: morning job %s", counts)
    return counts


def _state_path():
    from . import config  # noqa: PLC0415
    return config.HERMES_HOME / "state" / "task_calendar_roll.json"


def tick(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Run roll() once a day, at or after roll_at in the tenant's zone."""
    from . import task_board, tasks_store  # noqa: PLC0415
    if not task_board.calendar():
        return {"result": "off"}
    from . import digest  # noqa: PLC0415
    tz, _ = digest._zone()
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    if local.strftime("%H:%M") < task_board.settings()["roll_at"]:
        return {"result": "not_yet"}
    day = local.date().isoformat()
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text()) if path.exists() else {}
        except (OSError, ValueError):
            state = {}
        if state.get("last_day") == day:
            return {"result": "already", "day": day}
        counts = roll(local.date())
        path.write_text(json.dumps({"last_day": day, "ran_at": local.isoformat(), "counts": counts}) + "\n")
    return {"result": "ran", "day": day, "counts": counts}


def _loop() -> None:
    import time  # noqa: PLC0415
    time.sleep(FIRST_TICK_SECONDS)
    while True:
        try:
            tick()
        except Exception as exc:
            _bump("task_calendar_tick_failed")
            log.exception("task_calendar: tick failed (%s)", type(exc).__name__)
        time.sleep(TICK_SECONDS)


def start() -> None:
    from . import task_board  # noqa: PLC0415
    if not task_board.calendar():
        log.info("task_calendar: task calendar is off for this tenant")
        return
    threading.Thread(target=_loop, name="task-calendar", daemon=True).start()
    log.info("task_calendar: morning job on at %s", task_board.settings()["roll_at"])
