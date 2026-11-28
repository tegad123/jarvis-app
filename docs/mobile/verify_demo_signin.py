#!/usr/bin/env python3
"""The App Review demo tenant signs people in with Google and with Apple, and with nothing else.

There is no PIN. The demo tenant (docs/tenants/appreview.yaml) says
`signin: google`, `oauth_front: https://join.yamin.io`, an `apple_signin`
block and `operator_access: host`, and its reviewer signs in with Google as
appreview@34dev.com. This stamps it the way the provisioner does
(docs/platform/two_user_harness.py: the real layout, the unit's own
environment, the platform's Google client file in place), seeds it with
scripts/seed_demo_tenant.py, and asks the app as the app unit, twice:

  layout   the tenant's paths and the unit's environment
  sandbox  the same as the unit's own user under the unit's mounts. Needs
           root or passwordless sudo; without it this part FAILS.

What it checks on the demo tenant, with the unit's environment as stamped:

  offered   from the public side the answer is exactly
            docs/mobile/fixtures/appreview_auth_methods.json, the file the
            iPhone app's test reads (DemoTenantSignInTests.swift): Google and
            Apple, no PIN, no operator passphrase
  PIN       a PIN sent to the web or the phone sign-in is answered 410 and
            signs nobody in, the roster it chose from is gone, and each
            attempt is counted and logged
  operator  the passphrase is refused from the public side, right or wrong,
            with the same answer, counted and logged; on the host it works
  Google    sign-in start sends the browser to Google asking for the three
            sign-in scopes only, with the front door as the place Google
            answers and this tenant's slug on the state so the front door can
            hand the answer back; the phone's sign-in page heads there too
  Apple     the phone can ask for a sign-in nonce, and a token that is not
            Apple's is refused
  starts    the start-up check still passes on this tree

Nothing here can reach Google, so who Google's answer signs in is asked with
one thing added to the unit's environment, APP_GOOGLE_OAUTH_MOCK=1 (the app's
own stand-in for Google; a stamped tenant's start-up check refuses to start
with it, and this script checks that it does):

  reviewer  appreview@34dev.com signs in from the public side, in a browser
            and on a phone, as the reviewer, a member, by name; the phone's
            token works; Settings is told Sign in with Apple is on and
            nothing is linked
  nobody    no other address signs anyone in: not the invented people's, not
            another 34dev.com address
  closure   the reviewer confirms with a fresh Google sign-in and turns their
            own sign-in off, as App Review may; Google then refuses them; the
            next seed turns it on again

And that the checks can fire:

  as it was     the tenant as it stands on the host today, stamped from the
                manifest as it was (PIN only: google off, the reviewer at a
                .invalid address, a PIN hash in the database and the PIN in a
                root-only file), then given the manifest as it is now the way
                --upgrade re-renders the skills config and the units and
                re-applies ownership, then seeded (the code swap, snapshot and
                restart are the host's and are not run here). Before: no
                Google, no Apple, and the reviewer's Google account signs
                nobody in. After: Google and Apple, the reviewer's Google
                account signs in, the PIN hash is emptied, the PIN file is
                gone, and every row the first seed wrote is still there. The
                before and after are read with docs/mobile/demo_tenant_ledger.py,
                the read-only script ops run on the host for the same
                comparison; it prints no PIN and no hash and creates no file
  real tenant   docs/tenants/eddie.yaml offers Google and Apple and sends the
                browser to Google the same way; its operator passphrase works
                on the host
  refusals      the provisioner refuses `signin: pin`, a misspelt value, and
                Google off with no Apple; the app refuses to start on a
                misspelt setting; with APP_SIGNIN=pin left on a unit the app
                starts, offers no PIN, and says the setting is ignored

    --canary-open    the app ignores Google-only and host-only; the demo
                     checks on the passphrase must fail
    --canary-wipe    ownership is re-applied without keep_private, as on a
                     first stamp; the "as it was" checks must fail
    --canary-anyone  Google's answer signs in whoever is asked for; the
                     "nobody" checks must fail

    LT_PYTHONPATH=/path/to/site-packages python3 docs/mobile/verify_demo_signin.py --skills DIR
"""
import copy
import importlib.util
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit

HERE = pathlib.Path(__file__).resolve().parent
APP_ROOT = HERE.parent.parent
FIXTURE = HERE / "fixtures" / "appreview_auth_methods.json"

if "--skills" not in sys.argv:
    sys.exit("usage: verify_demo_signin.py --skills DIR   (a clone of the skills repository)")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


harness = _load("two_user_harness", APP_ROOT / "docs" / "platform" / "two_user_harness.py")
ledger_mod = _load("demo_tenant_ledger", HERE / "demo_tenant_ledger.py")
vdp, vds, pt, ck = harness.vdp, harness.vds, harness.pt, harness.ck

import yaml  # noqa: E402

