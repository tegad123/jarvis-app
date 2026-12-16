"""Jarvis app backend — v1 skeleton.

Binds 127.0.0.1:8700. Public reachability is provided entirely by a cloudflared
tunnel unit, so the socket is never itself exposed; if the tunnel stops, the app
stops being reachable rather than falling back to an open port.

Endpoints
    POST /api/login    passphrase -> signed session cookie
    POST /api/logout   clear cookie
    GET  /api/session  who am I / is my cookie still good
    GET  /api/feed     activity events via _shared/notify.read_feed()   [auth]
    GET  /api/feed/summary  today's counts by kind over the whole feed   [auth]
    GET  /api/health   real gateway/feed/sheets checks                  [auth]
    GET  /api/ping     unauthenticated liveness, no internal detail

/api/health is authenticated on purpose: it reports subsystem detail (gateway
version, credential scopes, tenant slugs) and is reachable from the internet.
/api/ping is the endpoint for uptime monitoring.
"""

import copy
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import (  # noqa: E402
    Cookie, Depends, FastAPI, File, Header, HTTPException, Query, Request, Response, UploadFile, status,
)
from fastapi.responses import JSONResponse  # noqa: E402
from starlette.concurrency import run_in_threadpool  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from fastapi.responses import FileResponse, StreamingResponse  # noqa: E402

from app import approvals as approvals_mod  # noqa: E402
from app import sentinel as sentinel_mod  # noqa: E402
from app import attachments as attachments_mod  # noqa: E402
from app import accounts as accounts_mod  # noqa: E402
from app import agent_status  # noqa: E402
from app import google_connection as google_conn_mod  # noqa: E402
from app import google_oauth  # noqa: E402
from app import inbox as inbox_mod  # noqa: E402
from app import auth, chat as chat_mod, config, health, whoami  # noqa: E402
from app import channels as channels_mod  # noqa: E402
from app import ui_prefs as ui_prefs_mod  # noqa: E402
from app import feed as feed_mod  # noqa: E402
from app import leads as leads_mod  # noqa: E402
from app import leads_source as leads_src  # noqa: E402
from app import leads_store  # noqa: E402
from app import tasks_source as tasks_src  # noqa: E402
from app import task_board, task_calendar  # noqa: E402
from app import tasks_store  # noqa: E402
from app import threads as threads_mod  # noqa: E402
from app import transcribe as transcribe_mod  # noqa: E402

APP_VERSION = "1.0.0-skeleton"

# Built SPA (Vite writes here from frontend/, see frontend/vite.config.ts).
# Resolved but not required at import time: the API must still boot on a box
# where the frontend has never been built.
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"

app = FastAPI(
    title="Jarvis App API",
    version=APP_VERSION,
    docs_url=None,      # no interactive docs on a publicly-reachable surface
    redoc_url=None,
    openapi_url=None,
)

from app import broker as broker_mod  # noqa: E402

if os.environ.get("JARVIS_APP_BROKER_URL"):
    # Broker mode makes app.threads send counters to the broker, which is this
    # process: every bump would call itself.
    raise SystemExit("REFUSED: JARVIS_APP_BROKER_URL is set on the app itself; it belongs on the gateway only")
if broker_mod.sentinel_mode() not in ("enforce", broker_mod.SHADOW):
    # A misspelt "shadow" must not quietly run as enforce.
    raise SystemExit("REFUSED: JARVIS_SENTINEL_MODE must be enforce or shadow")
if config.signin_settings_problem():
    raise SystemExit(f"REFUSED: {config.signin_settings_problem()}")
from app import switches as switches_mod  # noqa: E402
from app import platform_db  # noqa: E402

try:
    SWITCHES = switches_mod.state()
except switches_mod.BadSwitch as _exc:
    raise SystemExit(f"REFUSED: {_exc}")
if SWITCHES["sentinel"]:
    # Sentinel's policies, grants, approvals and audit log live here; without
    # them every write would be undecidable, so the app does not start.
    try:
        PLATFORM_DB = platform_db.check()
    except platform_db.Unavailable as _exc:
        raise SystemExit(f"REFUSED: Sentinel is on but {_exc}")
else:
    PLATFORM_DB = None
app.include_router(broker_mod.router)
from app import browser as browser_mod  # noqa: E402
if os.environ.get("JARVIS_BROWSER", "off").strip().lower() not in ("on", "off"):
    raise SystemExit("REFUSED: JARVIS_BROWSER must be on or off")
app.include_router(browser_mod.broker_router)
app.include_router(browser_mod.router)
from app import imessage as imessage_mod  # noqa: E402
app.include_router(imessage_mod.broker_router)
app.include_router(imessage_mod.router)
app.include_router(imessage_mod.settings_router)
from app import lead_tools as lead_tools_mod  # noqa: E402
app.include_router(lead_tools_mod.broker_router)
from app import mls as mls_mod  # noqa: E402
app.include_router(mls_mod.broker_router)
app.include_router(mls_mod.router)
from app import model_proxy as model_proxy_mod  # noqa: E402
app.include_router(model_proxy_mod.router)
from app import devices as devices_mod  # noqa: E402
app.include_router(devices_mod.router)
from app import apple_signin as apple_mod  # noqa: E402
app.include_router(apple_mod.router)
from app import push as push_mod  # noqa: E402
app.include_router(push_mod.router)
from app import reauth as reauth_mod  # noqa: E402
app.include_router(reauth_mod.router)
from app import team as team_mod  # noqa: E402
app.include_router(team_mod.router)
app.include_router(team_mod.categories_router)
app.include_router(team_mod.channels_router)


def _uvicorn_log_config() -> dict:
    """uvicorn's default dictConfig never attaches a handler to root.

    app.* loggers (google_oauth, google_connection, accounts, ...) propagate
    to root. Root has no handlers and WARNING level, so INFO announcements
    vanish — journald only shows uvicorn access lines. Reuse uvicorn's stderr
    handler on root at INFO so systemd sees application logs.
    """
    from uvicorn.config import LOGGING_CONFIG
    cfg = copy.deepcopy(LOGGING_CONFIG)
    cfg["root"] = {"handlers": ["default"], "level": "INFO"}
    return cfg


@app.on_event("startup")
def _announce_app_logging() -> None:
    lg = logging.getLogger("app")
    lg.info("app logging wired to stderr at INFO")
    lg.warning("switches: %s; sentinel mode %s; platform db %s",
               " ".join(f"{k}={'on' if v else 'off'}" for k, v in SWITCHES.items()),
               broker_mod.sentinel_mode(), PLATFORM_DB or "not used (sentinel off)")


@app.on_event("startup")
def _announce_signin() -> None:
    """Say at every start which ways in a person has, and loudly when there
    is none or when a unit still carries the retired PIN setting."""
    lg = logging.getLogger("app")
    google, apple = google_oauth.offered(), apple_mod.enabled()
    lg.warning("sign-in: google %s, apple %s, operator passphrase %s",
               "on" if google else "off", "on" if apple else "off",
               "host only" if config.operator_host_only() or config.google_only_in_public() else "host and public")
    if config.signin_setting_is_legacy_pin():
        _count_signin("signin_legacy_pin_setting")
        lg.warning("sign-in: APP_SIGNIN=pin is set on this unit. PIN sign-in was removed; the setting is "
                   "read as unset. Re-apply the tenant's manifest to drop it")
    if not google and not apple:
        _count_signin("signin_no_person_method")
        lg.error("sign-in: NO PERSON CAN SIGN IN on this tenant. Google is off or not set up, Sign in with "
                 "Apple is not turned on, and there is no PIN. Set signin: google with oauth_front, or "
                 "apple_signin, in the manifest and re-apply it")


def _count_signin(name: str) -> None:
    try:
        from app import tenant_delete  # noqa: PLC0415
        # A deleted team's databases stay empty: nothing is counted there.
        if tenant_delete.closed():
            return
        threads_mod.bump_counter(name)
    except Exception:
        logging.getLogger("app").error("sign-in: counter bump failed (%s)", name)


@app.on_event("startup")
def _start_text_followup() -> None:
    from app import text_followup  # noqa: PLC0415
    text_followup.start()


@app.on_event("startup")
def _start_digest() -> None:
    from app import digest  # noqa: PLC0415
    digest.start()


@app.on_event("startup")
def _start_task_calendar() -> None:
    from app import task_calendar  # noqa: PLC0415
    task_calendar.start()


@app.get("/api/digest")
def get_digest(sess: dict = Depends(auth.current_session)):
    """The owner's view of the scheduled digest: on or off, when, to whom, and
    what the last slot did."""
    auth.require_owner(sess)
    from app import digest  # noqa: PLC0415
    cfg = digest.settings()
    state = digest.load_state()
    return {"enabled": cfg["enabled"], "times_local": cfg["times_local"], "to": digest.recipient(cfg),
            "last_slot": state.get("last_slot"), "last_result": state.get("result"), "sent_by": state.get("by"),
            "last_attempt": state.get("last_attempt")}


@app.post("/api/digest/send-now")
def post_digest_send_now(sess: dict = Depends(auth.current_session)):
    """One digest now, to the configured address. Does not use up a scheduled
    slot: this morning's real digest still goes."""
    auth.require_owner(sess)
    from app import digest  # noqa: PLC0415
    out = digest.send("NOW")
    status = 200 if out["result"] == "sent" else 409
    if status != 200:
        raise HTTPException(status_code=status, detail=f"The digest was not sent ({out['result']}).")
    return {"ok": True, **{k: out[k] for k in ("digest_id", "subject", "counts") if k in out}}


@app.on_event("startup")
def _start_inbox_watch() -> None:
    from app import inbox_watch  # noqa: PLC0415
    inbox_watch.start()


@app.on_event("startup")
def _start_owner_inbox_watch() -> None:
    from app import owner_inbox_watch  # noqa: PLC0415
    owner_inbox_watch.start()


@app.on_event("startup")
def _start_imessage_watch() -> None:
    from app import imessage_watch  # noqa: PLC0415
    imessage_watch.start()


@app.on_event("startup")
def _start_lead_followup() -> None:
    from app import lead_followup  # noqa: PLC0415
    lead_followup.start()


@app.on_event("startup")
def _reconcile_tenant_delete() -> None:
    from app import tenant_delete  # noqa: PLC0415
    tenant_delete.reconcile()


