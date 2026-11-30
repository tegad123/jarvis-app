"""A fresh Google sign-in as proof, before a sign-in is closed or a team deleted.

WHAT IT IS FOR
    Closing a sign-in and deleting a team used to ask for the person's PIN:
    proof that whoever holds the session is the person, and not someone with
    an unlocked phone. There is no PIN now. The proof is a sign-in done at
    that moment, with Apple (apple_signin.proves) or with Google (this file).

THE ROUND TRIP
    1. POST /api/account/confirm/google, signed in as a person, names what is
       being confirmed. The answer is a start address holding a ticket: signed,
       good for TICKET_SECONDS, spent on first use.
    2. The client opens that address in a browser sheet. GET /app/confirm
       spends the ticket and sends the browser to Google, asking for the
       account's own address and for the time of the Google sign-in.
    3. Google answers /oauth/callback (google_oauth._callback_reauth), which
       calls check_and_mint here. It refuses a Google account that is not the
       person's own, and a Google sign-in older than MAX_AGE_SECONDS. Then it
       makes a proof: random, kept only as a hash, good for PROOF_SECONDS,
       tied to the person and to what is being confirmed.
    4. The client sends the proof with the deletion. spend() takes it once.

HOW RECENT THE SIGN-IN IS
    Google has no "sign in again" request. What it offers is the auth_time
    claim: when the person last signed in to Google in that browser. It is
    sent only when asked for and only when "Session age claims" is on for the
    OAuth app in the Google Auth Platform, which needs a published, verified
    app. So there are two cases, and neither is silent:

    - Google sent auth_time. It must be within MAX_AGE_SECONDS. A Google
      session left signed in is refused (google_reauth_stale).
    - Google sent none. The proof is marked undated. An undated proof closes a
      person's own sign-in, and deletes that person's own account, and each
      one is counted (google_reauth_undated_accepted) and logged. The phone
      opens that sheet with no Google cookies, so the person signs in from
      nothing. It never deletes a team: that is refused
      (google_reauth_undated_refused) and the owner confirms with Apple instead.

    The iPhone app opens the sheet as a private session, with no Google
    cookies, so the person signs in to Google from nothing. That is the
    client's half; the checks above are the server's.

WHAT A PROOF IS NOT
    Not a sign-in. It is stored in oauth_states, not app_handoffs, so
    /api/app/exchange has never heard of it, and a sign-in code is not a
    proof. It cannot be spent by anyone but the person it was made for, nor
    for anything but what it was made for, and a wrong try still spends it.
"""
import hashlib
import json
import logging
import secrets
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from . import accounts, auth, config

log = logging.getLogger("jarvis.reauth")

ACCOUNT_DELETION = "account-deletion"
SELF_DELETION = "self-deletion"
TEAM_DELETION = "team-deletion"
PURPOSES = (ACCOUNT_DELETION, SELF_DELETION, TEAM_DELETION)
# What an undated proof may confirm. Anything not listed needs auth_time.
# Closing a sign-in and deleting one's own account both run from the phone's
# private sheet, which signs in to Google from nothing. Deleting a team does
# not: an undated proof is refused for that.
UNDATED_ALLOWED = (ACCOUNT_DELETION, SELF_DELETION,)

TICKET_SECONDS = 120
PROOF_SECONDS = 300
MAX_AGE_SECONDS = int(config.get("APP_REAUTH_MAX_AGE_SECONDS", "300"))
CLOCK_SKEW_SECONDS = 60
TICKET_PURPOSE = "reauth_ticket"
PROOF_KIND = "reauth_proof"
_TICKET_SALT = "jarvis-reauth-ticket-v1"

MESSAGES = {
    "wrong_account": "That is not the Google account you sign in to Jarvis with. Nothing was changed.",
    "stale": "Google says you signed in a while ago. Sign in to Google again to confirm. Nothing was changed.",
    "undated": "Google did not say when you signed in, so it cannot confirm this. Confirm with your Apple Account "
               "instead: link it under Sign in with Apple in Settings first. Nothing was changed.",
    "account_off": "Your access to this account was turned off.",
    "failed": "Google did not confirm it was you. Nothing was changed. Try again.",
}

router = APIRouter()


def _bump(name: str) -> None:
    try:
        from . import threads  # noqa: PLC0415
        threads.bump_counter(name)
    except Exception:
        log.error("reauth: counter bump failed (%s)", name)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _ticket_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(config.require("APP_SESSION_SECRET"), salt=_TICKET_SALT)