CANARY = next((a[len("--canary-"):] for a in sys.argv if a.startswith("--canary-")), "")
REVIEWER = vds.REVIEWER_ADDRESS
OLD_REVIEWER = "reviewer@maplestreet.invalid"
OTHERS = ["morgan@maplestreet.invalid", "riley@maplestreet.invalid", "sam@maplestreet.invalid",
          "someone@34dev.com", OLD_REVIEWER]
FRONT = "https://join.yamin.io"
METHODS = {"pin": False, "passphrase": False, "google": True, "apple": True}

ASK = r'''
import io, json, logging, os, sys
buf = io.StringIO()
logging.basicConfig(stream=buf, level=logging.INFO)
sys.path.insert(0, os.environ["VERIFY_DOCS"])
import signin_mock
from fastapi.testclient import TestClient
from app import accounts, config, threads
if os.environ.get("VERIFY_CANARY") == "open":
    config.google_only_in_public = lambda: False
    config.operator_host_only = lambda: False
if os.environ.get("VERIFY_CANARY") == "anyone":
    accounts.get_by_email = lambda email: accounts.get("reviewer")
import app.main as main

PUBLIC = {"x-forwarded-for": "203.0.113.9"}
ORIGIN = os.environ["APP_PUBLIC_ORIGIN"]
PASS = os.environ["APP_PASSPHRASE"]
REVIEWER, OTHERS = sys.argv[1], json.loads(sys.argv[2])
MOCK = config.oauth_mock()
out = {"uid": os.getuid(), "mock": MOCK, "client_file": bool(config.oauth_client_path()),
       "env": {k: os.environ.get(k) for k in ("APP_GOOGLE", "APP_OPERATOR_ACCESS", "APP_SIGNIN", "APP_OAUTH_FRONT",
                                              "APP_APPLE_AUDIENCES", "APP_TENANT_SLUG")}}

def client():
    return TestClient(main.app, base_url=ORIGIN, follow_redirects=False)

def brief(r):
    try:
        said = r.json().get("detail")
    except Exception:
        said = " ".join(r.text.split())[:400]
    return [r.status_code, r.headers.get("location"), said]

def counter(name):
    return (threads.all_counters().get(name) or {}).get("value", 0)

NAMES = ("signin_pin_refused_removed", "app_login_pin_refused_removed", "signin_secret_refused_public",
         "signin_operator_refused_public", "google_reauth_proved", "google_reauth_proof_spent")
before = {n: counter(n) for n in NAMES}

with client() as c:
    out["methods_public"] = c.get("/api/auth/methods", headers=PUBLIC).json()
    out["methods_host"] = c.get("/api/auth/methods").json()
    out["roster"] = c.get("/api/people", headers=PUBLIC).status_code

with client() as c:
    out["pin_web"] = brief(c.post("/api/login", headers=PUBLIC, json={"person_key": "reviewer", "pin": "aaaa-bbbb-cccc"}))
    out["pin_phone"] = brief(c.post("/api/app/login", headers=PUBLIC,
                                    json={"person_key": "reviewer", "pin": "aaaa-bbbb-cccc",
                                          "device_name": "Review iPhone", "platform": "ios"}))
    out["after_pin"] = c.get("/api/session", headers=PUBLIC).status_code

with client() as c:
    out["operator_public"] = brief(c.post("/api/login", headers=PUBLIC, json={"passphrase": PASS}))
    out["operator_public_session"] = c.get("/api/session", headers=PUBLIC).status_code
    out["operator_public_wrong"] = brief(c.post("/api/login", headers=PUBLIC, json={"passphrase": "not-the-passphrase"}))
with client() as c:
    r = c.post("/api/login", json={"passphrase": PASS})
    out["operator_host"] = [r.status_code, r.json().get("role")]

with client() as c:
    out["google_start"] = brief(c.get("/api/auth/google/start", headers=PUBLIC))[:2]
    out["app_start"] = brief(c.get("/app/start", headers=PUBLIC,
                                   params={"challenge": "A" * 43, "redirect": "jarvis://auth"}))[:2]
    nonce = c.post("/api/app/apple/nonce", headers=PUBLIC)
    out["apple_nonce"] = [nonce.status_code, sorted(nonce.json())] if nonce.status_code == 200 else brief(nonce)
    out["apple_forged"] = brief(c.post("/api/app/apple", headers=PUBLIC, json={
        "identity_token": "not.apple." + "x" * 40, "nonce": "n" * 43, "device_name": "Review iPhone",
        "platform": "ios"}))[0]

if MOCK:
    def who(c, headers=PUBLIC):
        r = c.get("/api/session", headers=headers)
        body = r.json() if r.status_code == 200 else {}
        return [r.status_code, body.get("person_key"), body.get("role"), body.get("display_name")]

    with client() as c:
        last = signin_mock.google_signin(c, REVIEWER, headers=PUBLIC)
        out["web"] = who(c)
        out["web_landed"] = [last.status_code, last.headers.get("location")]
    out["others"] = {}
    for address in OTHERS:
        with client() as c:
            last = signin_mock.google_signin(c, address, headers=PUBLIC)
            out["others"][address] = [who(c)[0], who(c)[1], str(last.url)]
    with client() as sheet, client() as phone:
        try:
            tokens = signin_mock.phone_signin(sheet, REVIEWER, device_name="Review iPhone", headers=PUBLIC, phone=phone)
        except signin_mock.SignInError as exc:
            tokens, out["phone_error"] = {}, str(exc)
        bearer = {**PUBLIC, "Authorization": "Bearer " + tokens.get("access_token", "")}
        out["phone"] = [bool(tokens.get("access_token")), tokens.get("person_key")]
        out["phone_session"] = who(phone, bearer)
        out["phone_cookies"] = sorted(phone.cookies.keys())
        link = phone.get("/api/apple/link", headers=bearer)
        out["apple_link"] = link.json() if link.status_code == 200 else link.status_code
        if os.environ.get("VERIFY_CLOSE") == "1":
            proof = signin_mock.google_confirm(phone, REVIEWER, "account-deletion", headers=PUBLIC, sheet=sheet,
                                               auth={"Authorization": bearer["Authorization"]})
            out["confirm"] = {k: (bool(v) if k == "proof" else v) for k, v in proof.items()}
            none = phone.post("/api/account/deletion-request", headers=bearer, json={"confirm": "request-account-deletion"})
            out["close_without_proof"] = none.status_code
            done = phone.post("/api/account/deletion-request", headers=bearer,
                              json={"confirm": "request-account-deletion", "google_proof": proof.get("proof") or "x" * 30})
            out["close"] = [done.status_code, (done.json() or {}).get("confirmed_with")]
            out["after_close"] = who(phone, bearer)[0]
            with client() as c:
                signin_mock.google_signin(c, REVIEWER, headers=PUBLIC)
                out["google_after_close"] = who(c)[0]

out["counters"] = {n: counter(n) - before[n] for n in NAMES}
lines = buf.getvalue().splitlines()
out["log"] = [ln for ln in lines if "refused" in ln or "PIN" in ln]
out["said_at_start"] = sorted({ln.split("sign-in: ", 1)[1] for ln in lines if "sign-in: google " in ln})
print("RESULT " + json.dumps(out))
'''

