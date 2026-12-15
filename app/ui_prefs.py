"""Per-person look of the app: which sidebar sections are folded.

One row per (person, key) in accounts.db's ui_prefs. The keys are a closed
set, each with its own check, so this never becomes a place to park data.
Nothing here is shared: a person reads and writes only their own rows.
"""
import json
from datetime import datetime, timezone
from typing import Any, Callable, Dict

from . import accounts

# Category ids, or "_channels" for the ungrouped list.
_SECTION_ID_MAX = 40
_SECTIONS_MAX = 100


def _sections(value: Any) -> list:
    if not isinstance(value, list) or len(value) > _SECTIONS_MAX:
        raise ValueError(f"Give a list of up to {_SECTIONS_MAX} section ids.")
    out = []
    for v in value:
        if not isinstance(v, str) or not 0 < len(v) <= _SECTION_ID_MAX:
            raise ValueError("Each section id is 1-40 characters.")
        if v not in out:
            out.append(v)
    return out


KEYS: Dict[str, Callable[[Any], Any]] = {
    "sidebar.collapsed": _sections,
}
DEFAULTS: Dict[str, Any] = {"sidebar.collapsed": []}


def get_all(person_key: str) -> Dict[str, Any]:
    out = dict(DEFAULTS)
    rows = accounts._ensure().execute(
        "SELECT key, value FROM ui_prefs WHERE person_key = ?", (person_key,)).fetchall()
    for r in rows:
        if r["key"] in KEYS:
            try:
                out[r["key"]] = json.loads(r["value"])
            except ValueError:
                pass
    return out


def put(person_key: str, key: str, value: Any) -> Dict[str, Any]:
    """KeyError for a key outside the set, ValueError for a bad value."""
    check = KEYS[key]
    clean = check(value)
    conn = accounts._ensure()
    with conn:
        conn.execute(
            "INSERT INTO ui_prefs (person_key, key, value, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(person_key, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (person_key, key, json.dumps(clean), datetime.now(timezone.utc).isoformat()))
    return get_all(person_key)
