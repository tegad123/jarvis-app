"""Passphrase login and signed session cookies.

One shared passphrase (APP_PASSPHRASE) is exchanged for a signed, timestamped
cookie (APP_SESSION_SECRET). The passphrase itself is never stored in the
cookie — only an opaque session payload — so a captured cookie expires on its
own and cannot be replayed into a new session after APP_SESSION_SECRET rotates.

This is v1 auth for a single-operator app. Per-tenant user accounts land with
the customer app; the interface here (`current_session` as a FastAPI
dependency) does not change when they do.
"""

import hmac
import logging
import time
import uuid
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

from fastapi import Cookie, Header, HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from . import config

_SALT = "jarvis-app-session-v1"
log = logging.getLogger("jarvis.auth")


def _serializer() -> URLSafeTimedSerializer:
    # Resolved per call so a rotated APP_SESSION_SECRET takes effect on restart
    # without the value being captured at import time.
    return URLSafeTimedSerializer(config.require("APP_SESSION_SECRET"), salt=_SALT)


# ---------------------------------------------------------------- throttling

_failures: Dict[str, Deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    """Best-effort client identity for throttling.

    Behind cloudflared every request arrives from 127.0.0.1, so the forwarded
    header is the only thing with any discriminating power. It is spoofable —
    this is a rate limit, not an authorization decision, and the throttle is
    deliberately cheap to keep that distinction honest.
    """
    fwd = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def from_public(request: Request) -> bool:
    """Arrived through Cloudflare (which always sets cf-connecting-ip) or the
    front door (which always sets x-forwarded-for). The app listens on
    loopback only, so a request without either came from this host."""
    return bool(request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for"))


def secret_signin_allowed(request: Request) -> bool:
    """PIN and passphrase sign-in. Refused from the public side when the
    tenant is Google-only; counted and logged when that happens."""
    if not (config.google_only_in_public() and from_public(request)):
        return True
    log.warning("sign-in: a PIN or passphrase attempt from the public side was refused (Google only)")
    try:
        from . import threads as threads_mod  # noqa: PLC0415
        threads_mod.bump_counter("signin_secret_refused_public")
    except Exception:
        log.error("sign-in: counter bump failed (signin_secret_refused_public)")
    return False


def operator_signin_allowed(request: Request) -> bool:
    """The operator passphrase. Refused from the public side when the tenant
    keeps operator access to the host; counted and logged when that happens."""
    if not (config.operator_host_only() and from_public(request)):
        return True
    log.warning("sign-in: an operator passphrase attempt from the public side was refused (host only)")
    try:
        from . import threads as threads_mod  # noqa: PLC0415
        threads_mod.bump_counter("signin_operator_refused_public")
    except Exception:
        log.error("sign-in: counter bump failed (signin_operator_refused_public)")
    return False


def _prune(bucket: Deque[float], now: float) -> None:
    while bucket and now - bucket[0] > config.LOGIN_WINDOW_SECONDS:
        bucket.popleft()


def throttled(request: Request) -> bool:
    now = time.time()
    bucket = _failures[_client_ip(request)]
    _prune(bucket, now)
    return len(bucket) >= config.LOGIN_MAX_FAILURES


def record_failure(request: Request) -> None:
    now = time.time()
    bucket = _failures[_client_ip(request)]
    _prune(bucket, now)
    bucket.append(now)


def clear_failures(request: Request) -> None:
    _failures.pop(_client_ip(request), None)


# ------------------------------------------------------------ person lockout
#
# The per-IP throttle above is spoofable and resets as failures age out. This
# is the account-side guard: LOGIN_LOCK_FAILURES wrong PINs for one person key
# lock that key for LOGIN_LOCK_SECONDS, whoever is asking and from wherever,
# and a right PIN is refused until the lock lapses. Keys that do not exist lock
# the same way, so the lock never reveals which person keys are real. State is
# in this process's memory: an app restart clears every lock.

_LOCK_TABLE_MAX = 10_000
_pin_failures: Dict[str, Deque[float]] = defaultdict(deque)
_locked_until: Dict[str, float] = {}


def _lock_key(person_key: str) -> str:
    return (person_key or "").strip().lower()[:128]


def _bump(name: str) -> None:
    try:
        from . import threads
        threads.bump_counter(name)
    except Exception:
        log.warning("login counter %s could not be bumped", name)


def person_locked(person_key: str) -> float:
    """Seconds left on this person key's lock, 0 when it is not locked."""
    key = _lock_key(person_key)
    until = _locked_until.get(key, 0.0)
    left = until - time.time()
    if left > 0:
        _bump("login_refused_locked")
        log.warning("login refused: person key %r is locked for %ds more", key, int(left))
        return left
    if until:
        _locked_until.pop(key, None)
    return 0.0


def record_pin_failure(person_key: str) -> bool:
    """Count a wrong PIN; True when this failure locked the key."""
    key = _lock_key(person_key)
    now = time.time()
    if len(_pin_failures) >= _LOCK_TABLE_MAX and key not in _pin_failures:
        for k in [k for k, b in _pin_failures.items() if not b or now - b[-1] > config.LOGIN_LOCK_SECONDS]:
            _pin_failures.pop(k, None)
        if len(_pin_failures) >= _LOCK_TABLE_MAX:
            _pin_failures.pop(next(iter(_pin_failures)))
            log.warning("login lockout table full; dropped the oldest person key")
    bucket = _pin_failures[key]
    while bucket and now - bucket[0] > config.LOGIN_LOCK_SECONDS:
        bucket.popleft()
    bucket.append(now)
    _bump("login_pin_failed")
    log.warning("login failed: wrong PIN for person key %r (%d of %d)",
                key, len(bucket), config.LOGIN_LOCK_FAILURES)
    if len(bucket) >= config.LOGIN_LOCK_FAILURES:
        _locked_until[key] = now + config.LOGIN_LOCK_SECONDS
        _pin_failures.pop(key, None)
        _bump("login_locked")
        log.warning("login locked: person key %r after %d wrong PINs, for %ds",
                    key, config.LOGIN_LOCK_FAILURES, config.LOGIN_LOCK_SECONDS)
        return True
    return False


def lock_duration_text() -> str:
    s = config.LOGIN_LOCK_SECONDS
    return f"{s // 60} minutes" if s >= 120 else f"{s} seconds"


def clear_pin_failures(person_key: str) -> None:
    _pin_failures.pop(_lock_key(person_key), None)


# --------------------------------------------------------------------- login

def verify_pin(person_key: str, pin: str):
    """Per-person sign-in. Returns the account or None."""
    from . import accounts
    return accounts.verify(person_key, pin)


def operator_passphrases() -> Dict[str, str]:
    """label -> passphrase. APP_PASSPHRASE is the primary (label from
    APP_OPERATOR_LABEL, default "operator"); APP_OPERATOR_PASSPHRASES adds
    named ones as `label=passphrase;label=passphrase` — one per person doing
    support, so the journal and the feed can say WHICH operator acted. Every
    one is the same break-glass role; the label is attribution, not rank."""
    out = {config.get("APP_OPERATOR_LABEL", "operator") or "operator": config.require("APP_PASSPHRASE")}
    extra = config.get("APP_OPERATOR_PASSPHRASES", "") or ""
    for pair in extra.split(";"):
        pair = pair.strip()
        if "=" in pair:
            label, value = pair.split("=", 1)
            if label.strip() and value.strip():
                out[label.strip()] = value.strip()
    return out


def verify_passphrase(candidate: str):
    """The operator LABEL the candidate matches, or None. Constant-time per
    entry; every entry is compared so timing does not reveal which exists."""
    matched = None
    for label, expected in operator_passphrases().items():
        if hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8")):
            matched = label
    return matched


def issue_cookie(response: Response, person_key: str = None, role: str = None,
                 operator: str = None) -> dict:
    """Mint a session cookie.

    A session now carries WHO it is. `person_key` is the join to
    identity.people and to every record this product writes; `role` is what they
    may see. A session with person_key=None and role="operator" is the
    BREAK-GLASS path (the shared APP_PASSPHRASE) — deliberately distinguishable,
    so nothing downstream can mistake support access for the owner.
    """
    payload = {
        "sid": uuid.uuid4().hex,
        "iat": int(time.time()),
        "person_key": person_key,
        "role": role or ("operator" if person_key is None else "member"),
    }
    if operator:
        payload["operator"] = operator
    token = _serializer().dumps(payload)
    response.set_cookie(
        config.COOKIE_NAME,
        token,
        max_age=config.SESSION_MAX_AGE,
        httponly=True,
        secure=config.COOKIE_SECURE,
        samesite="lax",
        path="/",
    )
    return payload


def clear_cookie(response: Response) -> None:
    response.delete_cookie(config.COOKIE_NAME, path="/")


def pin_signin(request: Request, person_key: str, pin: str) -> dict:
    """The PIN check shared by the web login and the phone app. Returns the
    account; raises 429 for a lock and 401 for anything else, with one message
    for "no such person", "wrong PIN" and "disabled" so the answer never says
    which person keys are real. The caller has already checked the per-IP
    throttle and secret_signin_allowed."""
    if person_locked(person_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many wrong PINs. Sign-in is locked for {lock_duration_text()}.",
        )
    acct = verify_pin(person_key, pin or "")
    if not acct:
        record_failure(request)
        if record_pin_failure(person_key):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many wrong PINs. Sign-in is locked for {lock_duration_text()}.",
            )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="That PIN is not right.")
    clear_failures(request)
    clear_pin_failures(person_key)
    return acct