START = r'''
import io, json, logging
buf = io.StringIO()
logging.basicConfig(stream=buf, level=logging.INFO)
from fastapi.testclient import TestClient
import app.main as main
with TestClient(main.app) as c:
    methods = c.get("/api/auth/methods").json()
print("RESULT " + json.dumps({"started": True, "methods": methods,
                              "said": [ln for ln in buf.getvalue().splitlines() if "APP_SIGNIN=pin" in ln]}))
'''

EXTRA = {"JARVIS_SWITCH_SENTINEL": "off", "VERIFY_DOCS": str(APP_ROOT / "docs")}


def ask(tenant, mock: bool = False, close: bool = False):
    more = {"APP_GOOGLE_OAUTH_MOCK": "1"} if mock else {}
    return tenant.result(ASK, REVIEWER, json.dumps(OTHERS), VERIFY_CANARY=CANARY, VERIFY_CLOSE="1" if close else "0",
                         JARVIS_PLATFORM_SQLITE=str(tenant.private / "platform.sqlite"), **EXTRA, **more)


def ledger(tenant) -> dict:
    """What docs/mobile/demo_tenant_ledger.py prints for this tenant: rows per
    table, the reviewer's account and what PIN sign-in left, read from the files."""
    return ledger_mod.read(tenant.root)


def ledger_script(tenant, pin_path: pathlib.Path):
    """The script itself, the way a person runs it. (exit code, parsed output or stderr)."""
    done = subprocess.run([sys.executable, str(HERE / "demo_tenant_ledger.py"), "--root", str(tenant.root),
                           "--pin-file", str(pin_path)], capture_output=True, text=True, timeout=60)
    return done.returncode, (json.loads(done.stdout) if done.returncode == 0 else done.stderr)


def to_google(answer, slug: str):
    """What a redirect to Google asks for, or None when it is not one."""
    if answer[0] not in (302, 307):
        return None
    where = urlsplit(str(answer[1] or ""))
    if (where.scheme, where.netloc) != ("https", "accounts.google.com"):
        return None
    asked = {k: v[0] for k, v in parse_qs(where.query).items()}
    return {"redirect_uri": asked.get("redirect_uri"), "scope": sorted((asked.get("scope") or "").split()),
            "slug_on_state": (asked.get("state") or "").startswith(slug + "."),
            "mailbox_scopes": [s for s in (asked.get("scope") or "").split() if "gmail" in s or "calendar" in s]}


