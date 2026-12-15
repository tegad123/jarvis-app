"""Task emails in the owner's own inbox, including mail that only CCs him.

app.owner_inbox_watch in tenant config: {enabled, person}. Off unless enabled;
person is whose inbox (default "owner"). It reads that person's own Google
grant and only reads: users.messages.list and users.messages.get, nothing that
marks, labels, answers or sends (READ_METHODS, enforced in _read).

What reaches the task extractor is kept small. The list asks Gmail only for
inbox mail after the watermark, outside Promotions/Social/Forums/Updates and
not from him. Each message is first read as headers only; mail also addressed
to Jarvis's mailbox is left to that intake, and automated, bulk and mailing
list mail is dropped. Only what is left is read in full and given to the
extractor. The ledger here keeps the Gmail id, the message key, what happened
and the task ids; never a subject, sender or body.

Tasks are filed exactly as Jarvis's inbox files them (the owner's, private).
The same message reaching both inboxes makes one set of tasks: whichever
intake files first claims it (inbox.claim_mail, keyed on Message-ID).

The first run records a watermark and reads nothing older.
"""
import logging
import threading
import time
from email.utils import getaddresses, parseaddr
from typing import Any, Dict, List, Optional

from . import broker, inbox, inbox_watch
from . import threads as threads_mod

log = logging.getLogger("app.owner_inbox_watch")

TICK_SECONDS = 60
FIRST_TICK_SECONDS = 40
PER_TICK = 5
READ_METHODS = ("users.messages.list", "users.messages.get")
SKIPPED_CATEGORIES = ("promotions", "social", "forums", "updates")
META_HEADERS = ["From", "To", "Cc", "Subject", "Date", "Message-ID", "Auto-Submitted", "Precedence",
                "List-Id", "List-Unsubscribe"]
SOURCE = "owner_inbox"
PROMPT = (
    "You read one email from the inbox of Spencer, a real estate agent. He may be a direct recipient "
    "or only CC'd. Reply with JSON only, no markdown. "
    'Shape: {"tasks":[{"title":"","deadline":""}],"calendar":null}. '
    "tasks are concrete things the email asks Spencer or his team to do. deadline is YYYY-MM-DD or empty. "
    "If the email asks nothing of Spencer or his team (an FYI, a newsletter, a receipt, a personal note, "
    "or a request aimed only at someone else), tasks is an empty list. Do not invent tasks. "
    "calendar is always null."
)


class NotReadOnly(RuntimeError):
    pass


def _tc():
    import sys  # noqa: PLC0415
    from . import config  # noqa: PLC0415
    if str(config.SHARED) not in sys.path:
        sys.path.insert(0, str(config.SHARED))
    import tenant_config as tc  # noqa: PLC0415
    return tc


def settings() -> Dict[str, Any]:
    try:
        raw = _tc().get("app.owner_inbox_watch", {}, announce=False) or {}
    except Exception as exc:
        threads_mod.bump_counter("owner_inbox_config_unreadable")
        log.error("owner_inbox_watch: config unreadable (%s); not watching", type(exc).__name__)
        return {"enabled": False, "person": "owner"}
    if not isinstance(raw, dict):
        raw = {}
    person = raw.get("person") if isinstance(raw.get("person"), str) and raw.get("person") else "owner"
    return {"enabled": raw.get("enabled") is True, "person": person}


