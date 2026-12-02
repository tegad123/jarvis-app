#!/usr/bin/env python3
"""Sign a person in for a verify script, the way a person signs in: with Google.

There is no PIN. A script that needs a person's session takes the same round
trip a browser does, against the app's own mock of Google, which exists only
when the app runs with APP_GOOGLE_OAUTH_MOCK=1 (the verify sandbox and every
boxed test do). Nothing here can sign anyone in to a tenant that talks to the
real Google, and nothing here writes to a database: the sign-in address is
read from the accounts database read-only.

Three callers:

    google_signin(client, email)         httpx.Client or fastapi TestClient;
                                         the session cookie lands in the client
    phone_signin(client, email)          the phone's way in: /app/start, the
                                         one-time code, /api/app/exchange.
                                         Returns the tokens.
    google_confirm(client, email, …)     the fresh sign-in that confirms a
                                         deletion (app/reauth.py). Returns
                                         {"proof": …} or {"confirm_error": …}.
    curl_signin(base, jar, email)        for scripts that keep a curl cookie jar

    email_of(person_key)                 the address on that person's account

From a shell (the Playwright suites call this):

    python3 docs/signin_mock.py email dana
    python3 docs/signin_mock.py cookie http://127.0.0.1:8711 dana
"""
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlsplit

SANDBOX_ACCOUNTS_DB = "/tmp/claude-0/-root/tasks-sandbox/accounts.db"
COOKIE_NAME = os.environ.get("APP_COOKIE_NAME", "jarvis_session")
MAX_HOPS = 8


class SignInError(RuntimeError):
    pass


def accounts_db() -> str:
    return (os.environ.get("VERIFY_HTTP_ACCOUNTS_DB") or os.environ.get("JARVIS_ACCOUNTS_DB")
            or SANDBOX_ACCOUNTS_DB)


def email_of(person_key: str, db: Optional[str] = None) -> str:
    """The address this person signs in with Google by. Read-only."""
    path = db or accounts_db()
    if not os.path.exists(path):
        raise SignInError(f"no accounts database at {path} (set VERIFY_HTTP_ACCOUNTS_DB or JARVIS_ACCOUNTS_DB)")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT email, disabled FROM accounts WHERE person_key = ?", (person_key,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise SignInError(f"{person_key} has no account in {path}")
    if not row[0]:
        raise SignInError(f"{person_key} has no sign-in address in {path}; run accounts_cli set-email")
    return row[0]


def _local(url: str) -> str:
    """The path and query of an address on this app, whatever origin it names."""
    parts = urlsplit(url)
    return parts.path + (f"?{parts.query}" if parts.query else "")


def _is_app_scheme(url: str) -> bool:
    return urlsplit(url).scheme not in ("", "http", "https")


def _walk(client, path: str, headers: Optional[Dict[str, str]], add: Optional[Dict[str, str]] = None):
    """Follow redirects by hand. `add` is appended to the mock's consent
    address, where a real person would pick their Google account. Stops at
    the last answer, or at a redirect to the app's own scheme."""
    resp = None
    for _ in range(MAX_HOPS):
        resp = client.get(path, headers=headers or {}, follow_redirects=False)
        loc = resp.headers.get("location")
        if resp.status_code not in (301, 302, 303, 307) or not loc:
            return resp, None
        if _is_app_scheme(loc):
            return resp, loc
        path = _local(loc)
        if add and urlsplit(path).path == "/api/auth/google/mock/authorize":
            path += "&" + urlencode(add)
            add = None
    raise SignInError(f"sign-in did not settle after {MAX_HOPS} redirects (last: {resp.status_code if resp else '?'})")


def google_signin(client, email: str, headers: Optional[Dict[str, str]] = None):
    """Sign in on the web as whoever holds `email`. Returns the last response:
    the app's front page on success, /?signin=failed when nobody holds it."""
    resp, _ = _walk(client, "/api/auth/google/start", headers, {"email": email})
    return resp


def signed_in(client, headers: Optional[Dict[str, str]] = None) -> Optional[str]:
    r = client.get("/api/session", headers=headers or {})
    return r.json().get("person_key") if r.status_code == 200 else None


def _pkce() -> Tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def phone_code(client, email: str, headers: Optional[Dict[str, str]] = None,
               redirect: str = "jarvis://auth") -> Tuple[str, str]:
    """(code, verifier) from the phone's sign-in sheet. The client is the
    sheet's browser: it ends up holding a web session, as the sheet does."""
    verifier, challenge = _pkce()
    start = "/app/start?" + urlencode({"challenge": challenge, "redirect": redirect})
    resp, app_url = _walk(client, start, headers, {"email": email})
    if not app_url:
        raise SignInError(f"the sign-in sheet did not send a code (HTTP {resp.status_code})")
    code = (parse_qs(urlsplit(app_url).query).get("code") or [""])[0]
    if not code:
        raise SignInError("the sign-in sheet answered the app without a code")
    return code, verifier