SIGNIN_ONLY = {"redirect_uri": f"{FRONT}/oauth/callback", "slug_on_state": True, "mailbox_scopes": [],
               "scope": ["email", "openid", "profile"]}


def demo(label: str, tmp: pathlib.Path, manifest: dict, sandbox: bool) -> None:
    print(f"\ndemo tenant, {label}")
    try:
        tenant = harness.TwoUser(tmp / f"demo-{label}", manifest, sandbox=sandbox)
    except PermissionError as exc:
        ck("the unit's sandbox can be built here (root, or sudo that asks no password)", False, exc)
        return
    try:
        if not sandbox:
            ck("the start-up check passes on this tree, app and gateway", tenant.starts())
            ck("and refuses the stand-in for Google that the sign-in checks below add",
               tenant.refuses("production posture refuses APP_GOOGLE_OAUTH_MOCK=1", APP_GOOGLE_OAUTH_MOCK="1"))
        rc, out, err = tenant.seed()
        ck("the seed runs as the app unit, and prints no PIN", rc == 0 and "REVIEWER_PIN" not in out + err
           and not vds.PIN_SHAPED.search(out + err), err[-600:])
        again = tenant.seed()
        ck("run again, it adds nothing", again[0] == 0 and "added 0 channels, 0 messages, 0 leads, 0 tasks" in again[1],
           again[2][-600:] or again[1][-300:])
        got = ask(tenant)
        signed = ask(tenant, mock=True, close=True)
        after_close = tenant.seed()
        back = ask(tenant, mock=True)
    finally:
        tenant.close()
    for name, answer in (("as stamped", got), ("with the stand-in for Google", signed), ("after the next seed", back)):
        if "error" in answer:
            ck(f"the app answered ({name})", False, answer["error"][-1500:])
            return
    env = tenant.env["app"]
    want = {"APP_GOOGLE": None, "APP_OPERATOR_ACCESS": "host", "APP_SIGNIN": "google", "APP_OAUTH_FRONT": FRONT,
            "APP_APPLE_AUDIENCES": "com.34dev.jarvis", "APP_TENANT_SLUG": "appreview"}
    ck("the unit carries Google-only on the public side, the front door for Google's answer, operator access on "
       "the host only and Apple's audience; Google is not switched off; and it has the platform's Google client "
       "file (as every two-user tenant does)",
       got["env"] == want and all(env.get(k) == v for k, v in want.items() if v) and "APP_GOOGLE" not in env
       and got["client_file"] is True and got["mock"] is False, (got["env"], got["client_file"], got["mock"]))
    if sandbox:
        ck("the app ran as the unit's own user", got["uid"] == int(tenant.names["app_user"]), got["uid"])
    ck("at start the app says which ways in a person has", got["said_at_start"]
       == ["google on, apple on, operator passphrase host only"], got["said_at_start"])

    fixture = json.loads(FIXTURE.read_text())
    ck("from the public side the tenant offers Google and Apple and nothing else: exactly the file the iPhone "
       "test reads", got["methods_public"] == fixture == METHODS, (got["methods_public"], fixture))
    ck("on the host the operator passphrase is offered beside them; still no PIN",
       got["methods_host"] == {**METHODS, "passphrase": True}, got["methods_host"])

    gone = "PIN sign-in was removed."
    ck("a PIN sent to the web sign-in is answered 410 with a sentence that says what to do, and signs nobody in",
       got["pin_web"][0] == 410 and str(got["pin_web"][2]).startswith(gone) and got["after_pin"] == 401,
       (got["pin_web"], got["after_pin"]))
    ck("so is the phone's old PIN sign-in (POST /api/app/login), and the roster it chose from is gone (404)",
       got["pin_phone"][0] == 410 and str(got["pin_phone"][2]).startswith(gone) and got["roster"] == 404,
       (got["pin_phone"], got["roster"]))
    ck("both were counted (signin_pin_refused_removed +1, app_login_pin_refused_removed +1) and logged",
       got["counters"]["signin_pin_refused_removed"] == 1 and got["counters"]["app_login_pin_refused_removed"] == 1
       and sum("PIN sign-in was removed" in ln for ln in got["log"]) == 2, (got["counters"], got["log"]))

    said = "Sign in with Google on this address."
    ck("the operator passphrase, typed correctly from the public side, is refused (403) and signs nobody in",
       got["operator_public"] == [403, None, said] and got["operator_public_session"] == 401,
       (got["operator_public"], got["operator_public_session"]))
    ck("a wrong passphrase gets the same answer, so the public side cannot be used to guess it",
       got["operator_public_wrong"] == got["operator_public"], got["operator_public_wrong"])
    ck("on the host the passphrase still signs the operator in", got["operator_host"] == [200, "operator"],
       got["operator_host"])
    ck("both refusals were counted (signin_secret_refused_public +2) and logged",
       got["counters"]["signin_secret_refused_public"] == 2
       and sum("passphrase attempt from the public side was refused" in ln for ln in got["log"]) == 2,
       (got["counters"], got["log"]))

    asked = to_google(got["google_start"], tenant.slug)
    ck("Google sign-in start sends the browser to Google for the three sign-in scopes and no mailbox, with the "
       "front door as the place Google answers and this tenant's slug on the state",
       asked == SIGNIN_ONLY, (asked, got["google_start"]))
    ck("the phone's sign-in page heads for the same start", got["app_start"] == [302, "/api/auth/google/start"],
       got["app_start"])
    ck("the phone can ask for a Sign in with Apple nonce, and a token that is not Apple's is refused (401)",
       got["apple_nonce"][0] == 200 and "nonce" in got["apple_nonce"][1] and got["apple_forged"] == 401,
       (got["apple_nonce"], got["apple_forged"]))

    ck(f"with the stand-in for Google: {REVIEWER} signs in from the public side, in a browser, as the reviewer, "
       "a member, by name", signed["mock"] is True and signed["web"] == [200, "reviewer", "member", "Alex"],
       (signed["web"], signed.get("web_landed")))
    ck("and on a phone, which gets a token that works and no cookie",
       signed["phone"] == [True, "reviewer"] and signed["phone_session"][:2] == [200, "reviewer"]
       and signed["phone_cookies"] == [], (signed["phone"], signed["phone_session"], signed.get("phone_error")))
    ck("no other address signs anyone in: the invented people have no account, another 34dev.com address is "
       "nobody's, and the reviewer's old placeholder address is no longer theirs",
       len(signed["others"]) == 5 and all(v[:2] == [401, None] and "signin=failed" in str(v[2])
                                          for v in signed["others"].values()), signed["others"])
    link = signed["apple_link"]
    ck("Settings is told Sign in with Apple is on and nothing is linked: a new Apple Account has to be linked "
       "after a Google sign-in", isinstance(link, dict) and link.get("enabled") is True and link.get("linked") is False,
       link)

    ck("the reviewer confirms with a fresh Google sign-in (a proof that carries a sign-in time) and turns their "
       "own sign-in off; without the proof the same request is refused (422)",
       signed.get("confirm") == {"proof": True, "purpose": "account-deletion", "dated": "1"}
       and signed.get("close_without_proof") == 422 and signed.get("close", [0])[0] == 200
       and signed["close"][1] == {"by": "google", "sign_in_time_checked": True},
       (signed.get("confirm"), signed.get("close_without_proof"), signed.get("close")))
    ck("the proof was made once and spent once (google_reauth_proved +1, google_reauth_proof_spent +1)",
       signed["counters"]["google_reauth_proved"] == 1 and signed["counters"]["google_reauth_proof_spent"] == 1,
       signed["counters"])
    ck("after that their token is dead and Google does not sign them in",
       signed.get("after_close") == 401 and signed.get("google_after_close") == 401,
       (signed.get("after_close"), signed.get("google_after_close")))
    ck("the next seed turns their sign-in on again, and Google signs them in",
       after_close[0] == 0 and "sign-in was off and is on again" in after_close[1]
       and back["web"] == [200, "reviewer", "member", "Alex"], (after_close[1][-300:], back["web"]))