class LoginRequest(BaseModel):
    """The break-glass operator passphrase -> an OPERATOR session (support and
    recovery, no person). A person signs in with Google or Apple, not here.

    person_key and pin are named only so a request that still sends them is
    told PIN sign-in was removed, instead of "passphrase missing".
    """
    person_key: Optional[str] = Field(None, max_length=64)
    pin: Optional[str] = Field(None, max_length=64)
    passphrase: Optional[str] = Field(None, max_length=512)


def _viewer(sess: dict):
    """THE SCOPING ARGUMENT for the feed and the leads list, in one place.

    None means "no WHERE clause" and is returned only for sessions entitled to
    the whole tenant — owner, admin, break-glass operator. Anyone else gets
    their person key, and every scoped read takes it verbatim.

    Deliberately one function: the failure mode this guards against is a new
    handler re-deriving the rule slightly differently and quietly widening it.

    THREADS DO NOT USE THIS. They need both facts at once — who you are AND
    whether you are unscoped — because a direct line is private to its person
    even from a session that sees everything else. See _thread_scope().
    """
    return None if auth.sees_everything(sess) else auth.person_of(sess)


def _needs(feature: str):
    """A session dependency that also requires a per-person feature."""
    def dep(sess: dict = Depends(auth.current_session)) -> dict:
        return auth.require_feature(sess, feature)
    return dep


def _tasks_writable() -> None:
    """App-native tenants only, same shape as the leads write gate."""
    if tasks_src.source() != "store":
        raise HTTPException(status_code=409, detail=tasks_src.LEGACY_SENTENCE)


def _task_role(sess: dict) -> str:
    return auth.role_of(sess)


def _task_or_404(task_id: str, sess: dict) -> dict:
    """Missing and invisible are the same 404. A private task's id is not a hint."""
    t = tasks_store.get(task_id)
    if t is None or not tasks_store.can_see(t, auth.person_of(sess), _task_role(sess)):
        raise HTTPException(status_code=404, detail="No such task.")
    return t


def _present_task(task: dict, sess: dict) -> dict:
    shown = tasks_store.present(task, auth.person_of(sess))
    if auth.is_operator(sess):
        shown["detail"] = None
    return shown


def _may_manage_task(sess: dict) -> dict:
    """Editing, reassigning and archiving: the admins, or anyone on the team
    when task_board.team_edits is on. A break-glass operator is nobody and is
    refused either way."""
    auth.require_person(sess)
    if task_board.team_edits():
        return sess
    return auth.require_task_admin(sess)


def _may_change_status(sess: dict, task: dict) -> dict:
    """WHO CAN SAY A PIECE OF WORK MOVED: the person doing it, or someone
    senior enough to be accountable for the list.

    The assignee is in here because a shared task list whose members cannot
    tick their own work off is a list they will stop using. Admin and owner are
    in here because work gets finished by people who then forget to say so, and
    somebody has to be able to close it.

    require_person first, deliberately: a break-glass operator has no person
    key, so it can never match the assignee branch, and it must be refused for
    not being anybody rather than for lacking a rank.
    """
    auth.require_person(sess)
    if auth.role_of(sess) in ("owner", "admin") or task_board.team_edits():
        return sess
    if task.get("assignee") and task["assignee"] == auth.person_of(sess):
        return sess
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Only the person a task is assigned to, an admin, or the owner "
               "can change its status.",
    )


def _thread_scope(sess: dict):
    """(viewer, unscoped) for the thread store. See threads.list_threads."""
    return auth.person_of(sess), auth.sees_everything(sess)


def _reach_thread(thread_id: str, sess: dict) -> dict:
    """Fetch a thread this session may REACH, else 404.

    404, not 403, when a member asks for a channel they are not in: a 403 would
    confirm the channel exists. Reach is not read — call auth.require_bodies()
    as well before returning any message content.
    """
    t = threads_mod.get_thread(thread_id)
    if t is None:
        raise HTTPException(status_code=404, detail="No such conversation.")
    viewer, unscoped = _thread_scope(sess)
    if not threads_mod.can_see(thread_id, viewer, unscoped):
        raise HTTPException(status_code=404, detail="No such conversation.")
    return t


@app.get("/api/ping")
def ping():
    """Unauthenticated liveness. Deliberately reveals nothing but 'alive'."""
    return {"ok": True, "service": "jarvis-app", "version": APP_VERSION}


@app.post("/api/login")
def login(body: LoginRequest, request: Request, response: Response):
    from app import tenant_delete  # noqa: PLC0415
    if tenant_delete.closed():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="This team was deleted. Sign-in is off.")
    if auth.throttled(request):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts. Try again shortly.",
        )
    if body.person_key is not None or body.pin is not None:
        auth.refuse_pin("/api/login")
    if not auth.secret_signin_allowed(request):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Sign in with Google on this address.")
    # ── break-glass operator sign-in ──────────────────────────────────────
    if not body.passphrase:
        raise HTTPException(status_code=422, detail="Operator access needs the passphrase. "
                                                    "To sign in as yourself, use Google or Apple.")
    if not auth.operator_signin_allowed(request):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Operator access is not available on this address.")
    try:
        valid = auth.verify_passphrase(body.passphrase)
    except RuntimeError as exc:      # APP_PASSPHRASE not configured
        raise HTTPException(status_code=500, detail=str(exc))

    if not valid:
        auth.record_failure(request)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Invalid passphrase.")

    auth.clear_failures(request)
    session = auth.issue_cookie(response, person_key=None, role="operator", operator=valid)
    return {"ok": True, "session": {"iat": session["iat"]},
            "person_key": None, "role": "operator", "operator": valid,
            "expires_in": config.SESSION_MAX_AGE}


@app.get("/api/auth/methods")
def auth_methods(request: Request):
    """Which sign-in the login screen offers here. UNAUTHENTICATED; the server
    enforces the same rule in /api/login. "pin" is always false: nothing here
    signs anyone in with a PIN. The key stays so an app build or a cached web
    page from before reads "no PIN here" instead of failing to read the
    answer."""
    secret = not (config.google_only_in_public() and auth.from_public(request))
    operator = secret and not (config.operator_host_only() and auth.from_public(request))
    return {"pin": False, "passphrase": operator, "google": google_oauth.offered(),
            "apple": apple_mod.enabled()}


@app.get("/api/auth/google/start")
def google_login_start(request: Request, response: Response):
    """OpenID staff sign-in. Sets a signed state cookie, redirects to Google or the mock."""
    return google_oauth.start_login(request, response)


@app.get("/api/auth/google/mock/authorize")
def google_mock_authorize(
    request: Request,
    state: Optional[str] = Query(None),
    email: Optional[str] = Query(None),
    purpose: Optional[str] = Query(None),
    grant: Optional[str] = Query(None),
    auth_time: Optional[str] = Query(None),
    sheets: Optional[str] = Query(None),
):
    return google_oauth.mock_authorize(request, email, state, purpose, grant, auth_time, sheets)


@app.post("/api/auth/google/mock/token")
async def google_mock_token(request: Request):
    if not config.oauth_mock():
        raise HTTPException(status_code=404, detail="Not found.")
    form = await request.form()
    code = str(form.get("code") or "")
    try:
        return google_oauth.mock_token_response(code)
    except KeyError:
        raise HTTPException(status_code=400, detail="That sign-in did not work.")


@app.get("/oauth/callback")
def oauth_callback(request: Request, response: Response):
    """Google redirect. Dispatches on signed-state purpose (login vs connect)."""
    return google_oauth.callback(request, response)


@app.get("/api/google/connect/start")
def google_connect_start(
    request: Request,
    response: Response,
    jarvis_session: Optional[str] = Cookie(default=None, alias=config.COOKIE_NAME),
    authorization: Optional[str] = Header(default=None),
):
    """The signed-in person's own Google (any role; never the operator).

    The phone app opens this address in the system browser, which carries no
    session. With no session, Google's answer names the person instead
    (google_oauth.start_connect_by_google)."""
    try:
        sess = auth.current_session(jarvis_session=jarvis_session, authorization=authorization)
    except HTTPException:
        return google_oauth.start_connect_by_google(request)
    auth.require_person(sess)
    return google_oauth.start_connect(request, response, sess, google_oauth.PURPOSE_CONNECT_PERSON)


@app.get("/api/google/connection")
def google_connection_get(sess: dict = Depends(auth.current_session)):
    """This person's own connection; owner/admin also see the assistant mailbox.
    Status only. No token, refresh, client_secret, or cipher fields."""
    auth.require_person(sess)
    out = google_conn_mod.person_status(auth.person_of(sess))
    if auth.role_of(sess) in ("owner", "admin"):
        out["assistant"] = google_conn_mod.status_public()
    return out


@app.post("/api/google/connection/disconnect")
def google_connection_disconnect(sess: dict = Depends(auth.current_session)):
    """Disconnects this person's own Google only."""
    auth.require_person(sess)
    return google_oauth.disconnect_person(sess)


@app.get("/api/google/assistant/connect/start")
def google_assistant_connect_start(
    request: Request,
    response: Response,
    sess: dict = Depends(auth.current_session),
):
    """Assistant mailbox (background jobs). Owner or admin person session required.
    Gmail and Calendar always. Sheets and Drive only when lead-sheet sync is on."""
    auth.require_person(sess)
    auth.require_admin(sess)
    return google_oauth.start_connect(request, response, sess)


@app.post("/api/google/assistant/disconnect")
def google_assistant_disconnect(sess: dict = Depends(auth.current_session)):
    auth.require_person(sess)
    auth.require_admin(sess)
    return google_oauth.disconnect(sess)


@app.post("/api/logout")
def logout(response: Response):
    auth.clear_cookie(response)
    return {"ok": True}


class FreshSignIn(BaseModel):
    """Proof that the person holding the session is the person: a sign-in
    done now. Either a Google proof from app/reauth.py, or an Apple identity
    token with the nonce the server issued for it. `pin` is named only so a
    request that still sends one is told PIN sign-in was removed."""
    google_proof: Optional[str] = Field(None, min_length=20, max_length=200)
    apple_identity_token: Optional[str] = Field(None, min_length=20, max_length=apple_mod.MAX_TOKEN_BYTES)
    apple_nonce: Optional[str] = Field(None, min_length=20, max_length=200)
    pin: Optional[str] = Field(None, max_length=64)


def _fresh_signin(request: Request, caller: str, purpose: str, body: FreshSignIn, where: str) -> dict:
    """Who confirmed, and how. Raises unless a fresh Apple or Google sign-in
    by `caller` came with the request. Checked before anything is changed."""
    if body.pin is not None:
        auth.refuse_pin(where)
    if body.apple_identity_token and body.apple_nonce:
        if not apple_mod.proves(request, caller, body.apple_identity_token, body.apple_nonce):
            raise HTTPException(status_code=401,
                                detail="That Apple Account is not the one linked to you. Nothing was changed.")
        return {"by": "apple", "sign_in_time_checked": True}
    if body.google_proof:
        return reauth_mod.spend(request, caller, purpose, body.google_proof)
    raise HTTPException(status_code=422, detail="Confirm with Google or with Apple first.")


