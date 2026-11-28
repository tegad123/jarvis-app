"""Sign in with Apple for the phone app.

The phone asks iOS for an Apple identity token and posts it here. This module
checks that token against Apple's published keys and decides which team
member it stands for. Nothing in the token is trusted before its signature is.

OFF UNLESS CONFIGURED. APP_APPLE_AUDIENCES lists the app bundle IDs whose
tokens this tenant accepts (com.34dev.jarvis). Unset, every route here
answers 404 and /api/auth/methods says apple: false.

WHO AN APPLE ACCOUNT IS. Jarvis is invite-only, so Apple never creates a
person. In order:

1. Apple's stable user id (`sub`) is already linked to a team member: that
   member.
2. Apple says the email is verified, it is the person's own address (not a
   Hide My Email relay address), and it is the sign-in email of exactly one
   enabled team member who has no Apple link yet: link, then sign in. This is
   the same trust Google sign-in already uses (accounts.get_by_email).
3. Otherwise refuse, in words that say what to do: sign in the usual way,
   then link Apple in Settings (POST /api/apple/link from a signed-in
   session, which works with a relay address too).

REPLAY. The phone first asks for a one-time nonce. iOS puts SHA-256(nonce) in
the token; the phone sends the nonce itself with the token. A token only
counts with its nonce, and the nonce is spent on first use.

REVOCATION. Apple expects an app to revoke its tokens when a person closes
their account. That needs a Sign in with Apple key (APP_APPLE_TEAM_ID,
APP_APPLE_KEY_ID, APP_APPLE_KEY_FILE). With it, the authorization code that
comes with a sign-in is traded for a refresh token, kept encrypted with the
tenant token key, and revoked when the link is removed or the sign-in is
closed. Without it, the link is still removed here, the miss is counted
(apple_revoke_skipped_unconfigured) and the answer says Apple was not told.

SCHEMA. One table, apple_identities, in the accounts database, created on
first use like app_devices. A tenant that never turns Apple sign-in on never
gets the table.
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from . import auth, config

log = logging.getLogger("jarvis.apple")

ISSUER = "https://appleid.apple.com"
KEYS_URL = ISSUER + "/auth/keys"
TOKEN_URL = ISSUER + "/auth/token"
REVOKE_URL = ISSUER + "/auth/revoke"
NONCE_PURPOSE = "apple_signin"
NONCE_SECONDS = 600
KEYS_TTL = 6 * 3600
KEYS_MIN_REFETCH = 60
LEEWAY = 60
MAX_TOKEN_BYTES = 8192
RELAY_DOMAIN = "privaterelay.appleid.com"
_BUNDLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{2,154}")
_TEAM_OR_KEY_ID = re.compile(r"[A-Z0-9]{10}")

NOT_ON_TEAM = ("This Apple Account is not on this team yet. Sign in the way you usually do, "
               "then link Apple in Settings.")
RELAY_HELP = ("Apple hid your email, so Jarvis cannot tell who you are. Sign in the way you "
              "usually do, then link Apple in Settings.")
REMOVE_ON_PHONE = ("Jarvis forgot this Apple Account. Apple was not told: to finish, open "
                   "Settings on your iPhone, tap your name, Sign in with Apple, Jarvis, "
                   "then Stop Using Apple Account.")

router = APIRouter()

_ready = False
_ready_lock = threading.Lock()
_keys_lock = threading.Lock()
_keys: Dict[str, Dict[str, Any]] = {}
_keys_at = 0.0


class AppleTokenError(Exception):
    """The identity token did not check out. `reason` is for the log and the
    counter, never for the caller."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class AppleUnavailable(Exception):
    """Apple's keys could not be read and none are cached."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        log.error("apple: counter bump failed (%s)", name)


def _emit(headline: str, detail: str, kind: str, person: str) -> None:
    from . import devices  # noqa: PLC0415
    devices._emit(headline, detail, kind, person)


# ── configuration ─────────────────────────────────────────────────────────────

def audiences() -> List[str]:
    """Bundle IDs whose tokens this tenant accepts. A value that is not a
    bundle ID is dropped loudly rather than widening who can sign in."""
    raw = config.get("APP_APPLE_AUDIENCES", "") or ""
    out = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if not _BUNDLE_ID.fullmatch(part):
            _bump("apple_audience_ignored")
            log.error("apple: APP_APPLE_AUDIENCES has an entry that is not a bundle ID; ignored")
            continue
        out.append(part)
    return out


def enabled() -> bool:
    return bool(audiences())


def _key_file() -> Optional[Path]:
    raw = (config.get("APP_APPLE_KEY_FILE", "") or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_file() else None


def revocation_configured() -> bool:
    """Everything needed to trade a code and revoke a token at Apple."""
    team = (config.get("APP_APPLE_TEAM_ID", "") or "").strip()
    key = (config.get("APP_APPLE_KEY_ID", "") or "").strip()
    return bool(_TEAM_OR_KEY_ID.fullmatch(team) and _TEAM_OR_KEY_ID.fullmatch(key)
                and _key_file() and config.google_token_key_list())


def _require_enabled() -> None:
    if not enabled():
        raise HTTPException(status_code=404, detail="Sign in with Apple is not set up for this team.")
    from . import tenant_delete  # noqa: PLC0415
    if tenant_delete.closed():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="This team was deleted. Sign-in is off.")


# ── the two doors to Apple ────────────────────────────────────────────────────

def _fetch_keys() -> Dict[str, Any]:
    """GET Apple's key set: {"keys": [{"kty","kid","use","alg","n","e"}, …]}."""
    req = urllib.request.Request(KEYS_URL, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_form(url: str, fields: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
    """POST a form to Apple. Returns (status, JSON body or {}). Apple answers
    a refused request with 400 and {"error": …}; a revoke answers 200 with an
    empty body."""
    req = urllib.request.Request(
        url, data=urllib.parse.urlencode(fields).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            code, raw = getattr(resp, "status", 200), resp.read()
    except urllib.error.HTTPError as exc:
        code, raw = exc.code, exc.read()
    try:
        body = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        body = {}
    return code, body if isinstance(body, dict) else {}


# ── identity token ────────────────────────────────────────────────────────────

def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _load_keys(force: bool = False) -> Dict[str, Dict[str, Any]]:
    """Apple's signing keys by kid. Cached; a failed refresh keeps the last
    good set and says so."""
    global _keys, _keys_at
    with _keys_lock:
        age = time.time() - _keys_at
        if _keys and not force and age < KEYS_TTL:
            return _keys
        if _keys and force and age < KEYS_MIN_REFETCH:
            return _keys
        try:
            data = _fetch_keys()
            fresh = {str(k["kid"]): k for k in (data.get("keys") or [])
                     if isinstance(k, dict) and k.get("kty") == "RSA" and k.get("kid")
                     and k.get("n") and k.get("e")}
            if not fresh:
                raise ValueError("no RSA keys in Apple's answer")
            _keys, _keys_at = fresh, time.time()
        except Exception as exc:
            _bump("apple_keys_fetch_failed")
            log.error("apple: could not read Apple's signing keys (%s)", type(exc).__name__)
            if not _keys:
                raise AppleUnavailable() from exc
            log.warning("apple: using the signing keys read earlier")
        return _keys


def _reset_key_cache() -> None:
    global _keys, _keys_at
    with _keys_lock:
        _keys, _keys_at = {}, 0.0


def _verify_rs256(key: Dict[str, Any], signing_input: bytes, signature: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature  # noqa: PLC0415
    from cryptography.hazmat.primitives import hashes  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: PLC0415
    numbers = rsa.RSAPublicNumbers(int.from_bytes(_b64(key["e"]), "big"), int.from_bytes(_b64(key["n"]), "big"))
    try:
        numbers.public_key().verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        return False
    return True


def nonce_digest(nonce: str) -> str:
    """What the phone hands iOS and Apple puts in the token."""
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


def issue_nonce() -> Dict[str, Any]:
    from . import accounts  # noqa: PLC0415
    nonce = secrets.token_urlsafe(32)
    conn = accounts._ensure()
    conn.execute("DELETE FROM oauth_states WHERE purpose = ? AND expires_at < ?",
                 (NONCE_PURPOSE, int(time.time()) - 3600))
    conn.commit()
    accounts.put_oauth_state(nonce, NONCE_PURPOSE, int(time.time()) + NONCE_SECONDS)
    return {"nonce": nonce, "expires_in": NONCE_SECONDS}


def verify_identity_token(token: str, nonce: str) -> Dict[str, Any]:
    """The claims of a genuine, current token made for this app and this
    nonce. Raises AppleTokenError otherwise. Spends the nonce."""
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_BYTES:
        raise AppleTokenError("shape")
    parts = token.split(".")
    if len(parts) != 3:
        raise AppleTokenError("shape")
    try:
        header = json.loads(_b64(parts[0]))
        claims = json.loads(_b64(parts[1]))
        signature = _b64(parts[2])
    except (ValueError, UnicodeDecodeError):
        raise AppleTokenError("shape")
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise AppleTokenError("shape")
    # One algorithm, named here. A token that picks its own ("none", HS256
    # with the public key as the secret) never reaches a verifier.
    if header.get("alg") != "RS256":
        raise AppleTokenError("alg")
    kid = str(header.get("kid") or "")
    key = _load_keys().get(kid)
    if key is None:
        key = _load_keys(force=True).get(kid)
    if key is None:
        raise AppleTokenError("kid")
    if not _verify_rs256(key, f"{parts[0]}.{parts[1]}".encode("ascii"), signature):
        raise AppleTokenError("signature")

    now = time.time()
    if claims.get("iss") != ISSUER:
        raise AppleTokenError("iss")
    if not isinstance(claims.get("aud"), str) or claims["aud"] not in audiences():
        raise AppleTokenError("aud")
    try:
        exp, iat = float(claims.get("exp")), float(claims.get("iat"))
    except (TypeError, ValueError):
        raise AppleTokenError("exp")
    if exp < now - LEEWAY:
        raise AppleTokenError("expired")
    if iat > now + LEEWAY:
        raise AppleTokenError("iat")
    if not isinstance(claims.get("sub"), str) or not claims["sub"] or len(claims["sub"]) > 200:
        raise AppleTokenError("sub")
    claimed = claims.get("nonce")
    if not nonce or not isinstance(claimed, str) or not hmac.compare_digest(claimed, nonce_digest(nonce)):
        raise AppleTokenError("nonce")
    from . import accounts  # noqa: PLC0415
    if not accounts.consume_oauth_state(nonce, NONCE_PURPOSE):
        raise AppleTokenError("nonce_spent")
    return claims


def _truthy(value: Any) -> bool:
    """Apple has sent these flags as a boolean and as the string "true"."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def verified_own_email(claims: Dict[str, Any]) -> Optional[str]:
    """The address Apple vouches for, when it is the person's own."""
    from . import accounts  # noqa: PLC0415
    if not _truthy(claims.get("email_verified")) or _truthy(claims.get("is_private_email")):
        return None
    addr = accounts.normalize_email(str(claims.get("email") or ""))
    if not addr or addr.endswith("@" + RELAY_DOMAIN):
        return None
    return addr


def _is_relay(claims: Dict[str, Any]) -> bool:
    return _truthy(claims.get("is_private_email")) or str(claims.get("email") or "").lower().endswith(
        "@" + RELAY_DOMAIN)


def _checked(request: Request, token: str, nonce: str) -> Dict[str, Any]:
    """verify_identity_token for a route: one refusal for every bad token."""
    try:
        return verify_identity_token(token, nonce)
    except AppleUnavailable:
        raise HTTPException(status_code=503, detail="Apple sign-in is not reachable right now. Try again shortly.")
    except AppleTokenError as exc:
        auth.record_failure(request)
        _bump("apple_token_refused")
        log.warning("apple: an identity token was refused (%s)", exc.reason)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Apple sign-in did not complete. Try again.")


# ── links ─────────────────────────────────────────────────────────────────────

def _db():
    global _ready
    from . import accounts  # noqa: PLC0415
    conn = accounts._ensure()
    if not _ready:
        with _ready_lock:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS apple_identities (
                    apple_sub TEXT PRIMARY KEY, person_key TEXT NOT NULL UNIQUE, email TEXT,
                    client_id TEXT NOT NULL, token_cipher BLOB, linked_at TEXT NOT NULL,
                    linked_how TEXT NOT NULL, last_login TEXT);
            """)
            _ready = True
    return conn


def _table_exists() -> bool:
    from . import accounts  # noqa: PLC0415
    return accounts._ensure().execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='apple_identities'").fetchone() is not None


def _fernet():
    from cryptography.fernet import Fernet, MultiFernet  # noqa: PLC0415
    keys = config.google_token_key_list()
    if not keys:
        raise RuntimeError("the tenant token key is not set")
    return MultiFernet([Fernet(k.encode("ascii")) for k in keys])


def _client_secret(client_id: str) -> str:
    """The short-lived ES256 token Apple takes as this app's secret."""
    from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature  # noqa: PLC0415
    key = serialization.load_pem_private_key(_key_file().read_bytes(), password=None)
    now = int(time.time())
    header = {"alg": "ES256", "kid": config.get("APP_APPLE_KEY_ID").strip()}
    payload = {"iss": config.get("APP_APPLE_TEAM_ID").strip(), "iat": now, "exp": now + 300,
               "aud": ISSUER, "sub": client_id}
    signing_input = (_b64e(json.dumps(header, separators=(",", ":")).encode()) + "." +
                     _b64e(json.dumps(payload, separators=(",", ":")).encode()))
    r, s = decode_dss_signature(key.sign(signing_input.encode("ascii"), ec.ECDSA(hashes.SHA256())))
    return signing_input + "." + _b64e(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def _refresh_token_for(code: Optional[str], client_id: str) -> Optional[bytes]:
    """Trade the authorization code for a refresh token and return it
    encrypted, or None. A miss means this link cannot be revoked at Apple
    later; each kind of miss has its own counter."""
    if not revocation_configured():
        _bump("apple_code_exchange_skipped_unconfigured")
        return None
    if not code:
        _bump("apple_code_missing")
        log.warning("apple: a sign-in came without an authorization code; it cannot be revoked at Apple later")
        return None
    try:
        code_status, body = _post_form(TOKEN_URL, {
            "client_id": client_id, "client_secret": _client_secret(client_id),
            "code": code, "grant_type": "authorization_code"})
        refresh = body.get("refresh_token")
        if code_status != 200 or not isinstance(refresh, str) or not refresh:
            raise RuntimeError(f"status {code_status}, error {body.get('error') or 'none'}")
        return _fernet().encrypt(refresh.encode("utf-8"))
    except Exception as exc:
        _bump("apple_code_exchange_failed")
        log.error("apple: the authorization code was not exchanged (%s)",
                  exc if isinstance(exc, RuntimeError) else type(exc).__name__)
        return None


def _revoke_at_apple(cipher: Optional[bytes], client_id: str, count: bool = True) -> bool:
    """True only when Apple answered 200 to the revoke. `count=False` logs
    without touching a counter, for after a team deletion: a row written then
    would read as a deletion that did not finish (tenant_delete.reconcile)."""
    def note(name: str) -> None:
        if count:
            _bump(name)

    if not cipher:
        note("apple_revoke_skipped_no_token" if revocation_configured() else "apple_revoke_skipped_unconfigured")
        log.warning("apple: a link was removed without a revoke at Apple (no stored token)")
        return False
    if not revocation_configured():
        note("apple_revoke_skipped_unconfigured")
        log.warning("apple: a link was removed without a revoke at Apple (no Apple key configured)")
        return False
    try:
        token = _fernet().decrypt(bytes(cipher)).decode("utf-8")
        code_status, body = _post_form(REVOKE_URL, {
            "client_id": client_id, "client_secret": _client_secret(client_id),
            "token": token, "token_type_hint": "refresh_token"})
        if code_status != 200:
            raise RuntimeError(f"status {code_status}, error {body.get('error') or 'none'}")
    except Exception as exc:
        note("apple_revoke_failed")
        log.error("apple: revoke at Apple failed (%s)", exc if isinstance(exc, RuntimeError) else type(exc).__name__)
        return False
    note("apple_revoked")
    return True


def link_of(person_key: str) -> Optional[Dict[str, Any]]:
    if not _table_exists():
        return None
    row = _db().execute("SELECT * FROM apple_identities WHERE person_key = ?", (person_key,)).fetchone()
    return dict(row) if row else None


def _person_of_sub(sub: str) -> Optional[str]:
    row = _db().execute("SELECT person_key FROM apple_identities WHERE apple_sub = ?", (sub,)).fetchone()
    return row["person_key"] if row else None


def _link(person_key: str, claims: Dict[str, Any], how: str, code: Optional[str]) -> None:
    cipher = _refresh_token_for(code, claims["aud"])
    conn = _db()
    conn.execute(
        "INSERT INTO apple_identities (apple_sub, person_key, email, client_id, token_cipher, linked_at, linked_how) "
        "VALUES (?,?,?,?,?,?,?)",
        (claims["sub"], person_key, str(claims.get("email") or "")[:320] or None, claims["aud"], cipher, _now(), how))
    conn.commit()
    _bump("apple_linked")
    log.info("apple: an Apple Account was linked (%s)", how)
    _emit("Apple sign-in linked", f"how: {how}", "apple.linked", person_key)


def resolve(request: Request, claims: Dict[str, Any], code: Optional[str]) -> str:
    """The team member these verified claims stand for. See the module docstring."""
    from . import accounts  # noqa: PLC0415
    person = _person_of_sub(claims["sub"])
    if person:
        return person
    addr = verified_own_email(claims)
    acct = accounts.get_by_email(addr) if addr else None
    if not acct or acct.get("disabled"):
        auth.record_failure(request)
        _bump("apple_signin_unknown")
        log.warning("apple: a verified Apple Account matched nobody on this team")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail=RELAY_HELP if _is_relay(claims) else NOT_ON_TEAM)
    if link_of(acct["person_key"]):
        # The address is theirs, but another Apple Account already signs in
        # as them. Do not let a second one in on the email alone.
        auth.record_failure(request)
        _bump("apple_signin_second_account_refused")
        log.warning("apple: a second Apple Account claimed a member who already has one linked; refused")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NOT_ON_TEAM)
    _link(acct["person_key"], claims, "verified email", code)
    return acct["person_key"]


def unlink(person_key: str) -> Dict[str, Any]:
    """Remove this person's link and revoke it at Apple when that is possible."""
    row = link_of(person_key)
    if not row:
        return {"linked": False, "removed": False, "revoked_at_apple": False}
    revoked = _revoke_at_apple(row.get("token_cipher"), row["client_id"])
    conn = _db()
    conn.execute("DELETE FROM apple_identities WHERE person_key = ?", (person_key,))
    conn.commit()
    _bump("apple_unlinked")
    _emit("Apple sign-in unlinked",
          "revoked at Apple" if revoked else "not revoked at Apple", "apple.unlinked", person_key)
    return {"linked": False, "removed": True, "revoked_at_apple": revoked,
            "detail": "Apple sign-in is unlinked." if revoked else REMOVE_ON_PHONE}


def forget_person(person_key: str) -> Dict[str, Any]:
    """For account closure. Never raises: closing the sign-in must not stop
    on Apple being down."""
    try:
        return unlink(person_key)
    except Exception as exc:
        _bump("apple_forget_failed")
        log.error("apple: could not remove a closed account's Apple link (%s)", type(exc).__name__)
        return {"linked": True, "removed": False, "revoked_at_apple": False}


def take_all_links() -> List[Dict[str, Any]]:
    """Every link's revocation material, read before a team deletion wipes the table."""
    if not _table_exists():
        return []
    return [dict(r) for r in _db().execute("SELECT person_key, client_id, token_cipher FROM apple_identities")]


def revoke_links_after_wipe(rows: List[Dict[str, Any]]) -> int:
    """Revoke each at Apple once a team deletion has wiped the stores.
    Returns how many were NOT revoked. Logs only; see _revoke_at_apple."""
    missed = 0
    for row in rows:
        try:
            if not _revoke_at_apple(row.get("token_cipher"), row["client_id"], count=False):
                missed += 1
        except Exception as exc:
            missed += 1
            log.error("apple: revoke after team deletion failed (%s)", type(exc).__name__)
    if rows:
        log.warning("apple: team deletion: %d of %d Apple links revoked at Apple", len(rows) - missed, len(rows))
    return missed


def proves(request: Request, person_key: str, token: str, nonce: str) -> bool:
    """A fresh Apple sign-in by the Apple Account linked to this person: what
    they re-authenticate with before closing their sign-in or deleting the
    team. The token carries a nonce this server issued and takes once, so a
    token from an earlier sign-in is refused."""
    if not enabled():
        return False
    claims = _checked(request, token, nonce)
    row = link_of(person_key)
    if not row or not hmac.compare_digest(row["apple_sub"], claims["sub"]):
        auth.record_failure(request)
        _bump("apple_proof_refused")
        return False
    return True


def status_for(person_key: str) -> Dict[str, Any]:
    row = link_of(person_key) if enabled() else None
    return {"enabled": enabled(), "linked": bool(row),
            "email": (row or {}).get("email"), "linked_at": (row or {}).get("linked_at"),
            "revocable": bool(row and row.get("token_cipher") and revocation_configured())}


# ── routes ────────────────────────────────────────────────────────────────────

class AppleProof(BaseModel):
    identity_token: str = Field(..., min_length=20, max_length=MAX_TOKEN_BYTES)
    nonce: str = Field(..., min_length=20, max_length=200)
    authorization_code: Optional[str] = Field(None, max_length=2048)


class AppleSignInBody(AppleProof):
    device_name: str = Field("Phone", min_length=1, max_length=80)
    platform: str = Field("ios", max_length=16)


@router.post("/api/app/apple/nonce")
def post_nonce(request: Request):
    from . import devices  # noqa: PLC0415
    _require_enabled()
    devices._throttle(request)
    return issue_nonce()


@router.post("/api/app/apple")
def post_apple_signin(body: AppleSignInBody, request: Request):
    from . import accounts, devices  # noqa: PLC0415
    _require_enabled()
    devices._throttle(request)
    info = devices._info(body)
    claims = _checked(request, body.identity_token, body.nonce)
    person = resolve(request, claims, body.authorization_code)
    acct = accounts.get(person)
    if not acct or acct.get("disabled"):
        auth.record_failure(request)
        _bump("apple_signin_account_off")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Your access to this account was turned off.")
    conn = _db()
    conn.execute("UPDATE apple_identities SET last_login = ? WHERE apple_sub = ?", (_now(), claims["sub"]))
    conn.commit()
    accounts.mark_login(person)
    _bump("apple_signed_in")
    return devices.create_device(person, info["name"], info["platform"], "Apple")


@router.get("/api/apple/link")
def get_link(sess: dict = Depends(auth.current_session)):
    auth.require_person(sess)
    return status_for(auth.person_of(sess))


@router.post("/api/apple/link")
def post_link(body: AppleProof, request: Request, sess: dict = Depends(auth.current_session)):
    """Link the Apple Account in this token to the signed-in person. The
    session is who they are; the token is which Apple Account. No email match
    is needed, so a Hide My Email address works here."""
    from . import devices  # noqa: PLC0415
    auth.require_person(sess)
    _require_enabled()
    devices._throttle(request)
    me = auth.person_of(sess)
    claims = _checked(request, body.identity_token, body.nonce)
    owner = _person_of_sub(claims["sub"])
    if owner == me:
        return status_for(me)
    if owner:
        _bump("apple_link_refused")
        raise HTTPException(status_code=409, detail="That Apple Account already signs in as someone else on this team.")
    if link_of(me):
        _bump("apple_link_refused")
        raise HTTPException(status_code=409, detail="Unlink your current Apple Account first.")
    _link(me, claims, "signed-in session", body.authorization_code)
    return status_for(me)


@router.delete("/api/apple/link")
def delete_link(sess: dict = Depends(auth.current_session)):
    auth.require_person(sess)
    result = unlink(auth.person_of(sess))
    if not result["removed"]:
        raise HTTPException(status_code=404, detail="No Apple Account is linked.")
    return {"ok": True, **result}