def as_it_was(tmp: pathlib.Path, manifest: dict) -> None:
    print("\nas it was: the tenant as it stands on the host today (PIN only), then given this manifest")
    old = copy.deepcopy(manifest)
    for key in ("signin", "oauth_front", "apple_signin", "preflight_person_addresses"):
        old.pop(key)
    old["google"] = False
    old["people"]["reviewer"]["email"] = [OLD_REVIEWER]
    # The first stamp and the first seed, as they were. The old seed is not in
    # this checkout; its effect is put there by hand: today's rows, the
    # reviewer under the old address, a PIN hash, and the root-only PIN file.
    # The provisioner now refuses that manifest (Google off, no Apple: nobody
    # could sign in). The lines it used to write for it are made here.
    real_lines = pt.signin_lines

    def lines_then(m):
        if m.get("google") is False and not m.get("apple_signin"):
            with_apple = real_lines({**m, "apple_signin": {"bundle_ids": ["x.y.z"]}})
            return "\n".join(ln for ln in with_apple.splitlines() if "APP_APPLE" not in ln)
        return real_lines(m)

    pt.signin_lines = lines_then
    tenant = harness.TwoUser(tmp / "as-it-was", old)
    pin_file = tenant.root.parent / "appreview-reviewer-pin.txt"
    try:
        env = dict(tenant.env["app"])
        ck("the tenant as it was carries APP_GOOGLE=off and no Apple, and its people file has the reviewer at a "
           ".invalid address",
           env.get("APP_GOOGLE") == "off" and "APP_APPLE_AUDIENCES" not in env and "APP_SIGNIN" not in env
           and OLD_REVIEWER in tenant.files["identity.json"].read_text()
           and REVIEWER not in tenant.files["identity.json"].read_text(), env)
        code = vds.RUNNER.format(root=str(APP_ROOT), seed=str(vds.SEED),
                                 patch=f"mod.REVIEWER_ADDRESS = {OLD_REVIEWER!r}\n"
                                       "mod.address_problem = lambda key, person: None")
        first = tenant.app(code, "--inside")
        planted = tenant.app(
            "import os, sqlite3\n"
            "c = sqlite3.connect(os.environ['JARVIS_ACCOUNTS_DB'])\n"
            "c.execute('ALTER TABLE accounts ADD COLUMN pin_hash TEXT')\n"
            "c.execute('ALTER TABLE accounts ADD COLUMN pin_salt TEXT')\n"
            "c.execute(\"UPDATE accounts SET pin_hash = 'old-hash-of-the-reviewer-pin', pin_salt = 'old-salt' \"\n"
            "          \"WHERE person_key = 'reviewer'\")\n"
            "c.commit()\n")
        pin_file.write_text("PIN: abcd-efgh-jkmn\n")
        pin_file.chmod(0o600)
        ck("it is seeded as it was: the reviewer's account at the old address, with a PIN hash",
           first.returncode == 0 and planted.returncode == 0, (first.stderr[-400:], planted.stderr[-400:]))
        got = ask(tenant, mock=True)
        if "error" in got:
            ck("the app answered", False, got["error"][-1500:])
            return
        ck("before: it offers no Google and no Apple, so with the PIN gone nobody could sign in from the public side",
           got["methods_public"] == {"pin": False, "passphrase": False, "google": False, "apple": False},
           got["methods_public"])
        ck("before: the reviewer's Google account signs nobody in",
           got["web"][0] == 401 and got["phone"] == [False, None], (got["web"], got["phone"]))
        reapplied(tenant, manifest, pin_file)
    finally:
        pt.signin_lines = real_lines
        tenant.close()