# ---------------------------------------------------------------- dependency

def current_session(
    jarvis_session: Optional[str] = Cookie(default=None, alias=config.COOKIE_NAME),
    authorization: Optional[str] = Header(default=None),
) -> dict:
    """FastAPI dependency. Raises 401 unless a valid, unexpired cookie or a
    phone app token is present. Both end in the same _live() check, so a role
    change or a removal applies to the web and the phone on the next request.

    Only a bearer that carries the app-token prefix is read here. The gateway's
    API_SERVER_KEY bearer and anything else fall through to the cookie.

    A closed team refuses both, before the cookie or the token is trusted."""
    from . import devices  # noqa: PLC0415
    from . import tenant_delete  # noqa: PLC0415
    if tenant_delete.closed():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="This team was deleted. Sign-in is off.")
    token = devices.bearer_token(authorization)
    if token:
        return _live(devices.session_from_access(token))
    if not jarvis_session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
            headers={"WWW-Authenticate": "Cookie"},
        )
    try:
        sess = _serializer().loads(jarvis_session, max_age=config.SESSION_MAX_AGE)
    except SignatureExpired:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Session expired.")
    except BadSignature:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Invalid session.")
    return _live(sess)


def _live(sess: dict) -> dict:
    """The cookie says who; the accounts table says what they are NOW. A
    role change or a removal from the team applies on the next request, not
    when the cookie runs out."""
    person = sess.get("person_key")
    if not person:
        return sess
    from . import accounts  # noqa: PLC0415
    try:
        acct = accounts.get(person)
    except Exception as exc:
        _bump("session_accounts_unreadable")
        log.error("session: accounts store unreadable (%s); refusing rather than trusting the cookie's role", exc)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Sign-in is unavailable for a moment. Try again.")
    if not acct or acct.get("disabled"):
        _bump("session_refused_disabled")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Your access to this account was turned off.")
    if acct["role"] != sess.get("role"):
        _bump("session_role_refreshed")
        sess = {**sess, "role": acct["role"]}
    return sess


