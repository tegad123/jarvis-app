"""Sessions: the signed cookie, the operator passphrase, and the role gates.

A person signs in with Google (app/google_oauth.py) or, on the phone, with an
Apple Account linked to them (app/apple_signin.py). Either ends in the same
signed, timestamped cookie (APP_SESSION_SECRET) or, on the phone, the tokens
in app/devices.py. There is no PIN.

The operator passphrase (APP_PASSPHRASE) is the one secret this module
checks. It opens a break-glass OPERATOR session that belongs to no person.
It is never stored in the cookie, so a captured cookie expires on its own and
cannot be replayed after APP_SESSION_SECRET rotates.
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
    """The operator passphrase is the only secret anyone types here. Refused
    from the public side when the tenant is Google-only; counted and logged
    when that happens."""
    if not (config.google_only_in_public() and from_public(request)):
        return True
    log.warning("sign-in: a passphrase attempt from the public side was refused (Google only)")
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


def _bump(name: str) -> None:
    try:
        from . import threads
        threads.bump_counter(name)
    except Exception:
        log.warning("login counter %s could not be bumped", name)


# --------------------------------------------------------------------- login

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


PIN_REMOVED = "PIN sign-in was removed. Sign in with Google or Apple."


def refuse_pin(where: str) -> None:
    """A request that still carries a PIN. Always 410, whatever the PIN is:
    nothing here can check one. Counted and logged so an old client or script
    that keeps trying shows up."""
    _bump("signin_pin_refused_removed")
    log.warning("sign-in: a PIN was sent to %s; PIN sign-in was removed", where)
    raise HTTPException(status_code=status.HTTP_410_GONE, detail=PIN_REMOVED)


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
      * when body access is genuinely needed, the route is THE OWNER SIGNING
        IN THEMSELVES, with Google or Apple, and showing the operator. Nobody
        on the host can mint a person's session: an account holds no secret
        to reset. The customer knows it happened because they did it.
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