def reapplied(tenant, manifest: dict, pin_file: pathlib.Path) -> None:
    was = ledger(tenant)
    rows = was["rows"]
    ck("before, read from the files: the seed's rows are there (the reviewer's account, channels and messages, "
       "leads, tasks), the reviewer is at the old address, and one PIN hash is held",
       rows["accounts"].get("accounts", 0) == 1 and rows["threads"].get("messages", 0) > 0
       and rows["leads"].get("leads", 0) >= 8 and rows["tasks"].get("tasks", 0) >= 8
       and was["reviewer"] == {"account": True, "role": "member", "disabled": False, "signin_address": OLD_REVIEWER}
       and was["old_pins"] == {"columns": True, "held": 1}, was)
    dbs = [tenant.root / rel for rel in ledger_mod.DATABASES.values()]
    beside = lambda: sorted(f.name for d in {p.parent for p in dbs} for f in d.iterdir()  # noqa: E731
                            if f.name.startswith(tuple(p.name for p in dbs)))
    rc, printed = ledger_script(tenant, pin_file)
    text = json.dumps(printed)
    ck("demo_tenant_ledger.py, run the way a person runs it, prints the same, says the PIN file is there, and "
       "prints neither the PIN nor the stored hash",
       rc == 0 and {k: printed[k] for k in ("rows", "reviewer", "old_pins")} == was
       and printed["pin_file"]["exists"] is True and printed["pin_file"]["mode"] == "-rw-------"
       and "abcd-efgh-jkmn" not in text and "old-hash-of-the-reviewer-pin" not in text and "old-salt" not in text,
       printed)
    # The app's databases are in WAL mode. A plain read-only open of one with
    # no -shm creates a -shm and a -wal owned by the reader; on a host that is
    # root, and the app could not write them afterwards.
    for path in dbs:   # what the app's last clean close does: fold the -wal in and remove both
        con = sqlite3.connect(path)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
    rc, quiet = ledger_script(tenant, pin_file)
    ck("with the app stopped (no -wal, no -shm) it reads the same and creates no file beside a database",
       rc == 0 and {k: quiet[k] for k in ("rows", "reviewer", "old_pins")} == was
       and beside() == sorted(p.name for p in dbs), beside())
    plain = sqlite3.connect(f"file:{dbs[0]}?mode=ro", uri=True)
    plain.execute("SELECT COUNT(*) FROM accounts").fetchone()
    plain.close()
    ck("a plain read-only open does create them (the check above can fail)",
       f"{dbs[0].name}-shm" in beside(), beside())
    sqlite3.connect(dbs[0]).close()   # a writer's clean close removes them again
    rc = subprocess.run([sys.executable, str(HERE / "demo_tenant_ledger.py"), "--root", str(tenant.root / "hermes")],
                        capture_output=True, text=True).returncode
    ck("pointed at a directory that is not a tenant's, it refuses", rc == 2, rc)

    print("\nre-applied: that tenant, with its data, given the manifest as it is now, then seeded")
    # What --upgrade does that the app can see: the skills config is rendered
    # again from the manifest (the reviewer's new address), the units and the
    # start-up check are rendered again, and ownership is applied again
    # keeping app-private.
    tenant.reapply(manifest, keep_private=CANARY != "wipe")
    env = tenant.env["app"]
    ck("the unit is rendered again for Google and Apple, and the people file has the reviewer's Google address",
       env.get("APP_SIGNIN") == "google" and env.get("APP_OAUTH_FRONT") == FRONT and "APP_GOOGLE" not in env
       and env.get("APP_APPLE_AUDIENCES") == "com.34dev.jarvis"
       and REVIEWER in tenant.files["identity.json"].read_text(), env)
    ck("the start-up check passes on the re-applied tree: the reviewer's address is the one it is told to skip",
       tenant.starts())
    middle = ask(tenant, mock=True)
    ck("before the seed has run, the reviewer's Google account still signs nobody in: the seed is a step, not "
       "an extra", "error" not in middle and middle["web"][0] == 401 and middle["methods_public"] == METHODS,
       middle.get("web") or middle.get("error", "")[-600:])
    rc, out, err = tenant.seed()
    ck("the seed runs on it, sets the reviewer's address and empties the one PIN hash, and says both",
       rc == 0 and f"sign-in address is now {REVIEWER}" in out
       and "emptied 1 PIN hashes left from before PIN sign-in was removed" in out
       and "added 0 channels, 0 messages, 0 leads, 0 tasks" in out, (err[-400:], out[-500:]))
    ck("the root half removes the PIN file", vds.seed.drop_old_pin_file(pin_file) is True and not pin_file.exists())
    now = ledger(tenant)
    print(f"    reviewer {was['reviewer']} -> {now['reviewer']}\n    old_pins {was['old_pins']} -> {now['old_pins']}")
    ck(f"after, read from the files: the reviewer signs in as {REVIEWER}, same role, still on",
       now["reviewer"] == {**was["reviewer"], "signin_address": REVIEWER}, now["reviewer"])
    ck("PIN hashes held 1 -> 0 (the columns are still there: dropping them is the migration's, and nothing "
       "needs it)", now["old_pins"] == {"columns": True, "held": 0}, now["old_pins"])
    grew = {"oauth_states"}   # one row per trip to Google: this script's own sign-in attempts, above
    rest = lambda led: {db: {t: c for t, c in tables.items() if t not in grew}  # noqa: E731
                        for db, tables in led["rows"].items()}
    ck("every table has the rows it had (only this script's own trips to Google were added)",
       rest(now) == rest(was) and all(rest(now).values()),
       {db: {t: (rows[db].get(t), c) for t, c in tables.items() if rows[db].get(t) != c}
        for db, tables in now["rows"].items()})
    got = ask(tenant, mock=True)
    if "error" in got:
        ck("the app answered", False, got["error"][-1500:])
        return
    ck("it now offers Google and Apple from the public side: exactly the file the iPhone test reads",
       got["methods_public"] == json.loads(FIXTURE.read_text()), got["methods_public"])
    ck("the reviewer's Google account signs in, in a browser and on a phone, and the old address does not",
       got["web"] == [200, "reviewer", "member", "Alex"] and got["phone"] == [True, "reviewer"]
       and got["others"][OLD_REVIEWER][:2] == [401, None], (got["web"], got["phone"], got["others"]))
    ck("a PIN is refused there too (410)", got["pin_web"][0] == 410 and got["pin_phone"][0] == 410,
       (got["pin_web"], got["pin_phone"]))