# ── role gates ────────────────────────────────────────────────────────────────
#
# THE API ENFORCES; THE UI ONLY REFLECTS. A hidden button is a courtesy, not a
# control — every one of these is checked server-side so a crafted request is
# refused with 403 rather than quietly served.

def role_of(sess: dict) -> str:
    return (sess or {}).get("role") or "member"


def person_of(sess: dict):
    return (sess or {}).get("person_key")


def operator_of(sess: dict):
    """Which operator credential signed in ("operator", "bao", …), or None
    for a person session."""
    return sess.get("operator") if is_operator(sess) else None


def is_operator(sess: dict) -> bool:
    """Break-glass session: full READ access for support, not an owner."""
    return role_of(sess) == "operator"


def sees_everything(sess: dict) -> bool:
    """Owner, admin, and break-glass operator reach every channel.

    REACH IS NOT READ. For the operator this grants STRUCTURE only — see
    require_bodies() immediately below, which is what stops the same session
    from opening the messages.
    """
    return role_of(sess) in ("owner", "admin", "operator")


def require_bodies(sess: dict) -> dict:
    """Message CONTENT. Everything except the break-glass operator.

    STRUCTURE, NOT BODIES. An operator session lists channels, sees who is in
    them, reads metadata and the activity feed — and gets 403 on the messages
    themselves.

    Three reasons this line is drawn here:

      * break-glass is the WEAKEST credential in the system. It is one shared
        passphrase, it belongs to no person, and it is the one an operator is
        most likely to have typed into a support ticket. The thing it unlocks
        should be correspondingly small.
      * support needs are STRUCTURAL. "Is the channel there, is she in it, did
        the event fire" is answerable from structure. Almost nothing an
        operator legitimately debugs requires reading what the customer said.
      * when body access is genuinely needed, the route is an owner PIN reset
        WITH THE OWNER'S CONSENT — accounts_cli set-pin, then the owner signs
        in. That is auditable and the customer knows it happened. Quietly
        reading their conversations from a support session is not.
    """
    if is_operator(sess):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operator access sees channels and membership, not message "
                   "content. Reading messages needs the owner to sign in.",
        )
    return sess


