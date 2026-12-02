#!/usr/bin/env python3
"""Connecting your own Google from the phone app, where the browser has no session.

The iOS app opens the bare address /api/google/connect/start in the system
browser. That browser has no Yamin session and the app cannot add a token to
the address, so before this fix the page said {"detail":"Not authenticated."}.
Now a start with no session goes to Google with nobody bound, and the
callback connects the account whose sign-in address is the Gmail mailbox
Google returns: the same proof a Google sign-in takes.

Runs the real routes in a child process against temp SQLite files with the
app's Google mock OFF: the app builds its real request with the pinned
google-auth-oauthlib and an invented client file. Google is played at the
library's edge (token exchange, Gmail profile, revoke). Nothing leaves this
machine.

Checked, with row and counter deltas:
- the start: no cookie, no token -> 302 to accounts.google.com with this
  client_id, the app's redirect_uri, a state that is a fresh unused row, PKCE,
  offline access and "select_account consent"; the state cookie is set
- the callback: the member whose address the mailbox is gets connected, and
  only them; no session cookie is set; a success page, not JSON
- refused, nothing stored, the grant revoked at Google: a mailbox no account
  signs in with, a disabled account's mailbox; the page names no account
- the state: once only; useless in a browser that did not start it
- a partial grant stores nothing
- a signed-in web session still binds the connect to that person
- the agent's words: one "tap the button", no "someone with more access"

Canaries (each rewrites one line of app/google_oauth.py in the child and must
make its named check FAIL; --canaries runs them all):
  --canary-any-google  any Google mailbox is connected to someone
  --canary-disabled    a disabled account can still be connected

Usage: python3 docs/auth/verify_connect_by_google.py [--canary-… | --canaries]
       LT_PYTHONPATH=/path/to/site-packages when the interpreter lacks fastapi.
"""
import base64
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

APP_ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "verify_lead_tracker", APP_ROOT / "docs" / "leads" / "verify_lead_tracker.py")
vlt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vlt)

CLIENT_ID = "123456789-verify.apps.googleusercontent.com"

CANARIES = {
    "any-google": ("if not acct or acct.get(\"disabled\") or not acct.get(\"person_key\"):",
                   "if False:", "a mailbox no account signs in with is refused, stores nothing, and is revoked"),
    "disabled": ("if not acct or acct.get(\"disabled\") or not acct.get(\"person_key\"):",
                 "if not acct or not acct.get(\"person_key\"):",
                 "a disabled account's mailbox is refused and stores nothing"),
}