def real_tenant(tmp: pathlib.Path) -> None:
    print("\na real tenant: docs/tenants/eddie.yaml")
    manifest = yaml.safe_load((vdp.TENANTS / "eddie.yaml").read_text())
    ck("it is Google-only on the public side, through the front door, with Sign in with Apple on",
       manifest.get("signin") == "google" and manifest.get("oauth_front") == FRONT
       and manifest.get("apple_signin") == {"bundle_ids": ["com.34dev.jarvis"]} and "google" not in manifest)
    tenant = harness.TwoUser(tmp / "eddie", manifest)
    try:
        got = ask(tenant)
    finally:
        tenant.close()
    if "error" in got:
        ck("the app answered", False, got["error"][-1500:])
        return
    ck("its public side offers Google and Apple, no PIN and no passphrase", got["methods_public"] == METHODS,
       got["methods_public"])
    ck("Google sign-in start sends the browser to Google the same way, with its own slug on the state",
       to_google(got["google_start"], "eddie") == SIGNIN_ONLY, got["google_start"])
    ck("on the host its operator passphrase works as before", got["operator_host"] == [200, "operator"],
       got["operator_host"])
    ck("a PIN is refused there too (410)", got["pin_web"][0] == 410 and got["pin_phone"][0] == 410,
       (got["pin_web"], got["pin_phone"]))