def require_owner(sess: dict) -> dict:
    """Owner-only surfaces: approvals, settings, ground rules, billing.

    The break-glass operator is NOT an owner. It can read the tenant's world for
    support; it must not approve an outbound email on their behalf.
    """
    if role_of(sess) != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the account owner can do that.",
        )
    return sess


def require_person(sess: dict) -> dict:
    """ACTING ON TENANT DATA. Any role, but it must be a PERSON.

    The gate is on identity, not seniority: owner, admin and member may all
    create and edit leads, and the break-glass operator may not — because it is
    not anybody. A lead edit is a claim about the tenant's business ("this one
    went cold"), and a claim needs someone to have made it. `decided_by`,
    `created_by` and `owner_person` all want a real key; an operator has none,
    so the record would say a change happened and be unable to say who by.

    THE SAME LINE AS require_bodies, ONE STEP FURTHER. That one says an
    operator may not READ the tenant's conversations. This one says it may not
    ACT on their data either: break-glass observes, it does not participate.
    Support questions are answered by looking; anything that changes what the
    customer sees goes through someone who works there.

    Note this is deliberately NOT require_admin. A member editing their own
    lead is the normal case and the whole point of W1's app-native store —
    seniority is the wrong axis here, personhood is the right one.
    """
    if person_of(sess) is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operator access can look, not change. Sign in as yourself to edit leads.",
        )
    return sess


def require_task_admin(sess: dict) -> dict:
    """Admin or owner: EDITING, ASSIGNING and ARCHIVING a task.

    A separate gate from require_admin because the sentence has to name the
    thing being refused — "manage members" is not what happened when someone
    tried to reassign a task, and an error that describes the wrong action is
    how a member concludes the app is broken rather than that they lack a
    permission.

    THIS IS THE SECOND GATE, NEVER THE FIRST. Every task write calls
    require_person first, so a break-glass operator is refused for not being
    anybody before seniority is ever consulted. The order matters: an operator
    told "only an admin can do that" would reasonably go and get an admin's
    credentials, and the answer would still be no.

    Note what is NOT here: changing a task's STATUS. Marking your own work done
    is the normal case for a member, and gating it on seniority would make the
    shared list a list you can read and not use. See main._may_change_status.
    """
    if role_of(sess) not in ("owner", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin or the owner can edit, assign or archive tasks.",
        )
    return sess


def require_admin(sess: dict) -> dict:
    """Admin or owner: channel and member management."""
    if role_of(sess) not in ("owner", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin or the owner can manage members.",
        )
    return sess


def require_feature(sess: dict, feature: str) -> dict:
    """A feature an admin can switch off per person (Settings → Team).

    The break-glass operator is nobody, so it has no switches; the gates it
    does have (require_bodies, require_person) still apply where they did."""
    person = person_of(sess)
    if person is None:
        return sess
    from . import accounts  # noqa: PLC0415
    if not accounts.feature_on(person, feature):
        _bump(f"feature_refused_{feature}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{accounts.FEATURE_LABELS[feature]} is switched off for you. Ask an admin to turn it on.",
        )
    return sess