class DeletionRequestBody(FreshSignIn):
    confirm: str = Field(..., max_length=80)
    person_key: Optional[str] = Field(None, max_length=64)


@app.post("/api/account/deletion-request")
def post_deletion_request(body: DeletionRequestBody, request: Request,
                          sess: dict = Depends(auth.current_session)):
    """Turn off one person's sign-in and record a pending deletion request.

    Re-checks who is asking first: a fresh sign-in by the caller, with Google
    or with the Apple Account linked to them. A member may ask only for
    themselves. An owner or admin may ask for someone else. Shared leads,
    tasks, and messages are left in place. The response's deleted field is
    false.
    """
    auth.require_person(sess)
    if body.confirm != "request-account-deletion":
        raise HTTPException(
            status_code=422,
            detail="Type request-account-deletion to confirm. This turns off sign-in. "
                   "It does not delete leads, tasks, or messages.",
        )
    caller = auth.person_of(sess)
    target = body.person_key or caller
    if target != caller and auth.role_of(sess) not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="You can only turn off your own sign-in.")
    confirmed = _fresh_signin(request, caller, reauth_mod.ACCOUNT_DELETION, body, "/api/account/deletion-request")
    try:
        rec = accounts_mod.request_deletion(target, caller)
    except accounts_mod.AccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {
        "ok": True,
        "deleted": False,
        "deactivated": True,
        "deletion": "pending",
        "person_key": rec["person_key"],
        "request_id": rec["request_id"],
        "apple": rec.get("apple"),
        "confirmed_with": confirmed,
        "detail": "Sign-in is turned off and a deletion request is recorded. "
                  "Leads, tasks, and messages were not deleted.",
    }


class TeamDeletionBody(FreshSignIn):
    confirm: str = Field(..., max_length=80)
    nonce: str = Field(..., min_length=10, max_length=80)


def _deletion_origin_ok(request: Request, header_value: str = "delete-tenant") -> None:
    """A browser on another site cannot ride the cookie. SameSite=lax already
    drops it on a cross-site POST; the header and Origin check are the rest.
    A native client sends no Origin, which is allowed."""
    from urllib.parse import urlparse
    header = (request.headers.get("x-jarvis-confirm") or "").strip()
    if header != header_value:
        raise HTTPException(status_code=403, detail="Missing confirmation header. Nothing was deleted.")
    origin = request.headers.get("origin")
    if origin:
        if urlparse(origin).netloc != request.url.netloc:
            raise HTTPException(status_code=403, detail="Cross-origin request refused. Nothing was deleted.")
    referer = request.headers.get("referer")
    if referer and not origin:
        if urlparse(referer).netloc != request.url.netloc:
            raise HTTPException(status_code=403, detail="Cross-origin request refused. Nothing was deleted.")


@app.get("/api/account/tenant-deletion")
def get_tenant_deletion(sess: dict = Depends(auth.current_session)):
    """What full team deletion would remove. Does not delete anything."""
    auth.require_owner(sess)
    from app import tenant_delete  # noqa: PLC0415
    try:
        return tenant_delete.impact()
    except tenant_delete.TenantDeleteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@app.post("/api/account/tenant-deletion/challenge")
def post_tenant_deletion_challenge(request: Request, sess: dict = Depends(auth.current_session)):
    """Mint a one-time nonce. Does not delete anything."""
    auth.require_owner(sess)
    _deletion_origin_ok(request)
    from app import tenant_delete  # noqa: PLC0415
    try:
        return tenant_delete.issue_challenge(auth.person_of(sess))
    except tenant_delete.TenantDeleteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@app.post("/api/account/tenant-deletion")
def post_tenant_deletion(body: TeamDeletionBody, request: Request, response: Response,
                         sess: dict = Depends(auth.current_session)):
    """Delete this tenant's local records. The owner, a fresh sign-in by them
    (Apple, or Google with a recent auth_time), the typed phrase, and the
    one-time nonce.

    Not the per-person deactivation request. A member or admin gets 403.
    """
    auth.require_owner(sess)
    _deletion_origin_ok(request)
    from app import tenant_delete  # noqa: PLC0415
    caller = auth.person_of(sess)
    if body.pin is not None:
        auth.refuse_pin("/api/account/tenant-deletion")
    # The phrase first: a typo must not spend the sign-in that confirms it.
    if body.confirm != tenant_delete.phrase_for(tenant_delete.slug()):
        raise HTTPException(status_code=422, detail="Type the tenant phrase exactly. Nothing was deleted.")
    confirmed = _fresh_signin(request, caller, reauth_mod.TEAM_DELETION, body, "/api/account/tenant-deletion")
    apple_links = apple_mod.take_all_links()
    try:
        result = tenant_delete.erase(caller, body.nonce, body.confirm)
    except tenant_delete.TenantDeleteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    # After the wipe, and without writing a row: see revoke_links_after_wipe.
    missed = apple_mod.revoke_links_after_wipe(apple_links)
    if missed:
        result["still_exists"].append(
            f"{missed} of {len(apple_links)} Apple sign-in links were not revoked at Apple. Each person "
            "can remove Jarvis on their iPhone: Settings, their name, Sign in with Apple.")
    auth.clear_cookie(response)
    result["confirmed_with"] = confirmed
    return result


class SelfDeletionBody(FreshSignIn):
    confirm: str = Field(..., max_length=80)
    nonce: str = Field(..., min_length=10, max_length=80)


def _self_delete_caller(sess: dict) -> str:
    """The signed-in person, when they are not an owner. An owner is told
    to delete the team or transfer ownership. Nothing is changed."""
    auth.require_person(sess)
    caller = auth.person_of(sess)
    if auth.role_of(sess) == "owner":
        from app import self_delete  # noqa: PLC0415
        raise HTTPException(status_code=403, detail=self_delete.OWNER_REFUSAL)
    return caller


@app.get("/api/account/self-deletion")
def get_self_deletion(sess: dict = Depends(auth.current_session)):
    """What deleting the caller's own account would remove. Does not delete anything."""
    caller = _self_delete_caller(sess)
    from app import self_delete  # noqa: PLC0415
    try:
        return self_delete.impact(caller)
    except self_delete.SelfDeleteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@app.post("/api/account/self-deletion/challenge")
def post_self_deletion_challenge(request: Request, sess: dict = Depends(auth.current_session)):
    """Mint a one-time nonce. Does not delete anything."""
    caller = _self_delete_caller(sess)
    _deletion_origin_ok(request, "delete-my-account")
    from app import self_delete  # noqa: PLC0415
    try:
        return self_delete.issue_challenge(caller)
    except self_delete.SelfDeleteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@app.post("/api/account/self-deletion")
def post_self_deletion(body: SelfDeletionBody, request: Request, response: Response,
                       sess: dict = Depends(auth.current_session)):
    """Permanently delete the caller's own account and personal data.

    A non-owner, a fresh sign-in by them (Google or Apple), the typed phrase
    ``delete my account``, and the one-time nonce. Leads, tasks, and other
    people's messages stay. Messages this person wrote are deleted. An owner
    gets 403. Not the pending deactivation request.
    """
    caller = _self_delete_caller(sess)
    _deletion_origin_ok(request, "delete-my-account")
    from app import self_delete  # noqa: PLC0415
    if body.pin is not None:
        auth.refuse_pin("/api/account/self-deletion")
    # The phrase first: a typo must not spend the sign-in that confirms it.
    if body.confirm != self_delete.PHRASE:
        raise HTTPException(status_code=422, detail="Type delete my account exactly. Nothing was deleted.")
    confirmed = _fresh_signin(request, caller, reauth_mod.SELF_DELETION, body, "/api/account/self-deletion")
    try:
        result = self_delete.erase(caller, body.nonce, body.confirm)
    except self_delete.SelfDeleteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    auth.clear_cookie(response)
    result["confirmed_with"] = confirmed
    return result


@app.get("/api/session")
def session(sess: dict = Depends(auth.current_session)):
    body = {"ok": True, "authenticated": True, "issued_at": sess.get("iat"),
            "person_key": auth.person_of(sess), "role": auth.role_of(sess)}
    if auth.operator_of(sess):
        body["operator"] = auth.operator_of(sess)
    # THE NAME OF WHOEVER IS SIGNED IN, resolved through the identity registry
    # and never hardcoded. Omitted when unresolvable so the client falls back
    # to "Hi there" — which is also what a break-glass operator gets, because
    # that session is not a person and must not borrow one's name.
    person = auth.person_of(sess)
    name = whoami.display_name_for(person) if person else None
    if name:
        body["display_name"] = name
    # What the UI shows. The routes behind each one enforce the same switches.
    body["features"] = accounts_mod.features(person) if person else {f: True for f in accounts_mod.FEATURES}
    return body


@app.get("/api/feed")
def get_feed(
    sess: dict = Depends(auth.current_session),
    limit: int = Query(50, ge=1, le=1000),
    skill: Optional[str] = Query(None),
    kind: Optional[str] = Query(None),
    destination: Optional[str] = Query(None),
    since: Optional[str] = Query(None, description="ISO-8601 ts; returns events strictly newer"),
    before: Optional[str] = Query(None, description="ISO-8601 ts; returns events strictly older"),
):
    return feed_mod.query(limit=limit, skill=skill, kind=kind,
                          destination=destination, since=since, before=before,
                          viewer=_viewer(sess), person=auth.person_of(sess),
                          role=auth.role_of(sess))


@app.get("/api/feed/summary")
def get_feed_summary(
    sess: dict = Depends(auth.current_session),
    tz: Optional[str] = Query(None, max_length=64,
                              description="Caller's IANA timezone, e.g. America/Chicago. "
                                          "Invalid or absent -> UTC."),
):
    """Today's counts by kind over the WHOLE feed — the hero's source.

    Registered after /api/feed but the paths are distinct, so ordering is not
    load-bearing here.
    """
    return feed_mod.summary(tz_name=tz, viewer=_viewer(sess),
                            person=auth.person_of(sess), role=auth.role_of(sess))