def refusals(tmp: pathlib.Path, manifest: dict) -> None:
    print("\nrefusals")

    def lines(drop=(), **changes):
        changed = {k: v for k, v in {**manifest, **changes}.items() if k not in drop}
        err, sys.stderr = sys.stderr, open("/dev/null", "w")
        try:
            return pt.signin_lines(changed).splitlines()
        except SystemExit as exc:
            return f"refused: {exc}"
        finally:
            sys.stderr.close()
            sys.stderr = err

    here = lines()
    ck("the demo manifest renders each sign-in setting once, and no APP_GOOGLE line",
       isinstance(here, list) and all(here.count(ln) == 1 for ln in (
           "Environment=APP_SIGNIN=google", f"Environment=APP_OAUTH_FRONT={FRONT}",
           "Environment=APP_OPERATOR_ACCESS=host", "Environment=APP_APPLE_AUDIENCES=com.34dev.jarvis"))
       and not any("APP_GOOGLE=" in ln for ln in here), here)
    for label, drop, changes in (
            ("signin: pin", (), {"signin": "pin"}),
            ("signin: sometimes", (), {"signin": "sometimes"}),
            ("google: sometimes", (), {"google": "sometimes"}),
            ("operator_access: nowhere", (), {"operator_access": "nowhere"}),
            ("google: off with signin: google", (), {"google": False}),
            ("google: off and no apple_signin (nobody could sign in)", ("signin", "oauth_front", "apple_signin"),
             {"google": False})):
        answer = lines(drop, **changes)
        ck(f"the provisioner refuses `{label}`", str(answer).startswith("refused"), answer)
    apple_only = lines(("signin", "oauth_front"), google=False)
    ck("Google off with Sign in with Apple on is accepted: people sign in with Apple",
       isinstance(apple_only, list) and "Environment=APP_GOOGLE=off" in apple_only
       and "Environment=APP_APPLE_AUDIENCES=com.34dev.jarvis" in apple_only, apple_only)

    tenant = harness.TwoUser(tmp / "refusals", manifest)
    try:
        for label, env, why in (
                ("APP_SIGNIN=sometimes", {"APP_SIGNIN": "sometimes"}, "REFUSED: APP_SIGNIN must be google or unset"),
                ("APP_GOOGLE=sometimes", {"APP_GOOGLE": "sometimes"}, "REFUSED: APP_GOOGLE must be on or off"),
                ("APP_OPERATOR_ACCESS=nowhere", {"APP_OPERATOR_ACCESS": "nowhere"},
                 "REFUSED: APP_OPERATOR_ACCESS must be public or host"),
                ("APP_GOOGLE=off with APP_SIGNIN=google", {"APP_GOOGLE": "off"},
                 "REFUSED: APP_GOOGLE=off with APP_SIGNIN=google")):
            done = tenant.app(START, **EXTRA, **env)
            ck(f"the app does not start with {label}",
               done.returncode != 0 and why in done.stderr and "RESULT" not in done.stdout, done.stderr[-300:])
        plain = tenant.result(START, JARVIS_PLATFORM_SQLITE=str(tenant.private / "platform.sqlite"), **EXTRA)
        ck("and starts as the manifest sets it, saying nothing about a PIN setting",
           plain.get("started") is True and plain.get("said") == [], plain)
        legacy = tenant.result(START, JARVIS_PLATFORM_SQLITE=str(tenant.private / "platform.sqlite"), **EXTRA,
                               APP_SIGNIN="pin")
        ck("with APP_SIGNIN=pin left on a unit from before, it starts, offers no PIN, and says the setting is ignored",
           legacy.get("started") is True and (legacy.get("methods") or {}).get("pin") is False
           and len(legacy.get("said") or []) == 1 and "PIN sign-in was removed" in legacy["said"][0], legacy)
    finally:
        tenant.close()


def main() -> int:
    manifest = yaml.safe_load((vdp.TENANTS / "appreview.yaml").read_text())
    with tempfile.TemporaryDirectory(prefix="verify-demo-signin-") as tmp:
        tmp = pathlib.Path(tmp)
        tree, what, pinned = vdp.skills_tree(sys.argv[sys.argv.index("--skills") + 1], manifest["skills_origin_sha"], tmp)
        vds.SKILLS = str(tree)
        print(f"stamping {manifest['slug']} from {what}")
        ck("the skills tree is the commit the manifest pins", pinned, what)
        demo("layout", tmp, manifest, sandbox=False)
        demo("sandbox", tmp, manifest, sandbox=True)
        as_it_was(tmp, manifest)
        real_tenant(tmp)
        refusals(tmp, manifest)
    print(f"\n{vds.PASS} passed, {vds.FAIL} failed")
    return 0 if vds.FAIL == 0 and vds.PASS else 1


if __name__ == "__main__":
    sys.exit(main())
