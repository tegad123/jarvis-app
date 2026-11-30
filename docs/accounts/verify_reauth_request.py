#!/usr/bin/env python3
"""What the app asks Google for, and what it does with Google's answer.

Google puts auth_time in an ID token only when the request carries
claims={"id_token":{"auth_time":{"essential":true}}} and "Session age claims"
is on for the OAuth app. A deletion confirmation (app/reauth.py) needs
auth_time; a sign-in does not. So the confirmation must send that parameter
and nothing else may.

docs/accounts/verify_reauth.py runs with the app's mock of Google, which never
builds the address a browser is sent to. This runs with the mock OFF: the app
builds its real request with the pinned google-auth-oauthlib and an invented
client file, and the request is read from the redirect.

Nothing here reaches Google. Google's answer is played at the library's edge:
the token exchange and the ID token check are replaced by a stand-in that
answers with the claims a test gives it. So this proves what the app sends
and how it treats an answer with or without auth_time. It does not prove
what Google does with the parameter.

Checked:
- sent: web sign-in, phone sign-in and connecting Google carry no claims and
  no max_age; both confirmations carry the claims parameter once, exactly,
  with the person's own address as the account hint, and otherwise ask for
  what a sign-in asks; the same through the front door (APP_OAUTH_FRONT)
- answered: a sign-in works whether or not the ID token has auth_time; a
  confirmation Google answered without auth_time closes a sign-in (counted)
  and does not delete a team (counted); with auth_time it is dated, and an
  old one is refused; a confirmation signs nobody in

Canaries (each rewrites one line of app/google_oauth.py in the child, and
must make its named check FAIL; --canaries runs them all):
  --canary-no-claim      the confirmation does not ask for auth_time
  --canary-signin-claim  a normal sign-in asks for it too
  --canary-drop-time     the app does not read auth_time from the ID token

Usage: python3 docs/accounts/verify_reauth_request.py [--canary-… | --canaries]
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

CLIENT_ID = "verify-reauth-request.apps.googleusercontent.com"

# canary -> (the text of app/google_oauth.py it rewrites, what it becomes, the check that must fail)
CANARIES = {
    "no-claim": ("            claims=_AUTH_TIME_CLAIM,\n", "",
                 "closing a sign-in asks Google for auth_time, with the claims parameter, once"),
    "signin-claim": ("            prompt=\"select_account\",\n            include_granted_scopes=\"false\",\n",
                     "            prompt=\"select_account\",\n            claims=_AUTH_TIME_CLAIM,\n"
                     "            include_granted_scopes=\"false\",\n",
                     "a web sign-in sends no claims and no max_age"),
    "drop-time": ("return {\"email\": email, \"auth_time\": claims.get(\"auth_time\")}",
                  "return {\"email\": email, \"auth_time\": None}",
                  "an answer with a fresh auth_time confirms a team deletion, dated"),
}

CHILD = r'''
import base64, hashlib, json, os, sys, time, types
from urllib.parse import parse_qs, urlencode, urlsplit
CANARY = os.environ.get("RQ_CANARY", "")
if CANARY:
    old, new = json.loads(os.environ["RQ_PATCH"])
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
from app import accounts, config, reauth, threads
import app.main as main

CLIENT_ID = os.environ["RQ_CLIENT_ID"]
WANTED = {"id_token": {"auth_time": {"essential": True}}}
ACC, TEAM = reauth.ACCOUNT_DELETION, reauth.TEAM_DELETION

# Google, played at the library's edge. A code is what Google would hand the
# browser; GOOGLE maps it to the claims of the ID token Google would issue.
GOOGLE, EXCHANGES, AUDIENCES = {}, [], []

def _fetch_token(self, **kw):
    code = kw.get("code")
    if code not in GOOGLE:
        raise ValueError("Google does not know this code")
    self._played_code = code
    EXCHANGES.append({"code": code, "verifier": self.code_verifier, "redirect_uri": self.redirect_uri})

def _verify(raw, request, audience=None, **kw):
    AUDIENCES.append(audience)
    return dict(GOOGLE[raw])

gflow.Flow.fetch_token = _fetch_token
gflow.Flow.credentials = property(lambda self: types.SimpleNamespace(id_token=self._played_code))
gid.verify_oauth2_token = _verify

for key, role in (("dana", "owner"), ("omar", "member"), ("maya", "member")):
    accounts.add(key, role)
    accounts.set_email(key, f"{key}@example.com")
mail = lambda key: f"{key}@example.com"

checks = []
def ck(name, cond, extra=None):
    checks.append([name, bool(cond), None if cond else extra])

def ctr(name):
    return int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)

def leave(client, path, headers=None):
    """Follow the app's own redirects. Returns (last response, the first
    address that is not this app's: Google's, or the phone app's)."""
    resp = None
    for _ in range(8):
        resp = client.get(path, headers=headers or {}, follow_redirects=False)
        loc = resp.headers.get("location") or ""
        if resp.status_code not in (301, 302, 303, 307) or not loc:
            return resp, None
        u = urlsplit(loc)
        if u.scheme not in ("", "http", "https") or u.netloc not in ("", "testserver"):
            return resp, loc
        path = u.path + (f"?{u.query}" if u.query else "")
    raise RuntimeError("redirects did not settle")