class ChatRequest(BaseModel):
    thread_id: str = Field(chat_mod.DIRECT_THREAD, min_length=1, max_length=64)
    # May be empty when attachments carry the turn — sending a photo with no
    # caption is a normal thing to do. The handler rejects wholly empty turns.
    message: str = Field("", max_length=8000)
    attachments: List[str] = Field(default_factory=list, max_length=10)


class ThreadCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    category_id: Optional[str] = Field(None, max_length=40)


class ThreadRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


@app.post("/api/chat")
def post_chat(body: ChatRequest, sess: dict = Depends(auth.current_session)):
    # A thread must exist and be live before it can take a message. Archived
    # threads are readable but closed to new turns — otherwise "archive" would
    # be a suggestion rather than a state.
    auth.require_bodies(sess)
    thread = _reach_thread(body.thread_id, sess)
    if thread["is_direct"]:
        auth.require_feature(sess, "ask")
    if thread["archived"]:
        raise HTTPException(status_code=409, detail="That channel is archived.")

    if not body.message.strip() and not body.attachments:
        raise HTTPException(status_code=422, detail="Nothing to send.")

    # Every referenced attachment must exist AND belong to this thread —
    # otherwise an id from another conversation could be replayed into this one.
    for att_id in body.attachments:
        rec = attachments_mod.get(att_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Attachment not found.")
        if rec["thread_id"] != body.thread_id:
            raise HTTPException(
                status_code=403, detail="That attachment belongs to another conversation."
            )

    if thread["is_direct"]:
        stream = chat_mod.stream_chat(body.thread_id, body.message, body.attachments,
                                      person_key=auth.person_of(sess), role=auth.role_of(sess))
    else:
        # A team channel: people talk here, and Jarvis answers when called
        # (app/channels.py). Posting needs a person — it is their message.
        auth.require_person(sess)
        can_ask, refusal = channels_mod.may_call(body.thread_id, auth.person_of(sess))
        stream = chat_mod.stream_channel_post(
            thread, body.message, body.attachments, auth.person_of(sess), auth.role_of(sess),
            can_ask=can_ask, refusal=refusal)
    return StreamingResponse(
        stream,
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            # Stop any reverse proxy (cloudflared included) from buffering the
            # stream into one lump, which would defeat progressive rendering.
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/chat/history")
def get_chat_history(
    sess: dict = Depends(auth.current_session),
    thread_id: str = Query(chat_mod.DIRECT_THREAD, min_length=1, max_length=64),
    after: int = Query(0, ge=0, description="only messages newer than this id (a channel's poll)"),
    before: int = Query(0, ge=0, description="only messages older than this id"),
    limit: int = Query(0, ge=0, le=200, description="newest page, or the page older than `before`"),
):
    """Durable per-thread transcript. Survives reload AND service restart."""
    auth.require_bodies(sess)
    thread = _reach_thread(thread_id, sess)
    if thread["is_direct"]:
        auth.require_feature(sess, "ask")
    people = channels_mod.directory()
    # A poll asks for what is new and must not be cut off by the page size.
    # Opening the thread, or walking upward, asks for one page.
    has_more = False
    if after:
        raw = chat_mod.get_history(thread_id, after_id=after)
    elif limit:
        raw = chat_mod.get_history(thread_id, before_id=before, limit=limit + 1)
        if len(raw) > limit:
            has_more = True
            raw = raw[1:]
    else:
        raw = chat_mod.get_history(thread_id)
    messages = [chat_mod.public_message(m, people) for m in raw]
    # Resolve attachment ids to full records so a reload can re-render chips
    # without one request per attachment.
    role = auth.role_of(sess)
    for m in messages:
        ids = m.get("attachments") or []
        m["attachments"] = attachments_mod.public_many(ids) if ids else []
        saved = m.get("actions") or []
        m["actions"] = agent_status.live_actions(saved, role, auth.person_of(sess) or "") if saved else []
        if len(m["actions"]) < len(saved):
            threads_mod.bump_counter("chat_history_action_hidden")
    # Whom Jarvis is answering in this channel right now, so the others see it working.
    answering = [] if thread["is_direct"] else [
        channels_mod.name_of(k, people) for k in channels_mod.answering(thread_id) if k]
    return {"thread_id": thread_id, "messages": messages, "count": len(messages),
            "last_id": threads_mod.max_message_id(thread_id), "has_more": has_more,
            "jarvis_answering": answering}


# ------------------------------------------------------------------- threads


@app.get("/api/threads")
def get_threads(
    sess: dict = Depends(auth.current_session),
    include_archived: bool = Query(False),
):
    viewer, unscoped = _thread_scope(sess)
    items = threads_mod.list_threads(include_archived=include_archived,
                                     viewer=viewer, unscoped=unscoped)
    if viewer and not accounts_mod.feature_on(viewer, "ask"):
        items = [t for t in items if not t["is_direct"]]
    # The list screen shows a preview line per row; fetching it here keeps the
    # client to one request instead of one per channel.
    #
    # THE PREVIEW IS A MESSAGE BODY. It is the one place structure and content
    # meet, so the operator gate applies to it too — an operator sees the row,
    # the name, the timestamp and the membership, and no text from inside.
    bodies = not auth.is_operator(sess)
    people = channels_mod.directory()
    # UNREAD IS ALSO CONTENT-ADJACENT (a mention count reads the text), so the
    # operator gets none; it has no person to have read anything anyway.
    unread = threads_mod.unread(viewer, [t["thread_id"] for t in items]) if bodies else {}
    for t in items:
        last = threads_mod.last_message(t["thread_id"]) if bodies else None
        t["preview"] = last["content"][:160] if last else None
        t["preview_role"] = last["role"] if last else None
        t["preview_mine"] = bool(last and last.get("author") and last["author"] == viewer)
        t["preview_author_name"] = (channels_mod.name_of(last["author"], people)
                                    if last and last.get("author") else None)
        t["members"] = [m["person_key"] for m in threads_mod.members(t["thread_id"])]
        u = unread.get(t["thread_id"])
        t["unread"] = bool(u)
        t["unread_count"] = u["count"] if u else 0
        t["mentions"] = sum(1 for m in u["messages"] if m["role"] == "user"
                            and channels_mod.mentioned(m["content"], people, among=[viewer])) if u else 0
    counts = threads_mod.counts() if unscoped else {
        "active": len(items),
        "archived": 0,
        "channels": sum(1 for t in items if not t["is_direct"]),
        "messages": 0,
    }
    return {"threads": items, "count": len(items), "counts": counts,
            "bodies_visible": bodies, "categories": threads_mod.categories(),
            "jarvis_replies": channels_mod.mode(), "call_names": channels_mod.call_names()}


@app.post("/api/threads", status_code=201)
def post_thread(body: ThreadCreate, sess: dict = Depends(auth.current_session)):
    """Owner and admins open channels; members are added to them."""
    auth.require_person(sess)
    if auth.role_of(sess) not in ("owner", "admin"):
        threads_mod.bump_counter("channel_create_refused")
        raise HTTPException(status_code=403, detail="Only an admin or the owner can create channels.")
    try:
        # created_by='user' — the UI shows the spark mark only for channels
        # Jarvis opened, which is what that mark means.
        return {"ok": True, "thread": threads_mod.create_thread(
            body.name, created_by="user", creator=auth.person_of(sess), category_id=body.category_id)}
    except threads_mod.CategoryNotFound:
        raise HTTPException(status_code=422, detail="No such category.")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class UiPref(BaseModel):
    value: Any


@app.get("/api/ui-prefs")
def get_ui_prefs(sess: dict = Depends(auth.current_session)):
    """The signed-in person's own look of the app; nobody reads another's."""
    auth.require_person(sess)
    return {"prefs": ui_prefs_mod.get_all(auth.person_of(sess))}


@app.put("/api/ui-prefs/{key}")
def put_ui_pref(key: str, body: UiPref, sess: dict = Depends(auth.current_session)):
    auth.require_person(sess)
    if key not in ui_prefs_mod.KEYS:
        raise HTTPException(status_code=404, detail="No such setting.")
    try:
        return {"ok": True, "prefs": ui_prefs_mod.put(auth.person_of(sess), key, body.value)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class ThreadCategory(BaseModel):
    category_id: Optional[str] = Field(None, max_length=40)


@app.put("/api/threads/{thread_id}/category")
def put_thread_category(thread_id: str, body: ThreadCategory, sess: dict = Depends(auth.current_session)):
    """Move a channel into a section, or out of every section (null)."""
    auth.require_person(sess)
    auth.require_admin(sess)
    _reach_thread(thread_id, sess)
    try:
        return {"ok": True, "thread": threads_mod.set_category(thread_id, body.category_id)}
    except threads_mod.ThreadProtected as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except threads_mod.CategoryNotFound:
        raise HTTPException(status_code=422, detail="No such category.")


@app.patch("/api/threads/{thread_id}")
def patch_thread(
    thread_id: str, body: ThreadRename, sess: dict = Depends(auth.current_session)
):
    _manage_channel(_reach_thread(thread_id, sess), sess, "rename")
    try:
        return {"ok": True, "thread": threads_mod.rename_thread(thread_id, body.name)}
    except threads_mod.ThreadProtected as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except threads_mod.ThreadNotFound:
        raise HTTPException(status_code=404, detail="No such conversation.")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/threads/{thread_id}/archive")
def post_thread_archive(
    thread_id: str,
    sess: dict = Depends(auth.current_session),
    archived: bool = Query(True, description="false un-archives"),
):
    """Archive is a FLAG. Nothing is ever hard-deleted — see app/threads.py."""
    _manage_channel(_reach_thread(thread_id, sess), sess, "archive")
    try:
        return {"ok": True, "thread": threads_mod.set_archived(thread_id, archived)}
    except threads_mod.ThreadProtected as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except threads_mod.ThreadNotFound:
        raise HTTPException(status_code=404, detail="No such conversation.")


def _manage_channel(thread: dict, sess: dict, what: str) -> None:
    """A team channel is shared, so renaming or archiving it changes it for
    everyone in it: owner and admins only, like creating one and choosing who
    is in it. The direct line keeps its own refusal (409, ThreadProtected)."""
    if thread["is_direct"]:
        return
    if auth.role_of(sess) not in ("owner", "admin"):
        threads_mod.bump_counter(f"channel_{what}_refused")
        raise HTTPException(status_code=403, detail=f"Only an admin or the owner can {what} a channel.")


class ReadMark(BaseModel):
    last_id: int = Field(..., ge=0)


@app.post("/api/threads/{thread_id}/read")
def post_thread_read(thread_id: str, body: ReadMark, sess: dict = Depends(auth.current_session)):
    """How far this person has read: the sidebar's unread dot goes out.

    Only for threads that are theirs to have read: their direct line or a
    channel they were added to. An admin looking into a channel they are not
    in leaves no position, so it never starts counting unread for them."""
    auth.require_person(sess)
    thread = _reach_thread(thread_id, sess)
    me = auth.person_of(sess)
    if not (thread["direct_for"] == me or threads_mod.is_member(thread_id, me)):
        return {"ok": True, "tracked": False, "last_read_id": None}
    return {"ok": True, "tracked": True, "last_read_id": threads_mod.mark_read(thread_id, me, body.last_id)}


class MemberAdd(BaseModel):
    person_key: str = Field(..., min_length=1, max_length=64)


@app.get("/api/threads/{thread_id}/members")
def get_thread_members(thread_id: str, sess: dict = Depends(auth.current_session)):
    """Membership is STRUCTURE — readable by anyone who can reach the channel,
    the break-glass operator included. That is the whole point of the split."""
    _reach_thread(thread_id, sess)
    return {"thread_id": thread_id, "members": threads_mod.members(thread_id)}


@app.post("/api/threads/{thread_id}/members", status_code=201)
def post_thread_member(
    thread_id: str, body: MemberAdd, sess: dict = Depends(auth.current_session)
):
    """Add someone to a channel. Admin or owner only.

    An operator cannot do this: adding a member is a change to who can read the
    customer's conversations, and break-glass exists to look, not to grant.
    Any admin may add, not only the channel's creator: admins are the ones who
    open channels, so an admin who did not open this one still runs it.
    Someone already in the channel is a 409, decided by the insert itself, so
    two adds racing each other cannot both report success.
    """
    _require_member_admin(sess, "add")
    _reach_thread(thread_id, sess)
    if body.person_key not in accounts_mod.known_people():
        raise HTTPException(status_code=422, detail="No such person.")
    try:
        out = threads_mod.add_member(thread_id, body.person_key, added_by=auth.person_of(sess))
    except threads_mod.ThreadProtected as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except threads_mod.ThreadNotFound:
        raise HTTPException(status_code=404, detail="No such conversation.")
    if not out["added"]:
        threads_mod.bump_counter("channel_member_duplicate")
        raise HTTPException(status_code=409, detail="They are already in this channel.")
    threads_mod.bump_counter("channel_member_added")
    return {"ok": True, **out}


@app.delete("/api/threads/{thread_id}/members/{person_key}")
def delete_thread_member(
    thread_id: str, person_key: str, sess: dict = Depends(auth.current_session)
):
    _require_member_admin(sess, "remove")
    _reach_thread(thread_id, sess)
    out = threads_mod.remove_member(thread_id, person_key)
    if not out["removed"]:
        raise HTTPException(status_code=404, detail="They are not in this channel.")
    threads_mod.bump_counter("channel_member_removed")
    return {"ok": True, **out}


def _require_member_admin(sess: dict, what: str) -> None:
    try:
        auth.require_admin(sess)
    except HTTPException:
        threads_mod.bump_counter(f"channel_member_{what}_refused")
        raise


class DecisionRequest(BaseModel):
    decision: Optional[str] = Field(None, pattern="^(approve|reject|approved|rejected)$")
    callback: Optional[str] = Field(None, max_length=2000)


def _approvals_on() -> None:
    if not switches_mod.on("sentinel"):
        raise HTTPException(status_code=503, detail="sentinel_off: approvals are unavailable while Sentinel is off.")


def _approvals_manager(sess: dict) -> None:
    """Approvals is the owner's and admins' page. A member never has it, even
    when something of theirs is waiting."""
    if auth.role_of(sess) not in ("owner", "admin"):
        threads_mod.bump_counter("approvals_member_refused")
        raise HTTPException(status_code=403, detail="Approvals are for the owner and admins.")


@app.get("/api/approvals")
def get_approvals(
    sess: dict = Depends(auth.current_session),
    status: Optional[str] = Query(None, pattern="^(pending|approved|rejected|expired)$"),
    kind: Optional[str] = Query(None, pattern="^browser$"),
):
    # The tenant's queue is the owner's (spec W3): draft outbound mail and
    # config changes; admins see only their own browser approvals
    # (approvals.may_see). Members get no queue at all: kind=browser is the
    # browser window asking for the person's own sign-in asks and nothing
    # else. The break-glass operator sees none — support may READ the
    # tenant's world but must never approve on their behalf.
    auth.require_person(sess)
    _approvals_on()
    if kind == "browser":
        out = approvals_mod.query(status=status, person=auth.person_of(sess), role=auth.role_of(sess))
        out["approvals"] = [a for a in out["approvals"] if a.get("for_person") == auth.person_of(sess)]
        return out
    _approvals_manager(sess)
    out = approvals_mod.query(status=status, person=auth.person_of(sess), role=auth.role_of(sess))
    try:
        out["tasks_to_review"] = len(tasks_store.review_queue(auth.person_of(sess)))
    except Exception as exc:
        threads_mod.bump_counter("tasks_review_count_failed")
        logging.getLogger("app").error("approvals: tasks waiting for review could not be counted (%s)",
                                       type(exc).__name__)
        out["tasks_to_review"] = None
    return out


@app.post("/api/approvals/{request_id}")
def post_approval(
    request_id: str,
    body: DecisionRequest,
    sess: dict = Depends(auth.current_session),
):
    # Who may decide what is approvals.may_decide, enforced in decide(). A
    # member decides only their own browser sign-in ask, from the browser window.
    auth.require_person(sess)
    _approvals_on()
    decided_by = auth.person_of(sess)
    if auth.role_of(sess) not in ("owner", "admin"):
        row = approvals_mod.store.get_approval(request_id)
        if row is None or not approvals_mod.personal(row) or row["user_id"] != decided_by:
            _approvals_manager(sess)
    decision = {"approve": "approved", "reject": "rejected"}.get((body.decision or "").lower(), body.decision)
    scope, via = approvals_mod.default_scope(request_id), "pwa_session"
    if body.callback:
        try:
            answer = approvals_mod.answer_from_callback(request_id, body.callback, decided_by)
        except sentinel_mod.CallbackRefused as exc:
            threads_mod.bump_counter("approvals_callback_refused")
            raise HTTPException(status_code=403, detail=f"Approval callback refused: {exc}.")
        if decision and decision != answer["decision"]:
            raise HTTPException(status_code=409, detail="The decision does not match the signed callback.")
        decision, scope, via = answer["decision"], answer["scope"], "signed_callback"
    if decision not in ("approved", "rejected"):
        raise HTTPException(status_code=422, detail="Send the card's signed callback or a decision.")
    try:
        updated = approvals_mod.decide(request_id, decision, decided_by, scope=scope, via=via,
                                       role=auth.role_of(sess))
    except LookupError:
        raise HTTPException(status_code=404, detail="No such approval request.")
    except PermissionError as exc:
        threads_mod.bump_counter("approvals_decision_refused")
        raise HTTPException(status_code=403, detail=str(exc))
    except approvals_mod.ConfigChangeRefused as exc:
        # The approval was genuine but the change could not be applied — a
        # forbidden key, or the live value moved since the proposal was written.
        # 409 (conflict), and the request is STILL PENDING: the owner can
        # re-propose against reality. Deliberately distinct from a 422, because
        # nothing about the request was malformed.
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        # Already resolved, or a decision value that got past the pattern.
        raise HTTPException(status_code=409, detail=str(exc))
    return {"ok": True, "approval": updated}


class EmailEdit(BaseModel):
    rev: int = Field(..., ge=0)
    to: str = Field(..., min_length=3, max_length=1000)
    cc: str = Field("", max_length=1000)
    subject: str = Field(..., min_length=1, max_length=300)
    body: str = Field(..., min_length=1, max_length=20000)


class EmailSend(BaseModel):
    rev: int = Field(..., ge=0)


def _email_card(call):
    from app import email_drafts  # noqa: PLC0415
    try:
        out = call()
    except LookupError:
        raise HTTPException(status_code=404, detail="No such email.")
    except email_drafts.EditRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    if out is None:
        raise HTTPException(status_code=404, detail="No such email.")
    return out


@app.get("/api/approvals/{request_id}/email")
def get_approval_email(request_id: str, sess: dict = Depends(auth.current_session)):
    """The email under a reply in Ask Yamin: the owner and the person it sends
    from see it; anyone else gets 404, the operator included."""
    from app import email_drafts  # noqa: PLC0415
    auth.require_person(sess)
    _approvals_on()
    return _email_card(lambda: email_drafts.view(request_id, auth.person_of(sess), auth.role_of(sess)))


@app.patch("/api/approvals/{request_id}/email")
def patch_approval_email(request_id: str, body: EmailEdit, sess: dict = Depends(auth.current_session)):
    from app import email_drafts  # noqa: PLC0415
    auth.require_person(sess)
    _approvals_on()
    return _email_card(lambda: email_drafts.edit(request_id, auth.person_of(sess), auth.role_of(sess),
                                                 rev=body.rev, to=body.to, cc=body.cc, subject=body.subject,
                                                 body=body.body))


@app.post("/api/approvals/{request_id}/email/send")
def post_approval_email_send(request_id: str, body: EmailSend, sess: dict = Depends(auth.current_session)):
    """Send is Approve for this one email, bound to the revision the card showed."""
    from app import email_drafts  # noqa: PLC0415
    auth.require_person(sess)
    _approvals_on()
    return _email_card(lambda: email_drafts.send(request_id, auth.person_of(sess), auth.role_of(sess),
                                                 rev=body.rev))


@app.get("/api/sentinel/held/{action_id}")
def get_held_action(action_id: int, sess: dict = Depends(auth.current_session)):
    """What a held action would have done, in full, so the owner can judge it.
    The feed line and the audit row carry structure only; this carries the
    message. Owner-only: the operator sees structure, never bodies."""
    auth.require_owner(sess)
    _approvals_on()
    from app import platform_store  # noqa: PLC0415
    row = platform_store.get_held(action_id)
    if not row:
        raise HTTPException(status_code=404, detail="No held action with that id.")
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}


class LeadCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    email: Optional[str] = Field(None, max_length=320)
    phone: Optional[str] = Field(None, max_length=64)
    property: Optional[str] = Field(None, max_length=300)
    price_point: Optional[str] = Field(None, max_length=64)
    source: Optional[str] = Field(None, max_length=120)
    notes: Optional[str] = Field(None, max_length=4000)
    status: Optional[str] = Field(None, max_length=80)
    pipeline: Optional[str] = Field(None, max_length=40)
    temperature: Optional[str] = Field(None, max_length=20)
    follow_up: Optional[str] = Field(None, max_length=500)
    owner_person: Optional[str] = Field(None, max_length=64)
    thread_id: Optional[str] = Field(None, max_length=64)
    next_touch_at: Optional[str] = Field(None, max_length=40)
    pre_approved: Optional[str] = Field(None, pattern=r"^(yes|no|)$")
    timeline: Optional[str] = Field(None, max_length=80)
    rent_own: Optional[str] = Field(None, pattern=r"^(rent|own|)$")
    lease_expiration: Optional[str] = Field(None, pattern=r"^(\d{4}-\d{2}-\d{2}|)$")


class LeadPatch(BaseModel):
    """Every field optional — this is a PARTIAL update by design.

    A whole-row write from the UI would silently revert a change a skill made
    between the read and the save.
    """
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    email: Optional[str] = Field(None, max_length=320)
    phone: Optional[str] = Field(None, max_length=64)
    property: Optional[str] = Field(None, max_length=300)
    price_point: Optional[str] = Field(None, max_length=64)
    source: Optional[str] = Field(None, max_length=120)
    notes: Optional[str] = Field(None, max_length=4000)
    status: Optional[str] = Field(None, max_length=80)
    pipeline: Optional[str] = Field(None, max_length=40)
    temperature: Optional[str] = Field(None, max_length=20)
    follow_up: Optional[str] = Field(None, max_length=500)
    owner_person: Optional[str] = Field(None, max_length=64)
    thread_id: Optional[str] = Field(None, max_length=64)
    next_touch_at: Optional[str] = Field(None, max_length=40)
    pre_approved: Optional[str] = Field(None, pattern=r"^(yes|no|)$")
    timeline: Optional[str] = Field(None, max_length=80)
    rent_own: Optional[str] = Field(None, pattern=r"^(rent|own|)$")
    lease_expiration: Optional[str] = Field(None, pattern=r"^(\d{4}-\d{2}-\d{2}|)$")


class LeadTouch(BaseModel):
    kind: str = Field(..., pattern=r"^(call|text|email|met|showing|note)$")
    note: Optional[str] = Field(None, max_length=4000)
    reached: bool = True
    next_touch_at: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


def _leads_writable() -> None:
    if leads_src.source() != "store":
        raise HTTPException(
            status_code=409,
            detail="This tenant reads leads from a Google Sheet; editing in-app is "
                   "disabled until it is migrated to app-native storage.",
        )


def _lead_in_reach(sess: dict, lead_id: str) -> dict:
    """A member reaches their own leads; owner, admin and operator reach all.
    Someone else's lead is a 404, not a 403: its existence is not theirs to
    learn either."""
    lead = leads_store.get(lead_id)
    viewer = _viewer(sess)
    if lead is None or (viewer is not None and lead.get("owner_person") != viewer):
        raise HTTPException(status_code=404, detail="No such lead.")
    return lead


def _owner_for_write(sess: dict, asked: Optional[str]) -> str:
    """Who a new or reassigned lead belongs to. A member's leads are their
    own; only owner and admin hand one to someone else. The key has to name
    someone on the team — a typo must not park a lead where nobody can see it."""
    me = auth.person_of(sess)
    if asked and asked != me and auth.role_of(sess) not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only an admin or the owner can give a lead to someone else.")
    owner = asked or me
    if owner not in accounts_mod.known_people():
        raise HTTPException(status_code=422, detail="That person is not on the team.")
    return owner


def _closed_lead_fields(fields: dict) -> dict:
    """Status and temperature stay in the screen's closed lists. Case is
    normalised. Anything else is a 422, not a new word on the chip."""
    if fields.get("status"):
        try:
            fields["status"] = leads_store.canonical_status(fields["status"])
        except leads_store.LeadError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    if fields.get("temperature"):
        try:
            fields["temperature"] = leads_store.canonical_temperature(fields["temperature"])
        except leads_store.LeadError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    if "pipeline" in fields:
        try:
            fields["pipeline"] = leads_store.canonical_pipeline(fields.get("pipeline") or "")
        except leads_store.LeadError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    if "archive_bucket" in fields and fields["archive_bucket"] not in ("", *leads_store.ARCHIVE_BUCKETS):
        raise HTTPException(status_code=422, detail="archive_bucket must be old, purchased or sold.")
    try:
        return leads_store.canonical_qualifiers(fields)
    except leads_store.LeadError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/leads", status_code=201)
def create_lead(body: LeadCreate, sess: dict = Depends(_needs("leads"))):
    """App-native only. Writing our own store is NOT a shared-surface write, so
    it needs no write-guard arming; exporting to a tenant's Sheet does, and that
    lives in the connector."""
    auth.require_person(sess)
    _leads_writable()
    fields = _closed_lead_fields(body.model_dump(exclude_none=True))
    fields["owner_person"] = _owner_for_write(sess, fields.get("owner_person"))
    name = fields.pop("name")
    try:
        return {"ok": True, "lead": leads_store.create_with_cadence(
            name, by=auth.person_of(sess), **fields)}
    except leads_store.LeadError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/leads/{lead_id}")
def get_lead(lead_id: str, sess: dict = Depends(_needs("leads"))):
    """One lead and its timeline. The operator sees the timeline's shape — when,
    who, what kind — and not what was written."""
    if leads_src.source() != "store":
        raise HTTPException(status_code=409, detail="Leads are sheet-backed for this tenant.")
    lead = _lead_in_reach(sess, lead_id)
    bodies = not auth.is_operator(sess)
    timeline = [{**t, "by_name": leads_src._display_name(t.get("by_person")),
                 "note": t.get("note") if bodies else None}
                for t in leads_store.touches(lead_id)]
    row = leads_src._to_screen_row(lead)
    if not bodies:
        row["follow_up"] = ""
        row["internal_email"] = ""
    row.update({"email": (lead.get("email") or "") if bodies else "",
                "phone": (lead.get("phone") or "") if bodies else "",
                "source": lead.get("source") or "", "owner_person": lead.get("owner_person") or "",
                "notes": (lead.get("notes") or "") if bodies else "",
                "price_point": (lead.get("price_point") or "") if bodies else "",
                **{k: (lead.get(k) or "") if bodies else "" for k in leads_store.QUALIFY_FIELDS}})
    return {"lead": row, "timeline": timeline, "today": leads_store.today_local().isoformat()}


@app.post("/api/leads/{lead_id}/touches", status_code=201)
def log_lead_touch(lead_id: str, body: LeadTouch, sess: dict = Depends(_needs("leads"))):
    auth.require_person(sess)
    _leads_writable()
    _lead_in_reach(sess, lead_id)
    try:
        res = leads_store.log_contact(lead_id, auth.person_of(sess), body.kind, note=body.note,
                                      reached=body.reached, next_touch_at=body.next_touch_at)
    except leads_store.LeadNotFound:
        raise HTTPException(status_code=404, detail="No such lead.")
    except leads_store.LeadError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"ok": True, "lead": leads_src._to_screen_row(res["lead"]), "touch": res["touch"]}


class LeadImportRun(BaseModel):
    token: str = Field(..., max_length=64)
    #: Each agent name the team list couldn't place -> a person key, or null for nobody.
    agents: Dict[str, Optional[str]] = Field(default_factory=dict)


@app.post("/api/leads/import/preview")
async def preview_lead_import(file: UploadFile = File(...), sess: dict = Depends(auth.current_session)):
    """Owner only: read an uploaded tracker and say what importing it would do.
    Writes nothing."""
    auth.require_owner(sess)
    _leads_writable()
    from app import leads_upload  # noqa: PLC0415
    data = await file.read(leads_upload.MAX_BYTES + 1)
    try:
        return leads_upload.preview(auth.person_of(sess), file.filename or "", data)
    except leads_upload.UploadError as exc:
        return JSONResponse(status_code=422, content={"error": exc.error, "detail": exc.detail})


@app.post("/api/leads/import/run")
def run_lead_import(body: LeadImportRun, sess: dict = Depends(auth.current_session)):
    auth.require_owner(sess)
    _leads_writable()
    from app import leads_upload  # noqa: PLC0415
    try:
        return leads_upload.run(auth.person_of(sess), body.token, body.agents, accounts_mod.known_people())
    except leads_upload.UploadError as exc:
        return JSONResponse(status_code=422, content={"error": exc.error, "detail": exc.detail})


@app.patch("/api/leads/{lead_id}")
def patch_lead(lead_id: str, body: LeadPatch, sess: dict = Depends(_needs("leads"))):
    auth.require_person(sess)
    _leads_writable()
    _lead_in_reach(sess, lead_id)
    fields = _closed_lead_fields(body.model_dump(exclude_unset=True, exclude_none=True))
    if "owner_person" in fields:
        fields["owner_person"] = _owner_for_write(sess, fields["owner_person"])
    try:
        return {"ok": True, "lead": leads_store.update(lead_id, **fields)}
    except leads_store.LeadNotFound:
        raise HTTPException(status_code=404, detail="No such lead.")
    except leads_store.LeadError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/leads/{lead_id}/archive")
def archive_lead(lead_id: str, sess: dict = Depends(_needs("leads"))):
    auth.require_person(sess)
    _leads_writable()
    _lead_in_reach(sess, lead_id)
    try:
        return {"ok": True, "lead": leads_store.set_archived(lead_id, True)}
    except leads_store.LeadNotFound:
        raise HTTPException(status_code=404, detail="No such lead.")


@app.get("/api/leads")
def get_leads(sess: dict = Depends(_needs("leads")),
              archive: Optional[str] = Query(None),
              limit: Optional[int] = Query(None, ge=1, le=200),
              offset: int = Query(0, ge=0),
              show: Optional[str] = Query(None),
              agent: Optional[str] = Query(None, max_length=120)):
    if archive and archive not in leads_store.ARCHIVE_BUCKETS:
        raise HTTPException(status_code=422, detail="archive must be old, purchased or sold.")
    if show and show not in ("all", "due", "needs_touch", "hot", "new"):
        raise HTTPException(status_code=422, detail="show must be all, due, needs_touch, hot or new.")
    try:
        payload = leads_src.load(
            viewer=_viewer(sess), archive_bucket=archive,
            limit=limit, offset=offset, show=None if show in (None, "all") else show,
            agent=agent)
        # follow_up and the internal address are the agent's own words.
        if auth.is_operator(sess):
            for lead in payload.get("leads") or []:
                lead["follow_up"] = ""
                lead["internal_email"] = ""
        return payload
    except leads_mod.LeadsUnavailable as exc:
        # 503 with a real body, matching /api/health's contract: the client
        # renders this as an honest error, never as an empty lead list.
        return JSONResponse(
            status_code=503,
            content={
                "error": exc.message,
                "detail": exc.detail,
                "leads": [],
                "count": 0,
            },
        )


# --------------------------------------------------------------------- tasks
#
# THE SHARED LIST IS TEAM-VISIBLE. A task someone typed, or that the team
# created, is everyone's. A task taken from one person's texts, personal mail,
# or calls is not: only the source owner, an explicit assignee, and a real
# person who created it can see it. Another admin does not, and neither does
# an operator. The feed uses the same rule, so a private title does not show
# up there either.


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    detail: Optional[str] = Field(None, max_length=4000)
    assignee: Optional[str] = Field(None, max_length=64)
    priority: Optional[str] = Field(None, pattern=r"^(high|medium|low)$")
    deadline: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class TaskPatch(BaseModel):
    """Every field optional — a PARTIAL update, for the same reason as leads."""
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    detail: Optional[str] = Field(None, max_length=4000)
    priority: Optional[str] = Field(None, pattern=r"^(high|medium|low)$")
    deadline: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class TaskAssign(BaseModel):
    """assignee=null unassigns. Explicit, because "no assignee" is a real
    decision and must not require deleting and recreating the task."""
    assignee: Optional[str] = Field(None, max_length=64)


class TaskStatus(BaseModel):
    status: str = Field(..., pattern=r"^(open|in_progress|done)$")


class TaskCalendar(BaseModel):
    on: bool


@app.get("/api/inbox")
def get_inbox(sess: dict = Depends(auth.current_session)):
    """Jarvis's own mailbox, newest first. Owner and admin only.

    A member's mail is not this list, and a break-glass operator does not
    read subjects. Reading does not mark anything read and does not send.
    """
    auth.require_person(sess)
    if auth.role_of(sess) not in ("owner", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the owner or an admin can see Jarvis's inbox.",
        )
    return inbox_mod.snapshot()


def _task_status_filter(raw: Optional[str]):
    """One status, or several separated by commas. Blank is no status filter."""
    if raw is None:
        return None
    parts = [part.strip() for part in str(raw).split(",") if part.strip()]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else parts


@app.get("/api/tasks")
def get_tasks(sess: dict = Depends(_needs("tasks")),
              status_: Optional[str] = Query(None, alias="status"),
              priority: Optional[str] = Query(None),
              assignee: Optional[str] = Query(None),
              stale: Optional[bool] = Query(None),
              archived: bool = Query(False),
              limit: Optional[int] = Query(None, ge=1, le=200),
              cursor: Optional[str] = Query(None, max_length=80)):
    # STRUCTURE, NOT BODIES — the same line drawn for thread previews. An
    # operator sees shared titles and none of the detail. A private-source
    # task is not in this payload unless the session is the source owner,
    # the assignee, or the person who created it.
    bodies = not auth.is_operator(sess)
    # "open,in_progress" is the Open tab: not done. One status stays one status.
    # Privacy is unchanged: person and role still scope the page.
    status = _task_status_filter(status_)
    try:
        out = tasks_src.load(
            bodies=bodies, status=status, priority=priority, assignee=assignee,
            stale=stale, archived=archived, person=auth.person_of(sess),
            role=auth.role_of(sess), limit=limit, cursor=cursor)
    except tasks_store.TaskError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {**out, "board": {"team_edits": task_board.team_edits(), "calendar": task_board.calendar()}}


@app.post("/api/tasks", status_code=201)
def create_task(body: TaskCreate, sess: dict = Depends(_needs("tasks"))):
    """Any person on the team may add to the shared list."""
    auth.require_person(sess)
    _tasks_writable()
    try:
        return {"ok": True, "task": _present_task(tasks_store.create(
            title=body.title, created_by=auth.person_of(sess),
            detail=body.detail, assignee=body.assignee,
            priority=body.priority, deadline=body.deadline,
            source="manual"), sess)}
    except tasks_store.TaskError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.patch("/api/tasks/{task_id}")
def patch_task(task_id: str, body: TaskPatch, sess: dict = Depends(_needs("tasks"))):
    _may_manage_task(sess)
    _tasks_writable()
    _task_or_404(task_id, sess)
    try:
        fields = body.model_dump(exclude_unset=True)
        return {"ok": True, "task": _present_task(tasks_store.update(task_id, **fields), sess)}
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such task.")
    except tasks_store.TaskError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/tasks/{task_id}/assign")
def assign_task(task_id: str, body: TaskAssign, sess: dict = Depends(_needs("tasks"))):
    _may_manage_task(sess)
    _tasks_writable()
    _task_or_404(task_id, sess)
    try:
        return {"ok": True, "task": _present_task(tasks_store.assign(
            task_id, body.assignee, by=auth.person_of(sess)), sess)}
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such task.")
    except tasks_store.TaskError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/tasks/{task_id}/status")
def set_task_status(task_id: str, body: TaskStatus,
                    sess: dict = Depends(_needs("tasks"))):
    _tasks_writable()
    task = _task_or_404(task_id, sess)
    _may_change_status(sess, task)
    try:
        return {"ok": True, "task": _present_task(tasks_store.set_status(
            task_id, body.status, by=auth.person_of(sess)), sess)}
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such task.")
    except tasks_store.TaskError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/tasks/{task_id}/calendar")
def set_task_calendar(task_id: str, body: TaskCalendar, sess: dict = Depends(_needs("tasks"))):
    """The task's own switch for its all-day event on its person's calendar.
    The same people who may tick it done may switch it."""
    _tasks_writable()
    task = _task_or_404(task_id, sess)
    _may_change_status(sess, task)
    if not task_board.calendar():
        raise HTTPException(status_code=409, detail="The task calendar is off for this team.")
    try:
        task = tasks_store.set_calendar(task_id, body.on)
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such task.")
    result = task_calendar.sync(task)
    return {"ok": True, "calendar": result, "task": _present_task(tasks_store.get(task_id), sess)}


class TaskReview(BaseModel):
    decision: str = Field(..., pattern=r"^(keep|dismiss)$")


@app.get("/api/tasks/review")
def get_tasks_review(sess: dict = Depends(_needs("tasks"))):
    """Tasks read from this person's texts, waiting for them to keep or
    dismiss. Only the person whose texts they came from sees them, and it is
    part of Approvals, so only the owner and admins."""
    auth.require_person(sess)
    _approvals_manager(sess)
    return {"tasks": tasks_store.review_queue(auth.person_of(sess))}


@app.post("/api/tasks/{task_id}/review")
def post_task_review(task_id: str, body: TaskReview, sess: dict = Depends(_needs("tasks"))):
    auth.require_person(sess)
    _approvals_manager(sess)
    _tasks_writable()
    task = tasks_store.get(task_id)
    if task is None or task.get("source_owner") != auth.person_of(sess):
        raise HTTPException(status_code=404, detail="No such task.")
    try:
        return {"ok": True, "task": _present_task(
            tasks_store.review(task_id, body.decision, by=auth.person_of(sess)), sess)}
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such task.")
    except tasks_store.TaskError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/tasks/{task_id}/archive")
def archive_task(task_id: str, sess: dict = Depends(_needs("tasks"))):
    _may_manage_task(sess)
    _tasks_writable()
    _task_or_404(task_id, sess)
    try:
        return {"ok": True, "task": _present_task(tasks_store.set_archived(
            task_id, True, by=auth.person_of(sess)), sess)}
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such task.")


# DELETE IS SOFT AND NARROWER THAN ARCHIVE. Archive keeps a task findable, so
# anyone who may edit the board may archive. Delete hides it from every list,
# so the owner and admins may delete any task they can see, and a member only
# a task they added themselves. Restore follows the same line: a member gets
# back only what they deleted.

def _task_manager(sess: dict) -> bool:
    return auth.role_of(sess) in ("owner", "admin")


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str, sess: dict = Depends(_needs("tasks"))):
    auth.require_person(sess)
    _tasks_writable()
    task = _task_or_404(task_id, sess)
    if not _task_manager(sess) and task.get("created_by") != auth.person_of(sess):
        threads_mod.bump_counter("tasks_delete_refused")
        raise HTTPException(status_code=403,
                            detail="Only the owner, an admin, or the person who added it can delete a task.")
    try:
        return {"ok": True, "task": _present_task(tasks_store.soft_delete(
            task_id, by=auth.person_of(sess)), sess)}
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such task.")