CHILD = r'''
import json, os, sys, types
from urllib.parse import parse_qs, urlencode, urlsplit
CANARY = os.environ.get("CG_CANARY", "")
if CANARY:
    old, new = json.loads(os.environ["CG_PATCH"])
    path = os.path.join(os.environ["APP_ROOT"], "app", "google_oauth.py")
    src = open(path).read()
    if src.count(old) != 1:
        print("RESULT " + json.dumps({"canary_missing": old}))
        sys.exit(0)
    import app
    mod = types.ModuleType("app.google_oauth")
    mod.__file__, mod.__package__ = path, "app"
    sys.modules["app.google_oauth"] = mod
    exec(compile(src.replace(old, new), path, "exec"), mod.__dict__)
    app.google_oauth = mod

from fastapi.testclient import TestClient
from google.oauth2 import id_token as gid
from google_auth_oauthlib import flow as gflow
from app import accounts, agent_status, config, google_connection, threads
import app.main as main
go = main.google_oauth
TC = lambda: TestClient(main.app, raise_server_exceptions=False)

CLIENT_ID = os.environ["CG_CLIENT_ID"]
PERSON = list(go.PERSON_SCOPES)

# Google, played at the library's edge. A code maps to what Google would answer.
GOOGLE, PROFILES, REVOKED = {}, {}, []

def _fetch_token(self, **kw):
    code = kw.get("code")
    if code not in GOOGLE:
        raise ValueError("Google does not know this code")
    self._played_code = code

def _credentials(self):
    rec = GOOGLE[self._played_code]
    if rec["kind"] == "login":
        return types.SimpleNamespace(id_token=self._played_code)
    return types.SimpleNamespace(token="access-" + self._played_code, refresh_token="refresh-" + self._played_code,
                                 scopes=rec["scopes"], expiry=None, id_token=None)

def _verify(raw, request, audience=None, **kw):
    return dict(GOOGLE[raw]["claims"])

def _profile(access_token):
    if access_token not in PROFILES:
        raise go.GmailProfileError("unknown access token")
    return PROFILES[access_token]

gflow.Flow.fetch_token = _fetch_token
gflow.Flow.credentials = property(_credentials)
gid.verify_oauth2_token = _verify
go._gmail_profile_email = _profile
go._revoke_at_google = lambda token: REVOKED.append(token)

for key, role in (("dana", "owner"), ("omar", "member"), ("maya", "member"), ("lena", "member")):
    accounts.add(key, role)
    accounts.set_email(key, f"{key}@example.com")
accounts.set_disabled("lena", True)

checks = []
def ck(name, cond, extra=None):
    checks.append([name, bool(cond), None if cond else extra])

def ctr(name):
    return int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)

def connected():
    out = {}
    for key in ("dana", "omar", "maya", "lena"):
        st = google_connection.person_status(key)
        if st.get("status") == "connected":
            out[key] = st.get("google_email")
    return out

def states():
    return accounts._ensure().execute(
        "SELECT nonce, purpose, consumed_at FROM oauth_states").fetchall()

def asked(url):
    return parse_qs(urlsplit(url or "").query, keep_blank_values=True)

def state_of(url):
    return (asked(url).get("state") or [""])[0]

def at_google(url):
    u = urlsplit(url or "")
    return u.scheme == "https" and u.netloc == "accounts.google.com"

_n = [0]
def answer(client, state, mailbox, scopes=None):
    """Google sends the browser back to the callback with a code for this mailbox."""
    _n[0] += 1
    code = f"code-{_n[0]}"
    GOOGLE[code] = {"kind": "connect", "scopes": scopes if scopes is not None else PERSON}
    PROFILES["access-" + code] = mailbox
    url = "/oauth/callback?" + urlencode({"code": code, "state": state})
    return client.get(url, follow_redirects=False), url

def bare_start():
    c = TC()
    r = c.get("/api/google/connect/start", follow_redirects=False)
    return c, r, r.headers.get("location") or ""

def session_cookie_set(r):
    return any(h.lower().startswith(config.COOKIE_NAME.lower() + "=") and "max-age=0" not in h.lower()
               for h in r.headers.get_list("set-cookie"))

# --- the start, with nothing
before_states = len(states())
c0 = ctr("google_connect_person_by_google_started")
c, r, loc = bare_start()
q = asked(loc)
state = (q.get("state") or [""])[0]
row = [s for s in states() if s[0] == state]
ck("no cookie, no token: the start answers 302 to accounts.google.com, not 401",
   r.status_code == 302 and at_google(loc), [r.status_code, loc[:80], r.text[:80]])
ck("it carries this tenant's client_id and the app's redirect_uri",
   q.get("client_id") == [CLIENT_ID] and q.get("redirect_uri") == ["http://testserver/oauth/callback"],
   [q.get("client_id"), q.get("redirect_uri")])
ck("its state is a fresh, unused personal-connect row (+1 row)",
   len(row) == 1 and row[0][1] == "connect_person" and row[0][2] is None and len(states()) == before_states + 1,
   [row, len(states()) - before_states])
ck("it keeps the account chooser, offline access and PKCE",
   q.get("prompt") == ["select_account consent"] and q.get("access_type") == ["offline"]
   and q.get("code_challenge_method") == ["S256"] and bool(q.get("code_challenge")),
   [q.get("prompt"), q.get("access_type"), q.get("code_challenge_method")])
ck("it asks for the personal scopes, not the assistant mailbox's",
   set((q.get("scope") or [""])[0].split()) == set(PERSON), q.get("scope"))
ck("the browser gets the signed state cookie, and the start is counted (+1)",
   config.OAUTH_STATE_COOKIE in c.cookies and ctr("google_connect_person_by_google_started") == c0 + 1,
   [list(c.cookies.keys()), ctr("google_connect_person_by_google_started") - c0])

# --- the callback: omar's own mailbox
k0 = ctr("google_connect_person_by_google_connected")
before = connected()
r, replay = answer(c, state, "Omar@Example.com")
after = connected()
ck("omar's own mailbox comes back: omar is connected, nobody else moves",
   before == {} and after == {"omar": "Omar@Example.com"}, [before, after])
ck("the browser gets a 'Google is connected' page and no session cookie",
   r.status_code == 200 and "Google is connected" in r.text and not session_cookie_set(r),
   [r.status_code, r.text[:80], r.headers.get_list("set-cookie")])
ck("the connection is counted (+1) and the state is spent",
   ctr("google_connect_person_by_google_connected") == k0 + 1 and [s for s in states() if s[0] == state][0][2],
   ctr("google_connect_person_by_google_connected") - k0)

# --- the state works once
r2 = c.get(replay, follow_redirects=False)
ck("the same callback again is refused and changes nothing",
   r2.status_code in (400, 401) and connected() == after, [r2.status_code, connected()])

# --- a browser that did not start it
c2, r, loc = bare_start()
st2 = state_of(loc)
other = TC()
r3, _ = answer(other, st2, "maya@example.com")
ck("a state is useless in a browser that did not start it (no state cookie): refused, nothing stored",
   r3.status_code == 400 and "maya" not in connected(), [r3.status_code, connected()])

# --- a stranger's mailbox
c3, r, loc = bare_start()
f0, rv0 = ctr("google_connect_person_by_google_refused"), len(REVOKED)
before = connected()
r4, _ = answer(c3, state_of(loc), "stranger@example.net")
ck("a mailbox no account signs in with is refused, stores nothing, and is revoked",
   r4.status_code == 403 and connected() == before and len(REVOKED) == rv0 + 1
   and ctr("google_connect_person_by_google_refused") == f0 + 1,
   [r4.status_code, connected(), len(REVOKED) - rv0])
ck("the refusal page names no account on this team",
   not any(f"{k}@example.com" in r4.text for k in ("dana", "omar", "maya", "lena")), r4.text[:200])

# --- a disabled account
c4, r, loc = bare_start()
before = connected()
r5, _ = answer(c4, state_of(loc), "lena@example.com")
ck("a disabled account's mailbox is refused and stores nothing",
   r5.status_code == 403 and connected() == before and "lena" not in connected(), [r5.status_code, connected()])

# --- a partial grant
c5, r, loc = bare_start()
before = connected()
r6, _ = answer(c5, state_of(loc), "maya@example.com", scopes=PERSON[:-1])
ck("a partial grant for a real account stores nothing", r6.status_code == 403 and connected() == before,
   [r6.status_code, connected()])

# --- the web, signed in: unchanged
web = TC()
r = web.get("/api/auth/google/start", follow_redirects=False)
lq = asked(r.headers.get("location"))
GOOGLE["login-1"] = {"kind": "login", "claims": {"email": "dana@example.com", "email_verified": True}}
web.get("/oauth/callback?" + urlencode({"code": "login-1", "state": (lq.get("state") or [""])[0]}), follow_redirects=False)
who = web.get("/api/session")
r = web.get("/api/google/connect/start", follow_redirects=False)
r7, _ = answer(web, state_of(r.headers.get("location")), "dana.personal@gmail.example")
ck("signed in on the web, dana's connect is still bound to dana's session (any mailbox, as before)",
   who.status_code == 200 and who.json().get("person_key") == "dana" and r7.status_code == 302
   and connected().get("dana") == "dana.personal@gmail.example",
   [who.status_code, r7.status_code, connected()])

# --- the agent's words
# dev34's member: Google not connected, and the team's permissions keep the
# calendar and email tools from them (the stub authz here allows everything,
# so the status is shaped by hand the way dev34's is).
st = agent_status.status("member", "maya")
gtools = ["calendar_upcoming", "add_calendar_event", "search_email", "draft_email"]
st.update(google="disconnected", needs_google=[], owner_only=["list_tasks"] + gtools,
          available=[n for n in st["available"] if n not in gtools + ["list_tasks"]])
member = agent_status.render(st, "Tega")
owner_st = dict(st, role="owner", needs_google=gtools, owner_only=[])
owner = agent_status.render(owner_st, "Dana")
soul = open(os.path.join(os.environ["APP_ROOT"], "scripts", "templates", "SOUL.md")).read()
ck("the barred line is there for dev34's member (presence)", "Not available to this person" in member, member[-500:])
ck("the status block never says 'someone with more access'",
   "more access" not in member and "more access" not in owner, member[-400:])
ck("it tells the agent to say 'tap it' once, in one sentence",
   member.count("to tap it") == 1 and "once, in one short sentence, to tap it" in member, member[:700])
ck("a member whose calendar and email are barred is not told connecting Google would unlock them",
   "or ask for something that needs it" not in member and "or ask for something that needs it" in owner,
   member[:700])
ck("the persona gives one 'tap the button' sentence and says not to repeat it",
   soul.count("Tap the button below") == 1 and "Never say it twice" in soul, None)

print("RESULT " + json.dumps({"checks": checks}))
'''


