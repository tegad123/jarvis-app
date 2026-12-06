"""Push notifications to the phone app, through Apple Push Notification service.

WHO IS TOLD WHAT
    channel message   a person posts in a channel: every other member of it.
                      Someone the message @-names is told "mentioned you".
    approval          an approval starts waiting: the owner(s); a browser
                      approval goes to the person whose browser it is, who is
                      the only one who can approve it.
    task assigned     someone else gives you a task: you.
A notification says who and where, never what: no message text, no email, no
task title, no approval summary. It reaches Apple and the lock screen, so the
words stay in the app. Tapping it opens the app at the thread, the Approvals
tab or the Tasks tab (the `jarvis` key in the payload).

WHERE TOKENS LIVE
    One row per signed-in phone in push_tokens, keyed by its app_devices row.
    Only the phone's own app session can set or clear it. A phone that is
    signed out, revoked or erased (app_devices.revoked_at), or whose person is
    turned off, is never sent to, and its token is dropped.

SENDING
    Token-based APNs auth: an ES256 JWT signed with the team's .p8 key, made
    with `cryptography` (already pinned through google-auth) and reused for
    40 minutes. APNs speaks only HTTP/2; the venv has no HTTP/2 client, so
    the request goes through the system curl (built with nghttp2), with the
    JWT and the device token on its stdin, never on its command line.
    Sends run on one background thread so no request waits on Apple.

    APP_APNS_KEY_ID     the key's 10-character ID
    APP_APNS_TEAM_ID    the Apple team that owns the key
    APP_APNS_KEY_FILE   path to the .p8, readable only by the app user
    APP_APNS_TOPIC      the app's bundle ID
Unset or unreadable: nothing is sent, and every notification that would have
gone is counted (push_not_configured) and logged once, so a tenant without
push is visible, never a silent green.
"""
import base64
import json
import logging
import queue
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import auth, config

log = logging.getLogger("jarvis.push")
router = APIRouter(prefix="/api/push")

ENVIRONMENTS = ("production", "sandbox")
HOSTS = {"production": "https://api.push.apple.com", "sandbox": "https://api.sandbox.push.apple.com"}
JWT_SECONDS = 40 * 60
QUEUE_MAX = 1000
_TOKEN = re.compile(r"[0-9a-f]{64,200}")

_ready = False
_ready_lock = threading.Lock()
_jwt: Tuple[float, str] = (0.0, "")
_jwt_lock = threading.Lock()
_warned_unconfigured = False
_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue(maxsize=QUEUE_MAX)
_worker: Optional[threading.Thread] = None
_worker_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        log.error("push: counter bump failed (%s)", name)