@app.get("/api/tasks/deleted")
def get_deleted_tasks(sess: dict = Depends(_needs("tasks"))):
    """Recently deleted: every deleted task the owner or an admin can see,
    or the ones a member deleted themselves."""
    auth.require_person(sess)
    me = auth.person_of(sess)
    rows = tasks_store.deleted_list(me, auth.role_of(sess), only_by=None if _task_manager(sess) else me)
    return {"tasks": [_present_task(r, sess) for r in rows]}


@app.post("/api/tasks/{task_id}/restore")
def restore_task(task_id: str, sess: dict = Depends(_needs("tasks"))):
    auth.require_person(sess)
    _tasks_writable()
    me = auth.person_of(sess)
    task = tasks_store.get(task_id, include_deleted=True)
    if task is None or not task.get("deleted_at") or not tasks_store.can_see(task, me, auth.role_of(sess)):
        raise HTTPException(status_code=404, detail="No such deleted task.")
    if not _task_manager(sess) and task.get("deleted_by") != me:
        threads_mod.bump_counter("tasks_restore_refused")
        raise HTTPException(status_code=403,
                            detail="Only the owner, an admin, or the person who deleted it can restore a task.")
    try:
        return {"ok": True, "task": _present_task(tasks_store.restore(task_id, by=me), sess)}
    except tasks_store.TaskNotFound:
        raise HTTPException(status_code=404, detail="No such deleted task.")
    except tasks_store.TaskError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/broker/tasks/open")