def run(canary: str = ""):
    with tempfile.TemporaryDirectory(prefix="verify-connect-by-google-") as tmp:
        box = pathlib.Path(tmp)
        shared = box / "skills" / "_shared"
        shared.mkdir(parents=True)
        for name, src in vlt.SHARED.items():
            (shared / name).write_text(src)
        (box / "hermes" / "state").mkdir(parents=True)
        team = {"people": {
            "dana": {"name": "Dana Owner", "display_name": "Dana", "roles": ["owner"]},
            "omar": {"name": "Omar Agent", "display_name": "Omar", "roles": ["member"]},
            "maya": {"name": "Maya Agent", "display_name": "Maya", "roles": ["member"]},
            "lena": {"name": "Lena Agent", "display_name": "Lena", "roles": ["member"]},
        }}
        (box / "identity.json").write_text(json.dumps(team))
        (box / "runtime.json").write_text(json.dumps(
            {"client": {"timezone": "America/Chicago", "slug": "lt"},
             "skills": {"leads": {"source": "store"}}}))
        # Invented. Google never sees it: nothing here leaves this machine.
        client = box / "google-client.json"
        client.write_text(json.dumps({"web": {
            "client_id": CLIENT_ID, "client_secret": "invented-for-this-test",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://testserver/oauth/callback"]}}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_", "CG_", "YAMIN_", "GOOGLE_"))}
        extra = os.environ.get("LT_PYTHONPATH", "")
        env.update({
            "APP_ROOT": str(APP_ROOT),
            "PYTHONPATH": os.pathsep.join(x for x in (extra, str(APP_ROOT), str(APP_ROOT / "docs")) if x),
            "HERMES_HOME": str(box / "hermes"),
            "JARVIS_SKILLS_ROOT": str(box / "skills"),
            "LT_RUNTIME": str(box / "runtime.json"),
            "LT_IDENTITY": str(box / "identity.json"),
            "JARVIS_LEADS_DB": str(box / "leads.db"),
            "JARVIS_ACCOUNTS_DB": str(box / "accounts.db"),
            "JARVIS_THREADS_DB": str(box / "threads.db"),
            "JARVIS_TASKS_DB": str(box / "tasks.db"),
            "JARVIS_ACTIVITY_FEED": str(box / "feed.jsonl"),
            "JARVIS_TEAM_FILE": str(box / "hermes" / "state" / "team.json"),
            "JARVIS_SWITCH_SENTINEL": "off",
            "APP_SESSION_SECRET": "verify-connect-by-google-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_GOOGLE_OAUTH_MOCK": "0",
            "YAMIN_OAUTH_CLIENT": str(client),
            "APP_GOOGLE_TOKEN_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
            "APP_TENANT_SLUG": "lt",
            "APP_LOGIN_MAX_FAILURES": "1000",
            "CG_CLIENT_ID": CLIENT_ID,
        })
        if canary:
            old, new, _ = CANARIES[canary]
            env.update({"CG_CANARY": canary, "CG_PATCH": json.dumps([old, new])})
        proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                              capture_output=True, text=True, timeout=300)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    if not line:
        print(proc.stdout[-1500:], proc.stderr[-3000:])
        return None
    return json.loads(line[-1][7:])


def report(result) -> int:
    checks = result["checks"]
    for name, passed, extra in checks:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}" + (f" ({extra})" if extra is not None else ""))
    good = sum(1 for _, passed, _ in checks if passed)
    print(f"\n{good}/{len(checks)} passed")
    return 0 if checks and good == len(checks) else 1


def canary(name: str) -> bool:
    result = run(name)
    target = CANARIES[name][2]
    if not result or "canary_missing" in result:
        print(f"  CANARY {name}: DID NOT RUN (the line it rewrites is not in app/google_oauth.py)")
        return False
    failed = [n for n, passed, _ in result["checks"] if not passed]
    fired = target in failed
    print(f"  CANARY {name}: {'fired' if fired else 'DID NOT FIRE'} -> \"{target}\" "
          f"{'FAIL' if fired else 'PASS'} ({len(failed)} of {len(result['checks'])} checks failed)")
    return fired


def main() -> int:
    args = sys.argv[1:]
    if args == ["--canaries"]:
        fired = [canary(name) for name in CANARIES]
        print(f"\n{sum(fired)}/{len(fired)} canaries fired")
        return 0 if all(fired) else 1
    one = [a[len("--canary-"):] for a in args if a.startswith("--canary-")]
    if one:
        if one[0] not in CANARIES:
            sys.exit(f"unknown canary {one[0]}; one of {', '.join(CANARIES)}")
        print(f"[CANARY {one[0]}: this run must FAIL \"{CANARIES[one[0]][2]}\"]")
        result = run(one[0])
        if not result or "canary_missing" in result:
            print("the line this canary rewrites is not in app/google_oauth.py")
            return 2
        return report(result)
    result = run()
    return report(result) if result else 1


if __name__ == "__main__":
    sys.exit(main())