def asked(url):
    """An address at Google, as {parameter: [values]}."""
    return parse_qs(urlsplit(url or "").query, keep_blank_values=True)

def at_google(url):
    u = urlsplit(url or "")
    return u.scheme == "https" and u.netloc == "accounts.google.com"

def plain(url):
    q = asked(url)
    return at_google(url) and "claims" not in q and "max_age" not in q

_n = [0]
def google_answers(client, url, claims):
    """Google sends the browser back with a code for an ID token with these
    claims. With a front door, Google answers there and the front door sends
    the same query on to the tenant; this goes straight to the tenant."""
    _n[0] += 1
    code = f"code-{_n[0]}"
    GOOGLE[code] = {"email_verified": True, **claims}
    state = asked(url)["state"][0]
    return leave(client, "/oauth/callback?" + urlencode({"code": code, "state": state}))

def challenge_of(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256((verifier or "").encode()).digest()).rstrip(b"=").decode()

def signed_in(key, claims=None):
    """A browser signed in as this person through the app's real Google path."""
    c = TestClient(main.app)
    _, url = leave(c, "/api/auth/google/start")
    google_answers(c, url, {"email": mail(key), **(claims or {})})
    return c, url

def confirm_url(c, purpose):
    """Start a confirmation; returns (the sheet, the address at Google, the start answer)."""
    r = c.post("/api/account/confirm/google", json={"purpose": purpose})
    if r.status_code != 200:
        return None, None, r
    sheet = TestClient(main.app)
    start = urlsplit(r.json()["start_url"])
    _, url = leave(sheet, start.path + "?" + start.query)
    return sheet, url, r

def app_answer(loc):
    return {k: v[0] for k, v in parse_qs(urlsplit(loc or "").query).items()}