async def broker_open_tasks(request: Request):
    """Open tasks the person in this chat turn is allowed to see.

    Ask calls this instead of the unfiltered skill list. Titles only: a
    private source line is never part of the answer.
    """
    broker_mod._authorize(request)
    body = await broker_mod._json_body(request)
    entry = broker_mod._turn_person(body.get("ref"))
    if entry is None:
        return JSONResponse(status_code=403, content={"error": "no_turn", "detail": "No running chat turn."})
    person = entry["person_key"]
    role = entry.get("role") or "member"
    if tasks_src.source() != "store":
        return {"ok": True, "source": "legacy", "tasks": []}
    rows = tasks_store.open_for(person, role, limit=50)
    return {"ok": True, "source": "store", "tasks": [
        {"id": r["task_id"], "title": r["title"], "due": r.get("deadline") or "", "status": r["status"]}
        for r in rows
    ]}


# --------------------------------------------------------------- attachments


@app.post("/api/threads/{thread_id}/attachments", status_code=201)
async def post_attachment(
    thread_id: str,
    sess: dict = Depends(auth.current_session),
    file: UploadFile = File(...),
):
    auth.require_bodies(sess)
    thread = _reach_thread(thread_id, sess)
    if thread["archived"]:
        raise HTTPException(status_code=409, detail="That channel is archived.")

    # Read with a hard ceiling rather than trusting Content-Length, so a lying
    # header cannot make us buffer an unbounded body.
    data = await file.read(attachments_mod.MAX_UPLOAD_BYTES + 1)
    if len(data) > attachments_mod.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=(
                "That file is larger than the "
                f"{attachments_mod.human_size(attachments_mod.MAX_UPLOAD_BYTES)} limit."
            ),
        )

    try:
        record = attachments_mod.store(
            thread_id, file.filename or "file", file.content_type or "", data
        )
    except attachments_mod.AttachmentError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    return {"ok": True, "attachment": record}