def phone_signin(client, email: str, device_name: str = "Test iPhone", platform: str = "ios",
                 headers: Optional[Dict[str, str]] = None, phone=None) -> Dict[str, Any]:
    """Tokens for a phone. `client` plays the sign-in sheet; `phone` (default:
    the same client) makes the exchange."""
    code, verifier = phone_code(client, email, headers)
    r = (phone or client).post("/api/app/exchange", headers=headers or {},
                               json={"code": code, "verifier": verifier, "device_name": device_name,
                                     "platform": platform})
    if r.status_code != 200:
        raise SignInError(f"/api/app/exchange answered {r.status_code}")
    return r.json()


def google_confirm(client, email: str, purpose: str, auth_time: Any = None, sheet=None,
                   headers: Optional[Dict[str, str]] = None, auth: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The fresh Google sign-in that confirms a deletion.

    `client` holds the person's session (cookie, or pass `auth` headers with a
    bearer). `sheet` is the browser that goes to Google; by default a client
    of the same kind with no cookies, as the iPhone's private sheet has none.
    `email` is the Google account that answers. `auth_time` is what Google
    says about when that account signed in: None for now, an epoch for then,
    "none" for a Google app that does not send it.

    Returns the query the app would receive: {"proof", "purpose", "dated"} or
    {"confirm_error", "message", "purpose"}; {"status": n} when the start was
    refused before any browser opened.
    """
    r = client.post("/api/account/confirm/google", headers={**(headers or {}), **(auth or {})},
                    json={"purpose": purpose})
    if r.status_code != 200:
        return {"status": r.status_code, "detail": (r.json() or {}).get("detail") if r.content else None}
    add = {"email": email}
    if auth_time is not None:
        add["auth_time"] = str(auth_time)
    browser = sheet if sheet is not None else client
    saved = None
    if sheet is None:
        # One client, two roles: put the session aside so the sheet starts
        # with no cookies, then give it back.
        saved = list(client.cookies.jar)
        client.cookies.clear()
    try:
        resp, app_url = _walk(browser, _local(r.json()["start_url"]), headers, add)
    finally:
        if saved is not None:
            client.cookies.clear()
            for cookie in saved:
                client.cookies.jar.set_cookie(cookie)
    if not app_url:
        return {"status": resp.status_code}
    return {k: v[0] for k, v in parse_qs(urlsplit(app_url).query).items()}


# ── curl cookie jars ──────────────────────────────────────────────────────────

def _curl(args) -> Tuple[int, str]:
    with tempfile.NamedTemporaryFile("r", suffix=".hdr") as heads:
        out = subprocess.run(["curl", "-s", "-o", os.devnull, "-D", heads.name, "-w", "%{http_code}", *args],
                             capture_output=True, text=True, timeout=60)
        loc = ""
        for line in heads.read().splitlines():
            if line.lower().startswith("location:"):
                loc = line.split(":", 1)[1].strip()
    return int(out.stdout.strip() or 0), loc


def curl_signin(base: str, jar: str, email: str) -> bool:
    """Sign in with Google's mock using a curl cookie jar at `jar`. True when
    the app set a session."""
    base = base.rstrip("/")
    url, add = base + "/api/auth/google/start", {"email": email}
    for _ in range(MAX_HOPS):
        code, loc = _curl(["-b", jar, "-c", jar, url])
        if code not in (301, 302, 303, 307) or not loc:
            break
        url = base + _local(loc)
        if add and urlsplit(url).path == "/api/auth/google/mock/authorize":
            url += "&" + urlencode(add)
            add = None
    out = subprocess.run(["curl", "-s", "-b", jar, base + "/api/session"], capture_output=True, text=True, timeout=60)
    try:
        return bool(json.loads(out.stdout or "{}").get("person_key"))
    except ValueError:
        return False


def curl_signin_as(base: str, jar: str, person_key: str) -> bool:
    return curl_signin(base, jar, email_of(person_key))


def _cookie_value(base: str, person_key: str) -> str:
    import httpx  # noqa: PLC0415
    with httpx.Client(base_url=base.rstrip("/"), timeout=30) as client:
        google_signin(client, email_of(person_key))
        value = client.cookies.get(COOKIE_NAME)
    if not value:
        raise SignInError(f"{person_key} was not signed in at {base} (is APP_GOOGLE_OAUTH_MOCK on there?)")
    return value


def main(argv) -> int:
    try:
        if len(argv) == 2 and argv[0] == "email":
            print(email_of(argv[1]))
            return 0
        if len(argv) == 3 and argv[0] == "cookie":
            print(json.dumps({"name": COOKIE_NAME, "value": _cookie_value(argv[1], argv[2])}))
            return 0
    except SignInError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