def _redirects():
    from . import devices  # noqa: PLC0415
    return devices.redirects()


# ── tickets ───────────────────────────────────────────────────────────────────

def issue_ticket(person_key: str, purpose: str, redirect: str) -> str:
    jti = "rt_" + secrets.token_urlsafe(24)
    accounts.put_oauth_state(jti, TICKET_PURPOSE, int(time.time()) + TICKET_SECONDS)
    return _ticket_serializer().dumps({"jti": jti, "person": person_key, "for": purpose, "redirect": redirect})


def take_ticket(raw: str) -> Optional[Dict[str, str]]:
    """What a ticket says, once. None for anything forged, late or used."""
    try:
        data = _ticket_serializer().loads(raw or "", max_age=TICKET_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    if data.get("for") not in PURPOSES or data.get("redirect") not in _redirects():
        return None
    if not accounts.consume_oauth_state(str(data.get("jti") or ""), TICKET_PURPOSE):
        return None
    return data


# ── proofs ────────────────────────────────────────────────────────────────────

def _proof_row(proof: str) -> str:
    return "rp_" + _hash(proof)


def check_and_mint(request: Request, person_key: str, purpose: str, google_email: str,
                   auth_time: Optional[Any], now: Optional[float] = None) -> Dict[str, Any]:
    """Google has answered. {"proof": …, "dated": bool} when this is the
    person's own Google account and the sign-in is recent enough for what is
    being confirmed; {"error": <key of MESSAGES>} otherwise."""
    now = time.time() if now is None else now
    acct = accounts.get(person_key)
    if not acct or acct.get("disabled"):
        _bump("google_reauth_account_off")
        return {"error": "account_off"}
    own = accounts.normalize_email(acct.get("email"))
    if not own or accounts.normalize_email(google_email) != own:
        auth.record_failure(request)
        _bump("google_reauth_wrong_account")
        log.warning("reauth: Google answered with an account that is not %s's own; refused", person_key)
        return {"error": "wrong_account"}
    dated = False
    if auth_time is not None:
        try:
            signed_in_at = float(auth_time)
        except (TypeError, ValueError):
            _bump("google_reauth_stale")
            log.warning("reauth: Google's auth_time was not a number; refused")
            return {"error": "stale"}
        age = now - signed_in_at
        if age > MAX_AGE_SECONDS or age < -CLOCK_SKEW_SECONDS:
            _bump("google_reauth_stale")
            log.warning("reauth: %s's Google sign-in is %ds old (limit %ds); refused",
                        person_key, int(age), MAX_AGE_SECONDS)
            return {"error": "stale"}
        dated = True
    elif purpose not in UNDATED_ALLOWED:
        _bump("google_reauth_undated_refused")
        log.warning("reauth: Google sent no auth_time; %s is not confirmed without it. Turn on "
                    "Session age claims for the OAuth app, or confirm with Apple", purpose)
        return {"error": "undated"}
    else:
        _bump("google_reauth_undated_accepted")
        log.warning("reauth: Google sent no auth_time for %s's %s; accepted on the round trip alone",
                    person_key, purpose)
    proof = secrets.token_urlsafe(32)
    conn = accounts._ensure()
    conn.execute("DELETE FROM oauth_states WHERE substr(nonce, 1, 3) IN ('rp_', 'rt_') AND expires_at < ?",
                 (int(time.time()) - 3600,))
    conn.commit()
    accounts.put_oauth_state(
        _proof_row(proof),
        json.dumps({"kind": PROOF_KIND, "for": purpose, "person": person_key, "dated": dated}, sort_keys=True),
        int(now) + PROOF_SECONDS)
    _bump("google_reauth_proved")
    return {"proof": proof, "dated": dated}


def spend(request: Request, person_key: str, purpose: str, proof: str) -> Dict[str, Any]:
    """Take a proof for this person and this purpose, once. 401 for anything
    else, and the proof is spent either way."""
    if purpose not in PURPOSES:
        raise ValueError(f"unknown purpose {purpose!r}")
    conn = accounts._ensure()
    name = _proof_row(proof or "")
    row = conn.execute("SELECT purpose, expires_at FROM oauth_states WHERE nonce = ?", (name,)).fetchone()
    cur = conn.execute("UPDATE oauth_states SET consumed_at = ? WHERE nonce = ? AND consumed_at IS NULL",
                       (accounts._now(), name))
    conn.commit()
    said: Dict[str, Any] = {}
    if row:
        try:
            said = json.loads(row["purpose"])
        except ValueError:
            said = {}
    ok = (bool(row) and cur.rowcount == 1 and row["expires_at"] >= int(time.time())
          and said.get("kind") == PROOF_KIND and said.get("for") == purpose
          and said.get("person") == person_key
          and (said.get("dated") is True or purpose in UNDATED_ALLOWED))
    if not ok:
        auth.record_failure(request)
        _bump("google_reauth_proof_refused")
        log.warning("reauth: a proof was refused for %s (%s)", person_key, purpose)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="That Google confirmation is not valid any more. Confirm again. Nothing was changed.")
    _bump("google_reauth_proof_spent")
    return {"by": "google", "sign_in_time_checked": said.get("dated") is True}