def everything():
    # ── what is sent ──────────────────────────────────────────────────────────────
    ck("the app is asking the real Google, not its mock", not config.oauth_mock())
    dana, signin_url = signed_in("dana")
    s = asked(signin_url)
    ck("a web sign-in goes to accounts.google.com", at_google(signin_url), signin_url)
    ck("a web sign-in sends no claims and no max_age", plain(signin_url), sorted(s))
    who = dana.get("/api/session")
    ck("that sign-in worked: Google answered without auth_time and dana is signed in",
       who.status_code == 200 and who.json().get("person_key") == "dana", [who.status_code, who.text[:120]])

    verifier = "v" * 43
    _, phone_url = leave(TestClient(main.app),
                         "/app/start?" + urlencode({"challenge": challenge_of(verifier), "redirect": "jarvis://auth"}))
    ck("the phone's sign-in sends no claims and no max_age", plain(phone_url), phone_url)
    ck("the phone's sign-in asks Google to show the account chooser",
       asked(phone_url).get("prompt") == ["select_account"] and "login_hint" not in asked(phone_url),
       asked(phone_url).get("prompt"))

    _, connect_url = leave(dana, "/api/google/connect/start")
    cq = asked(connect_url)
    ck("connecting Google sends no claims and no max_age", plain(connect_url), connect_url)
    ck("connecting a mailbox still asks for offline access and consent, and for an account choice",
       cq.get("access_type") == ["offline"] and cq.get("prompt") == ["select_account consent"],
       [cq.get("access_type"), cq.get("prompt")])

    sent = {}
    for purpose, label in ((ACC, "closing a sign-in"), (TEAM, "deleting a team")):
        sheet, url, r = confirm_url(dana, purpose)
        q = asked(url)
        raw = urlsplit(url or "").query
        got = q.get("claims") or []
        ok = at_google(url) and len(got) == 1 and raw.count("claims=") == 1
        try:
            ok = ok and json.loads(got[0]) == WANTED
        except ValueError:
            ok = False
        ck(f"{label} asks Google for auth_time, with the claims parameter, once", ok,
           [r.status_code if r is not None else None, got])
        sent[purpose] = (sheet, url, q)
    _, acc_url, a = sent[ACC]
    ck("the parameter is the JSON Google documents, URL-encoded once",
       "claims=%7B%22id_token%22%3A%7B%22auth_time%22%3A%7B%22essential%22%3Atrue%7D%7D%7D"
       in urlsplit(acc_url or "").query, urlsplit(acc_url or "").query)
    ck("a confirmation names the person's own Google account", a.get("login_hint") == [mail("dana")],
       a.get("login_hint"))
    ck("a sign-in asks Google to show the account chooser", s.get("prompt") == ["select_account"], s.get("prompt"))
    ck("a confirmation asks for that chooser and a real sign-in as this person",
       a.get("prompt") == ["select_account login"] and a.get("login_hint") == [mail("dana")],
       [a.get("prompt"), a.get("login_hint")])
    ck("beyond the chooser, the claims and the hinted account, a confirmation asks for exactly what a sign-in asks",
       set(a) - set(s) == {"claims", "login_hint"} and set(s) - set(a) == set()
       and all(a[k] == s[k] for k in s if k not in ("state", "code_challenge", "prompt")),
       [sorted(set(a) ^ set(s)), {k: (a.get(k), s[k]) for k in s if k not in ("state", "code_challenge", "prompt") and a.get(k) != s[k]}])
    ck("a confirmation sends no max_age (Google documents no such parameter)", "max_age" not in a, sorted(a))

    # ── the same, through the front door ──────────────────────────────────────────
    os.environ["APP_OAUTH_FRONT"] = "https://join.yamin.io"
    try:
        _, f_signin = leave(TestClient(main.app), "/api/auth/google/start")
        fs = asked(f_signin)
        ck("through the front door a sign-in still sends no claims, and Google answers at the front door",
           plain(f_signin) and fs.get("redirect_uri") == ["https://join.yamin.io/oauth/callback"]
           and fs.get("prompt") == ["select_account"] and fs["state"][0].startswith("lt."), f_signin)
        _, f_url, _ = confirm_url(dana, TEAM)
        fq = asked(f_url)
        ck("through the front door a confirmation still asks for auth_time",
           at_google(f_url) and [json.loads(x) for x in fq.get("claims", [])] == [WANTED]
           and fq.get("redirect_uri") == ["https://join.yamin.io/oauth/callback"]
           and fq["state"][0].startswith("lt."), f_url)
    finally:
        del os.environ["APP_OAUTH_FRONT"]

    # ── what Google's answer does ─────────────────────────────────────────────────
    now = int(time.time())
    omar, _ = signed_in("omar", {"auth_time": now - 86400})
    who = omar.get("/api/session")
    ck("a sign-in works when the ID token does carry auth_time, even a day old",
       who.status_code == 200 and who.json().get("person_key") == "omar", [who.status_code, who.text[:120]])

    before = {n: ctr(n) for n in ("google_reauth_undated_accepted", "google_reauth_undated_refused",
                                  "google_reauth_proved", "google_reauth_stale")}
    def delta(name):
        return ctr(name) - before[name]

    sheet, url, q = sent[ACC]
    n_ex = len(EXCHANGES)
    _, loc = google_answers(sheet, url, {"email": mail("dana")})
    got = app_answer(loc)
    ck("Google ignored the request (no auth_time): closing a sign-in is still confirmed, undated, and counted",
       len(got.get("proof") or "") >= 20 and got.get("dated") == "0" and got.get("purpose") == ACC
       and delta("google_reauth_undated_accepted") == 1 and delta("google_reauth_proved") == 1, got)
    ex = EXCHANGES[n_ex] if len(EXCHANGES) > n_ex else {}
    ck("the code went back to Google with the verifier whose challenge was sent, for this client",
       challenge_of(ex.get("verifier")) == q["code_challenge"][0] and q.get("code_challenge_method") == ["S256"]
       and ex.get("redirect_uri") == q["redirect_uri"][0] and AUDIENCES and AUDIENCES[-1] == CLIENT_ID
       and q.get("client_id") == [CLIENT_ID], [ex.get("redirect_uri"), AUDIENCES[-1:]])
    ck("a confirmation signs nobody in", sheet.get("/api/session").status_code == 401)

    sheet, url, _ = sent[TEAM]
    _, loc = google_answers(sheet, url, {"email": mail("dana")})
    got = app_answer(loc)
    ck("Google ignored the request (no auth_time): a team deletion is not confirmed, and that is counted",
       "proof" not in got and got.get("confirm_error") == "undated" and delta("google_reauth_undated_refused") == 1
       and delta("google_reauth_proved") == 1, got)

    sheet, url, _ = confirm_url(dana, TEAM)
    _, loc = google_answers(sheet, url, {"email": mail("dana"), "auth_time": now - 20})
    got = app_answer(loc)
    ck("an answer with a fresh auth_time confirms a team deletion, dated",
       len(got.get("proof") or "") >= 20 and got.get("dated") == "1" and got.get("purpose") == TEAM
       and delta("google_reauth_proved") == 2 and delta("google_reauth_undated_refused") == 1, got)

    sheet, url, _ = confirm_url(dana, TEAM)
    _, loc = google_answers(sheet, url, {"email": mail("dana"), "auth_time": now - 3600})
    got = app_answer(loc)
    ck("an answer with an auth_time an hour old is refused",
       "proof" not in got and got.get("confirm_error") == "stale" and delta("google_reauth_stale") == 1
       and delta("google_reauth_proved") == 2, got)

    still = dana.get("/api/session")
    ck("after all of it dana is still signed in",
       still.status_code == 200 and still.json().get("person_key") == "dana", still.status_code)