@app.get("/api/attachments/{att_id}")
def get_attachment(att_id: str, sess: dict = Depends(auth.current_session)):
    """Authenticated only — these are the tenant's documents and photos."""
    rec = attachments_mod.get(att_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Attachment not found.")
    path = Path(rec["path"])
    if not path.is_file():
        raise HTTPException(status_code=410, detail="That file is no longer on disk.")
    return FileResponse(
        path,
        media_type=rec["mime"],
        filename=rec["filename"],
        headers={"Cache-Control": "private, max-age=3600"},
    )


@app.get("/api/threads/{thread_id}/attachments")
def list_thread_attachments(thread_id: str, sess: dict = Depends(auth.current_session)):
    auth.require_bodies(sess)
    _reach_thread(thread_id, sess)
    items = attachments_mod.thread_attachments(thread_id)
    return {"thread_id": thread_id, "attachments": items, "count": len(items)}


@app.post("/api/transcribe")
async def post_transcribe(
    sess: dict = Depends(auth.current_session),
    audio: UploadFile = File(...),
):
    """Push-to-talk: audio in, text out. The audio is NOT retained (app/transcribe.py)."""
    data = await audio.read(transcribe_mod.MAX_UPLOAD_BYTES + 1)
    if len(data) > transcribe_mod.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="That recording is too large.")
    try:
        # Blocking CPU work: hand it to the threadpool so the event loop keeps
        # serving the feed and any in-flight chat stream while whisper decodes.
        result = await run_in_threadpool(
            transcribe_mod.transcribe_bytes, data, audio.content_type or ""
        )
    except transcribe_mod.TranscribeError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Transcription failed: {type(exc).__name__}",
        )
    return {"ok": True, **result}