# ── routes ────────────────────────────────────────────────────────────────────

class ConfirmStartBody(BaseModel):
    purpose: str = Field(..., max_length=40)
    redirect: Optional[str] = Field(None, max_length=200)


@router.post("/api/account/confirm/google")
def post_confirm_start(body: ConfirmStartBody, request: Request, sess: dict = Depends(auth.current_session)):
    """Start a fresh Google sign-in for the signed-in person. Changes nothing."""
    from . import google_oauth  # noqa: PLC0415
    auth.require_person(sess)
    if auth.throttled(request):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Too many failed attempts. Try again shortly.")
    if body.purpose not in PURPOSES:
        raise HTTPException(
            status_code=422,
            detail="purpose must be account-deletion, self-deletion, or team-deletion.",
        )
    if body.purpose == TEAM_DELETION:
        auth.require_owner(sess)
    if body.purpose == SELF_DELETION and auth.role_of(sess) == "owner":
        from . import self_delete  # noqa: PLC0415
        raise HTTPException(status_code=403, detail=self_delete.OWNER_REFUSAL)
    if not google_oauth.offered():
        raise HTTPException(status_code=404, detail="This team does not sign in with Google. Confirm with Apple.")
    target = body.redirect or (_redirects()[0] if _redirects() else "")
    if target not in _redirects():
        raise HTTPException(status_code=422, detail="redirect is not the Jarvis app's address.")
    person = auth.person_of(sess)
    if not (accounts.get(person) or {}).get("email"):
        raise HTTPException(status_code=409,
                            detail="Your account has no Google sign-in address. Confirm with Apple.")
    ticket = issue_ticket(person, body.purpose, target)
    _bump("google_reauth_started")
    return {"start_url": f"{config.public_origin()}/app/confirm?{urlencode({'ticket': ticket})}",
            "expires_in": TICKET_SECONDS}


@router.get("/app/confirm", include_in_schema=False)
def app_confirm(request: Request, ticket: Optional[str] = Query(None)):
    from . import devices, google_oauth, tenant_delete  # noqa: PLC0415
    if tenant_delete.closed():
        return devices._page("This team was deleted. Sign-in is off.", 401)
    if auth.throttled(request):
        return devices._page("Too many failed attempts. Try again shortly.", 429)
    want = take_ticket(ticket or "")
    if not want:
        auth.record_failure(request)
        _bump("google_reauth_ticket_refused")
        return devices._page("This confirmation link is not valid any more. Start again from the Jarvis app.", 400)
    acct = accounts.get(want["person"])
    if not acct or acct.get("disabled") or not acct.get("email"):
        return answer(want["redirect"], {"error": "account_off"}, want["for"])
    return google_oauth.start_reauth(request, want["person"], want["for"], want["redirect"], acct["email"])


def answer(redirect: str, result: Dict[str, Any], purpose: str) -> RedirectResponse:
    """Back to the app: a proof, or one sentence saying why there is none."""
    if result.get("proof"):
        query = {"proof": result["proof"], "purpose": purpose, "dated": "1" if result.get("dated") else "0"}
    else:
        code = result.get("error") or "failed"
        query = {"confirm_error": code, "message": MESSAGES.get(code, MESSAGES["failed"]), "purpose": purpose}
    resp = RedirectResponse(f"{redirect}?{urlencode(query)}", status_code=302)
    resp.headers["Cache-Control"] = "no-store"
    return resp