def _ledger():
    conn = inbox._ledger()
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_mail (
        gmail_id TEXT PRIMARY KEY, message_key TEXT, status TEXT NOT NULL, task_ids TEXT, note TEXT,
        created_at TEXT NOT NULL)""")
    conn.commit()
    return conn


def seen(gmail_id: str) -> bool:
    return _ledger().execute("SELECT 1 FROM owner_mail WHERE gmail_id=?", (gmail_id,)).fetchone() is not None


def remember(gmail_id: str, status: str, *, key: str = "", task_ids: str = "", note: str = "") -> None:
    from datetime import datetime, timezone  # noqa: PLC0415
    conn = _ledger()
    conn.execute(
        """INSERT INTO owner_mail (gmail_id, message_key, status, task_ids, note, created_at) VALUES (?,?,?,?,?,?)
           ON CONFLICT(gmail_id) DO UPDATE SET status=excluded.status, task_ids=excluded.task_ids,
             note=excluded.note, message_key=excluded.message_key""",
        (gmail_id, key, status, task_ids, note[:200], datetime.now(timezone.utc).isoformat()))
    conn.commit()
    threads_mod.bump_counter(f"owner_inbox_{status}")


def _read(person: str, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    if method not in READ_METHODS:
        threads_mod.bump_counter("owner_inbox_write_refused")
        raise NotReadOnly(f"{method} is not a read")
    out = broker._execute("gmail", "v1", method, params, broker.READ, person=person)
    if not isinstance(out, dict):
        raise RuntimeError(f"gmail {method} failed ({getattr(out, 'status_code', '?')})")
    return out.get("result") or {}


def _addresses(*values: str) -> List[str]:
    return [a.strip().lower() for _, a in getaddresses([v for v in values if v]) if a]


def triage(headers: Dict[str, str], assistant: str, own: str) -> str:
    """Why a message is not read in full, from its headers alone. Empty: read it."""
    sender = parseaddr(headers.get("from") or "")[1].strip().lower()
    if own and sender == own:
        return "from_self"
    if assistant and assistant in _addresses(headers.get("to") or "", headers.get("cc") or ""):
        return "to_assistant"
    if headers.get("list-id") or headers.get("list-unsubscribe"):
        return "mailing_list"
    if inbox_watch.skip_reason(headers.get("from") or "", headers, assistant):
        return "automated"
    return ""


def _query(watermark_ms: int) -> str:
    cats = " ".join(f"-category:{c}" for c in SKIPPED_CATEGORIES)
    return f"in:inbox after:{watermark_ms // 1000} {cats} -from:me"


def _handle(person: str, gid: str, assistant: str, own: str, watermark_ms: int) -> None:
    meta = _read(person, "users.messages.get",
                 {"userId": "me", "id": gid, "format": "metadata", "metadataHeaders": META_HEADERS})
    headers = inbox_watch._headers(meta)
    key = inbox.message_key(headers)
    arrived = int(meta.get("internalDate") or 0)
    if arrived and arrived < watermark_ms:
        remember(gid, "seeded", key=key)
        return
    why = triage(headers, assistant, own)
    if why:
        remember(gid, f"skipped_{why}", key=key)
        return
    full = _read(person, "users.messages.get", {"userId": "me", "id": gid, "format": "full"})
    body = inbox_watch._plain(full.get("payload") or {}) or str(full.get("snippet") or "")
    sender, subject = headers.get("from") or "", (headers.get("subject") or "").strip()
    try:
        plan = inbox_watch._extract(sender, subject, body, PROMPT)
    except Exception as exc:
        log.error("owner_inbox_watch: could not read what an email asked (%s)", type(exc).__name__)
        remember(gid, "extract_failed", key=key)
        return
    tasks = plan.get("tasks") or []
    if not tasks:
        remember(gid, "no_tasks", key=key)
        return
    holder = inbox.claim_mail(key, SOURCE, gid)
    if holder != SOURCE:
        remember(gid, "already_filed", key=key, note=f"tasks came from the {holder} intake")
        return
    ids = inbox_watch._add_tasks(gid, subject, sender, tasks, ref=f"owner-mail:{gid}",
                                 where=" (in Spencer's own inbox)")
    remember(gid, "filed", key=key, task_ids=",".join(ids))
    log.info("owner_inbox_watch: %d task(s) from a message in the owner's inbox", len(ids))


def tick(now_ms: Optional[int] = None) -> Dict[str, Any]:
    from . import google_connection  # noqa: PLC0415
    cfg = settings()
    if not cfg["enabled"]:
        return {"result": "off"}
    person = cfg["person"]
    mine = google_connection.person_status(person)
    if mine.get("status") != google_connection.STATUS_CONNECTED:
        threads_mod.bump_counter("owner_inbox_not_connected")
        if inbox.meta_get("owner_not_watching") != str(mine.get("status")):
            inbox.meta_set("owner_not_watching", str(mine.get("status")))
            log.error("owner_inbox_watch: not reading the owner's inbox; their Google is %s",
                      mine.get("status") or "not connected")
        return {"result": "not_connected"}
    inbox.meta_set("owner_not_watching", "")
    now_ms = now_ms or int(time.time() * 1000)
    mark = inbox.meta_get("owner_watermark_ms")
    if not mark:
        inbox.meta_set("owner_watermark_ms", str(now_ms))
        log.info("owner_inbox_watch: watermark set; only mail that arrives from now on is read")
        return {"result": "watermarked"}
    box = google_connection.status_public()
    assistant = str(box.get("google_email") or "").strip().lower()
    own = str(mine.get("google_email") or "").strip().lower()
    listed = _read(person, "users.messages.list", {"userId": "me", "q": _query(int(mark)), "maxResults": 50})
    fresh = [m["id"] for m in listed.get("messages") or [] if m.get("id") and not seen(m["id"])]
    for gid in fresh[:PER_TICK]:
        try:
            _handle(person, gid, assistant, own, int(mark))
        except NotReadOnly:
            raise
        except Exception as exc:
            log.error("owner_inbox_watch: a message was not handled (%s)", type(exc).__name__)
            remember(gid, "failed")
    return {"result": "read", "listed": len(fresh)}


def _loop() -> None:
    time.sleep(FIRST_TICK_SECONDS)
    while True:
        try:
            tick()
        except Exception as exc:
            threads_mod.bump_counter("owner_inbox_tick_failed")
            log.exception("owner_inbox_watch: tick failed (%s)", type(exc).__name__)
        time.sleep(TICK_SECONDS)


def start() -> None:
    if not settings()["enabled"]:
        log.info("owner_inbox_watch: the owner's own inbox is not watched on this account")
        return
    threading.Thread(target=_loop, name="owner-inbox-watch", daemon=True).start()
    log.info("owner_inbox_watch: watching the owner's own inbox for task emails")