# ------------------------------------------------------------------ counters

# Allowlisted so a client cannot invent unbounded counter names and grow the
# table. Voice playback is client-side (browser SpeechSynthesis), so these are
# the only signal available for the "fund local Kokoro?" decision.
COUNTERS = {"tts_toggle_on", "tts_utterance", "ptt_utterance"}


@app.post("/api/counters/{name}")
def post_counter(name: str, sess: dict = Depends(auth.current_session)):
    """Bump a usage counter. Deliberately NOT an activity-feed event — the feed
    is the customer's record of what Jarvis did, not a telemetry channel."""
    if name not in COUNTERS:
        raise HTTPException(status_code=422, detail="Unknown counter.")
    return {"ok": True, "name": name, "value": threads_mod.bump_counter(name)}


@app.get("/api/counters")
def get_counters(sess: dict = Depends(auth.current_session)):
    return {"counters": threads_mod.all_counters()}


# ── operator fixture injection ────────────────────────────────────────────────
# The tester's way to make an inbound email happen on a tenant with no poller.
# Operator session only (a person — even the owner — is refused: this is a
# support tool, not a feature), whitelist only (enumerated at start, never a
# path), and every call is journalled. See app/inject.py.
def _require_operator(sess: dict) -> None:
    if not auth.is_operator(sess):
        raise HTTPException(status_code=403,
                            detail="Only an operator session can inject test input.")


@app.get("/api/operator/inject")
def get_inject_whitelist(sess: dict = Depends(auth.current_session)):
    _require_operator(sess)
    from . import inject as inject_mod
    return {"kinds": sorted(inject_mod.KINDS), "fixtures": inject_mod.WHITELIST,
            "boundary_active": inject_mod.boundary_active()}


@app.post("/api/operator/inject")
async def post_inject(request: Request, sess: dict = Depends(auth.current_session)):
    _require_operator(sess)
    from . import inject as inject_mod
    # Parsed by hand, not a model: the contract is exactly two string fields
    # and the spec wants 400 (not 422) for anything else.
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Body must be JSON: {\"kind\", \"fixture\"}.")
    if not isinstance(body, dict) or set(body) != {"kind", "fixture"} \
            or not isinstance(body.get("kind"), str) or not isinstance(body.get("fixture"), str):
        raise HTTPException(status_code=400,
                            detail="Body must be exactly {\"kind\": \"showing|meeting|reply\", "
                                   "\"fixture\": \"<whitelisted name>\"}.")
    try:
        inject_mod.resolve(body["kind"], body["fixture"])  # 400 before any work
        result = await run_in_threadpool(
            inject_mod.run, body["kind"], body["fixture"],
            by=f"operator:{auth.operator_of(sess) or 'operator'}", origin="api")
    except inject_mod.InjectError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    return result


@app.get("/api/operator/outbox")
def get_operator_outbox(request: Request, sess: dict = Depends(auth.current_session)):
    """The capture outbox, read-only: what the boundary caught instead of
    sending. Operator only — it holds full message bodies addressed to
    fixture people, and it is a support surface, not a feature. `limit`
    1..200 (default 20), newest last, exactly as the file has them."""
    _require_operator(sess)
    raw = request.query_params.get("limit", "20")
    try:
        limit = int(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="limit must be an integer between 1 and 200.")
    if not 1 <= limit <= 200:
        raise HTTPException(status_code=400, detail="limit must be an integer between 1 and 200.")
    import sys as _sys
    p = str(config.SHARED)
    if p not in _sys.path:
        _sys.path.insert(0, p)
    import outbound_boundary  # noqa: WPS433
    rows = outbound_boundary.read_outbox(limit)
    keep = ("ts", "to", "cc", "subject", "body")
    return {"rows": [{k: r.get(k) for k in keep} for r in rows],
            "count": len(rows), "limit": limit, "active": outbound_boundary.active()}


@app.get("/api/health/summary")
def get_health_summary(sess: dict = Depends(auth.current_session)):
    """The every-two-months instrument: current-period counters, 7/30-day
    trends, response-latency and deadline samples, sweep failures. Aggregates
    only — no addresses, no names, no task titles. Owner, admin and the
    operator read it; a member does not: it describes the whole team's work."""
    if not (auth.sees_everything(sess) or auth.is_operator(sess)):
        raise HTTPException(status_code=403, detail="Only the owner or an admin can see usage numbers.")
    from . import metrics
    return metrics.summary()


@app.get("/api/health")
def get_health(sess: dict = Depends(auth.current_session)):
    report = health.run_all()
    # Usage counters ride along with health so the resize decision has a single
    # place to look. They are informational and never affect the status.
    try:
        report["counters"] = threads_mod.all_counters()
    except Exception:
        pass
    # Connection *status* only — never the cipher or refresh token.
    try:
        report["google_connection"] = google_conn_mod.status_public()
        report["person_google_connections"] = google_conn_mod.person_count()
    except Exception:
        logging.getLogger("app.health").warning("health: google connection status unavailable", exc_info=True)
    report["switches"] = {k: ("on" if v else "off") for k, v in switches_mod.state().items()}
    report["sentinel_mode"] = broker_mod.sentinel_mode()
    if switches_mod.on("sentinel"):
        from app import platform_store  # noqa: PLC0415
        try:
            report["model_usage"] = [{**r, "day": r["day"].isoformat()} for r in platform_store.usage_by_day(7)]
        except platform_db.Unavailable as exc:
            report["model_usage_error"] = str(exc)
    # A failing subsystem is reported with 503 so monitoring does not have to
    # parse the body to notice, while the body still carries the full detail.
    code = 503 if report["status"] == "fail" else 200
    return JSONResponse(status_code=code, content=report)


# --------------------------------------------------------------------------
# Static SPA
#
# Registered LAST so every /api route above wins the match. The frontend is
# served from this same origin on purpose: the app has no CORS middleware and
# the session cookie is httponly + samesite=lax, so a separately-hosted
# frontend could not authenticate at all.
# --------------------------------------------------------------------------

# Long-lived only for content-hashed build output; everything else must be
# revalidated or a stale index.html would pin clients to an old bundle.
_IMMUTABLE = "public, max-age=31536000, immutable"
_NO_CACHE = "no-cache"


def _index_response() -> Response:
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        # The API is up but the bundle was never built. Say so plainly rather
        # than serving a 404 that looks like a routing bug.
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Frontend not built. Run `npm run build` in frontend/.",
            },
        )
    return FileResponse(index, headers={"Cache-Control": _NO_CACHE})


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str) -> Response:
    # Unknown /api/* stays a JSON 404 — it must never fall through to the SPA,
    # or a typo'd endpoint would return an HTML page with status 200.
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not found.")

    if full_path:
        candidate = (STATIC_DIR / full_path).resolve()
        try:
            # Refuse anything that escapes the static root.
            candidate.relative_to(STATIC_DIR.resolve())
        except ValueError:
            raise HTTPException(status_code=404, detail="Not found.")

        if candidate.is_file():
            cache = _IMMUTABLE if full_path.startswith("assets/") else _NO_CACHE
            return FileResponse(candidate, headers={"Cache-Control": cache})

    # Any other path is a client-side route: hand back the shell.
    return _index_response()


def main() -> None:
    import uvicorn
    # Fail loudly at boot rather than 500ing on the first login.
    config.require("APP_PASSPHRASE")
    config.require("APP_SESSION_SECRET")
    # Create the schema and seed the direct thread before serving, so the very
    # first request cannot race two workers into initialising it.
    threads_mod.init()
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="info",
                log_config=_uvicorn_log_config(),
                proxy_headers=True, forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    main()