try:
    everything()
    ck("the run reached its last step", True)
except Exception as exc:
    ck("the run reached its last step", False, f"{type(exc).__name__}: {exc}")
print("RESULT " + json.dumps({"checks": checks}))
'''


def run(canary: str = ""):
    with tempfile.TemporaryDirectory(prefix="verify-reauth-request-") as tmp:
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
               if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_", "RA_", "RQ_", "YAMIN_", "GOOGLE_"))}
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
            "APP_SESSION_SECRET": "verify-reauth-request-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_GOOGLE_OAUTH_MOCK": "0",
            "YAMIN_OAUTH_CLIENT": str(client),
            "APP_GOOGLE_TOKEN_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
            "APP_TENANT_SLUG": "lt",
            "APP_LOGIN_MAX_FAILURES": "1000",
            "RQ_CLIENT_ID": CLIENT_ID,
        })
        if canary:
            old, new, _ = CANARIES[canary]
            env.update({"RQ_CANARY": canary, "RQ_PATCH": json.dumps([old, new])})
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
    """True when the canary fired: the line was there, and its check failed."""
    result = run(name)
    target = CANARIES[name][2]
    if not result or "canary_missing" in result:
        print(f"  CANARY {name}: DID NOT RUN (the text it rewrites is not in app/google_oauth.py)")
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
            print("the text this canary rewrites is not in app/google_oauth.py")
            return 2
        return report(result)
    result = run()
    return report(result) if result else 1


if __name__ == "__main__":
    sys.exit(main())