def _db():
    global _ready
    from . import devices  # noqa: PLC0415
    conn = devices._db()
    if not _ready:
        with _ready_lock:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS push_tokens (
                    device_id TEXT PRIMARY KEY, person_key TEXT NOT NULL, token TEXT NOT NULL,
                    environment TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS push_tokens_person ON push_tokens (person_key);
            """)
            _ready = True
    return conn


# ── tokens ────────────────────────────────────────────────────────────────────

def register(person_key: str, device_id: str, token: str, environment: str) -> None:
    conn = _db()
    now = _now()
    with conn:
        # A token belongs to one phone; a reinstall can hand the same token to a new device row.
        conn.execute("DELETE FROM push_tokens WHERE token = ? AND device_id != ?", (token, device_id))
        conn.execute(
            "INSERT INTO push_tokens (device_id, person_key, token, environment, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET person_key=excluded.person_key, "
            "token=excluded.token, environment=excluded.environment, updated_at=excluded.updated_at",
            (device_id, person_key, token, environment, now, now))


def unregister(device_id: str) -> bool:
    conn = _db()
    with conn:
        return conn.execute("DELETE FROM push_tokens WHERE device_id = ?", (device_id,)).rowcount > 0


def forget_person(person_key: str) -> int:
    conn = _db()
    with conn:
        return conn.execute("DELETE FROM push_tokens WHERE person_key = ?", (person_key,)).rowcount


def _drop_token(token: str) -> None:
    conn = _db()
    with conn:
        conn.execute("DELETE FROM push_tokens WHERE token = ?", (token,))


def targets(person_keys: Iterable[str]) -> List[Dict[str, str]]:
    """Live phones for these people: signed in, not revoked, person not turned off."""
    keys = sorted({k for k in person_keys if k})
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    rows = _db().execute(
        f"SELECT t.device_id, t.person_key, t.token, t.environment FROM push_tokens t "
        f"JOIN app_devices d ON d.device_id = t.device_id AND d.revoked_at IS NULL "
        f"JOIN accounts a ON a.person_key = t.person_key AND COALESCE(a.disabled, 0) = 0 "
        f"WHERE t.person_key IN ({marks})", keys).fetchall()
    return [dict(r) for r in rows]


# ── APNs ──────────────────────────────────────────────────────────────────────

def settings() -> Optional[Dict[str, str]]:
    vals = {k: (config.get(f"APP_APNS_{k.upper()}") or "").strip()
            for k in ("key_id", "team_id", "key_file", "topic")}
    return vals if all(vals.values()) else None


def configured() -> bool:
    return settings() is not None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(key_id: str, team_id: str, pem: bytes, now: Optional[int] = None) -> str:
    from cryptography.hazmat.primitives import hashes  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature  # noqa: PLC0415
    from cryptography.hazmat.primitives.serialization import load_pem_private_key  # noqa: PLC0415
    key = load_pem_private_key(pem, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise ValueError("the APNs key is not a P-256 EC key")
    head = _b64(json.dumps({"alg": "ES256", "kid": key_id}, separators=(",", ":")).encode())
    body = _b64(json.dumps({"iss": team_id, "iat": int(now if now is not None else time.time())},
                           separators=(",", ":")).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"{head}.{body}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _provider_token(cfg: Dict[str, str]) -> str:
    global _jwt
    with _jwt_lock:
        made, tok = _jwt
        if tok and time.time() - made < JWT_SECONDS:
            return tok
        with open(cfg["key_file"], "rb") as fh:
            pem = fh.read()
        tok = make_jwt(cfg["key_id"], cfg["team_id"], pem)
        _jwt = (time.time(), tok)
        return tok


def _reset_provider_token() -> None:
    global _jwt
    with _jwt_lock:
        _jwt = (0.0, "")


def _curl_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def curl_config(url: str, headers: Dict[str, str], body: str) -> str:
    lines = [f"url = {_curl_quote(url)}"]
    lines += [f"header = {_curl_quote(f'{k}: {v}')}" for k, v in headers.items()]
    lines += [f"data-binary = {_curl_quote(body)}", "http2", "silent", "show-error", "max-time = 15",
              'write-out = "\\n%{http_code}"']
    return "\n".join(lines) + "\n"


def curl_transport(url: str, headers: Dict[str, str], body: str) -> Tuple[int, str]:
    p = subprocess.run(["curl", "-K", "-"], input=curl_config(url, headers, body), capture_output=True,
                       text=True, timeout=30)
    out = p.stdout.rsplit("\n", 1)
    if p.returncode != 0 or len(out) != 2 or not out[1].strip().isdigit():
        return 0, (p.stderr or "")[-200:]
    return int(out[1]), out[0]


TRANSPORT: Callable[[str, Dict[str, str], str], Tuple[int, str]] = curl_transport


def payload(title: str, body: str, data: Dict[str, Any]) -> Dict[str, Any]:
    return {"aps": {"alert": {"title": title, "body": body}, "sound": "default"}, "jarvis": data}


def send_one(target: Dict[str, str], note: Dict[str, Any]) -> str:
    """One notification to one phone. Returns what happened, for counters and tests."""
    cfg = settings()
    if cfg is None:
        return "not_configured"
    try:
        jwt = _provider_token(cfg)
    except Exception as exc:
        _bump("push_apns_key_unreadable")
        log.error("push: the APNs key could not be used (%s); nothing sent", type(exc).__name__)
        return "key_unreadable"
    headers = {"authorization": f"bearer {jwt}", "apns-topic": cfg["topic"], "apns-push-type": "alert",
               "apns-priority": "10", "apns-expiration": str(int(time.time()) + 24 * 3600)}
    if note.get("collapse"):
        headers["apns-collapse-id"] = note["collapse"][:64]
    url = f"{HOSTS[target['environment']]}/3/device/{target['token']}"
    body = json.dumps(payload(note["title"], note["body"], note["data"]), separators=(",", ":"))
    try:
        code, text = TRANSPORT(url, headers, body)
    except Exception as exc:
        _bump("push_apns_transport_failed")
        log.error("push: APNs request failed (%s)", type(exc).__name__)
        return "transport_failed"
    try:
        reason = (json.loads(text) or {}).get("reason", "") if text.strip() else ""
    except ValueError:
        reason = ""
    if code == 200:
        _bump(f"push_sent_{note['data'].get('kind', 'other')}")
        return "sent"
    if code == 410 or reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"):
        _drop_token(target["token"])
        _bump("push_token_dropped")
        log.warning("push: APNs refused a phone's token (%s %s); dropped it", code, reason)
        return "token_dropped"
    if code == 403:
        _reset_provider_token()
        _bump("push_apns_auth_refused")
        log.error("push: APNs refused the provider token (%s); check APP_APNS_KEY_ID, APP_APNS_TEAM_ID "
                  "and the key's APNs access", reason or code)
        return "auth_refused"
    _bump("push_apns_failed")
    log.error("push: APNs answered %s %s", code, reason)
    return f"failed_{code}"


def _deliver(job: Dict[str, Any]) -> List[str]:
    return [send_one(t, job) for t in targets(job["to"])]


def _run() -> None:
    while True:
        job = _queue.get()
        try:
            if job is None:
                return
            _deliver(job)
        except Exception:
            _bump("push_worker_error")
            log.exception("push: a notification job failed")
        finally:
            _queue.task_done()


def _ensure_worker() -> None:
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, name="jarvis-push", daemon=True)
            _worker.start()


def flush(timeout: float = 10.0) -> bool:
    """Wait until every queued notification has been handled (tests)."""
    end = time.time() + timeout
    while _queue.unfinished_tasks and time.time() < end:
        time.sleep(0.02)
    return not _queue.unfinished_tasks


def notify(person_keys: Iterable[str], title: str, body: str, data: Dict[str, Any],
           collapse: Optional[str] = None) -> bool:
    """Queue one notification for these people. Never raises: a push must not fail a write."""
    global _warned_unconfigured
    to = sorted({k for k in person_keys if k})
    if not to:
        return False
    try:
        if not configured():
            _bump("push_not_configured")
            if not _warned_unconfigured:
                _warned_unconfigured = True
                log.warning("push: APNs is not configured (APP_APNS_KEY_ID, APP_APNS_TEAM_ID, "
                            "APP_APNS_KEY_FILE, APP_APNS_TOPIC); notifications are counted, not sent")
            return False
        _ensure_worker()
        _queue.put_nowait({"to": to, "title": title, "body": body, "data": data, "collapse": collapse})
        _bump("push_queued")
        return True
    except queue.Full:
        _bump("push_queue_full")
        log.error("push: the notification queue is full; one notification dropped")
        return False
    except Exception:
        _bump("push_notify_error")
        log.exception("push: could not queue a notification")
        return False


# ── the events ────────────────────────────────────────────────────────────────

def channel_message(thread: Dict[str, Any], author: str, text: str) -> None:
    try:
        from . import channels, threads  # noqa: PLC0415
        people = channels.directory()
        others = {m["person_key"] for m in threads.members(thread["thread_id"])} - {author}
        named = channels.mentioned(text, people, among=others) if others else set()
        who = channels.name_of(author, people)
        where = "#" + str(thread.get("name") or "channel")
        data = {"kind": "channel_message", "thread_id": thread["thread_id"]}
        if named:
            notify(named, where, f"{who} mentioned you", {**data, "kind": "mention"})
        if others - named:
            notify(others - named, where, f"New message from {who}", data, collapse=thread["thread_id"])
    except Exception:
        _bump("push_event_error")
        log.exception("push: channel message notification failed")


def approval_waiting(approval_id: str, user_id: Optional[str], action: Dict[str, Any]) -> None:
    try:
        from . import accounts  # noqa: PLC0415
        if str((action or {}).get("type") or "").startswith("browser") and user_id:
            to = {user_id}
        else:
            to = {r["person_key"] for r in accounts._ensure().execute(
                "SELECT person_key FROM accounts WHERE role = 'owner' AND COALESCE(disabled, 0) = 0")}
        notify(to, "Approval needed", "Yamin is waiting for your approval.",
               {"kind": "approval", "approval_id": approval_id})
    except Exception:
        _bump("push_event_error")
        log.exception("push: approval notification failed")


def task_assigned(task_id: str, assignee: str, by: str) -> None:
    if not assignee or assignee == by or by == "jarvis":
        return
    try:
        from . import channels  # noqa: PLC0415
        who = channels.name_of(by, channels.directory())
        notify({assignee}, "New task", f"{who} gave you a task", {"kind": "task", "task_id": task_id})
    except Exception:
        _bump("push_event_error")
        log.exception("push: task notification failed")


# ── routes ────────────────────────────────────────────────────────────────────

class TokenBody(BaseModel):
    token: str = Field(..., min_length=64, max_length=200)
    environment: str = Field(..., pattern="^(production|sandbox)$")


def _phone(sess: dict) -> Tuple[str, str]:
    auth.require_person(sess)
    device = sess.get("device")
    if not device:
        raise HTTPException(status_code=400, detail="Notifications are set up from the phone app.")
    return auth.person_of(sess), device


@router.put("/token")
def put_token(body: TokenBody, sess: dict = Depends(auth.current_session)):
    person, device = _phone(sess)
    token = body.token.strip().lower()
    if not _TOKEN.fullmatch(token):
        raise HTTPException(status_code=422, detail="That isn't a device token.")
    register(person, device, token, body.environment)
    _bump("push_token_registered")
    return {"ok": True, "configured": configured()}


@router.delete("/token")
def delete_token(sess: dict = Depends(auth.current_session)):
    _, device = _phone(sess)
    return {"ok": True, "removed": unregister(device)}


@router.get("/status")
def get_status(sess: dict = Depends(auth.current_session)):
    person, device = _phone(sess)
    row = _db().execute("SELECT environment FROM push_tokens WHERE device_id = ? AND person_key = ?",
                        (device, person)).fetchone()
    return {"configured": configured(), "registered": row is not None}
