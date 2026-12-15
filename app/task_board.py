"""The task board's tenant settings (runtime app.task_board, set by the provisioner).

team_edits: anyone on the team may tick a task done, set its priority,
    reassign it, archive it and put it on their calendar, not only its
    assignee and the admins. The API enforces it; the screens only reflect it.
calendar: a task can sit on its person's own Google Calendar as an all-day
    event. New tasks start with it on; existing tasks are left off. Each
    morning the job moves an unfinished task's event to today; finishing or
    archiving it takes the event off.
roll_at: the local time the morning job runs (HH:MM, default 05:00).

Both default off, so a tenant without the block keeps the old rules.
"""
import re
from typing import Any, Dict

ROLL_AT_DEFAULT = "05:00"
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def settings() -> Dict[str, Any]:
    import tenant_config  # noqa: PLC0415
    raw = tenant_config.get("app.task_board", {}) or {}
    if not isinstance(raw, dict):
        raw = {}
    roll_at = str(raw.get("roll_at") or ROLL_AT_DEFAULT)
    return {"team_edits": raw.get("team_edits") is True, "calendar": raw.get("calendar") is True,
            "roll_at": roll_at if _HHMM.match(roll_at) else ROLL_AT_DEFAULT}


def _shared() -> None:
    import sys  # noqa: PLC0415
    from . import config  # noqa: PLC0415
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))


def team_edits() -> bool:
    try:
        _shared()
        return settings()["team_edits"]
    except Exception:
        return False


def calendar() -> bool:
    try:
        _shared()
        return settings()["calendar"]
    except Exception:
        return False
