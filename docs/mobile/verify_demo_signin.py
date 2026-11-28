#!/usr/bin/env python3
"""The App Review demo tenant offers the PIN and nothing else.

On the host, the tenant stamped from docs/tenants/appreview.yaml answered
GET /api/auth/methods with Google and the operator passphrase beside the PIN.
Nothing in the manifest asked for either. A two-user tenant is always given
the platform's Google client file, so the app took Google to be available;
and the operator passphrase was offered wherever the PIN was. Earlier tests
ran the app with an environment written by hand, without that client file,
and saw neither.

The manifest now says `google: off` and `operator_access: host`. This stamps
it the way the provisioner does (docs/platform/two_user_harness.py: the real
layout, the unit's own environment, the client file in place), seeds it with
scripts/seed_demo_tenant.py, and asks the app as the app unit, twice:

  layout   the tenant's paths and the unit's environment
  sandbox  the same as the unit's own user under the unit's mounts. Needs
           root or passwordless sudo; without it this part FAILS.

What it checks on the demo tenant:

  offered   from the public side the answer is exactly
            docs/mobile/fixtures/appreview_auth_methods.json, the file the
            iPhone app's test reads (DemoTenantSignInTests.swift)
  PIN       the reviewer signs in with the seeded PIN, in a browser and on a
            phone, from the public side; a wrong PIN does not
  operator  the passphrase is refused from the public side, right or wrong,
            with the same answer, counted and logged; on the host it works
  Google    nothing sends a browser to Google: sign-in start, the phone's
            sign-in page, connect start and the callback all answer with this
            tenant's own page; counted and logged; the inbox says there is no
            mailbox instead of offering to connect one
  starts    the start-up check still passes on this tree

And that the checks can fire:

  as found      the same manifest without the two lines: Google and the
                passphrase are offered and work, as ops saw on the host
  re-applied    that tenant, seeded and running as ops found it, is then
                given the manifest as it is now, the way --upgrade re-renders
                the units and re-applies ownership (the code swap, snapshot
                and restart are the host's and are not run here): it offers
                the PIN only, the reviewer's PIN is the same PIN, every row
                the seed wrote is still there, and a seed run after it adds
                nothing and shows no PIN. The before and after are read
                with docs/mobile/demo_tenant_ledger.py, the read-only script
                ops run on the host for the same comparison; it prints
                neither the PIN nor its hash and creates no file
  real tenant   docs/tenants/eddie.yaml still offers Google and still sends
                the browser to Google
  refusals      the provisioner refuses a misspelt value and `google: off`
                with `signin: google`; the app refuses to start on either

    --canary-open   the app ignores both settings; the demo checks must fail
    --canary-wipe   ownership is re-applied without keep_private, as on a
                    first stamp; the re-applied checks must fail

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
GOOGLE = "https://accounts.google.com/"

ASK = r'''
import io, json, logging, os, sys
buf = io.StringIO()
logging.basicConfig(stream=buf, level=logging.INFO)
from fastapi.testclient import TestClient
from app import config, inbox, threads
if os.environ.get("VERIFY_CANARY") == "open":
    config.google_off = lambda: False
    config.operator_host_only = lambda: False
import app.main as main

PUBLIC = {"x-forwarded-for": "203.0.113.9"}
ORIGIN = os.environ["APP_PUBLIC_ORIGIN"]
PASS = os.environ["APP_PASSPHRASE"]
pin = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] != "-" else None
out = {"uid": os.getuid(), "env": {k: os.environ.get(k) for k in ("APP_GOOGLE", "APP_OPERATOR_ACCESS", "APP_SIGNIN")},
       "client_file": bool(config.oauth_client_path())}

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

NAMES = ("signin_operator_refused_public", "google_off_refused", "app_start_google_off_refused")
before = {n: counter(n) for n in NAMES}

with client() as c:
    out["methods_public"] = c.get("/api/auth/methods", headers=PUBLIC).json()
    out["methods_host"] = c.get("/api/auth/methods").json()
    out["people"] = [p["name"] for p in c.get("/api/people", headers=PUBLIC).json()["people"]]

if pin:
    with client() as c:
        out["pin_wrong"] = brief(c.post("/api/login", headers=PUBLIC, json={"person_key": "reviewer", "pin": "aaaa-bbbb-cccc"}))
        out["after_wrong"] = c.get("/api/session", headers=PUBLIC).status_code
        r = c.post("/api/login", headers=PUBLIC, json={"person_key": "reviewer", "pin": pin})
        out["pin_web"] = [r.status_code, r.json().get("person_key"), r.json().get("role")]
        who = c.get("/api/session", headers=PUBLIC)
        out["session"] = [who.status_code, who.json().get("person_key"), who.json().get("display_name")]
        out["connect_signed_in"] = brief(c.get("/api/google/connect/start", headers=PUBLIC))
        out["connection"] = c.get("/api/google/connection", headers=PUBLIC).json().get("status")
    with client() as c:
        r = c.post("/api/app/login", headers=PUBLIC,
                   json={"person_key": "reviewer", "pin": pin, "device_name": "Review iPhone", "platform": "ios"})
        body = r.json()
        out["pin_phone"] = [r.status_code, body.get("person_key"), bool(body.get("access_token"))]
        if body.get("access_token"):
            who = c.get("/api/session", headers={**PUBLIC, "Authorization": "Bearer " + body["access_token"]})
            out["phone_session"] = [who.status_code, who.json().get("person_key")]

with client() as c:
    out["operator_public"] = brief(c.post("/api/login", headers=PUBLIC, json={"passphrase": PASS}))
    out["operator_public_session"] = c.get("/api/session", headers=PUBLIC).status_code
    out["operator_public_wrong"] = brief(c.post("/api/login", headers=PUBLIC, json={"passphrase": "not-the-passphrase"}))
with client() as c:
    r = c.post("/api/login", json={"passphrase": PASS})
    out["operator_host"] = [r.status_code, r.json().get("role")]

with client() as c:
    out["google_start"] = brief(c.get("/api/auth/google/start", headers=PUBLIC))
    out["google_start_cookies"] = sorted(c.cookies.keys())
    out["app_start"] = brief(c.get("/app/start", headers=PUBLIC,
                                   params={"challenge": "A" * 43, "redirect": "jarvis://auth"}))
    out["callback"] = brief(c.get("/oauth/callback", headers=PUBLIC, params={"code": "x", "state": "y"}))

box = inbox.snapshot()
out["inbox"] = [box.get("status"), box.get("notice")]
out["counters"] = {n: counter(n) - before[n] for n in NAMES}
out["log"] = [ln for ln in buf.getvalue().splitlines() if "refused" in ln]
print("RESULT " + json.dumps(out))
'''

START = "import app.main\nprint('RESULT {\"started\": true}')\n"

EXTRA = {"JARVIS_SWITCH_SENTINEL": "off"}


def ask(tenant, pin=None):
    return tenant.result(ASK, pin or "-", VERIFY_CANARY=CANARY,
                         JARVIS_PLATFORM_SQLITE=str(tenant.private / "platform.sqlite"), **EXTRA)


def ledger(tenant) -> dict:
    """What docs/mobile/demo_tenant_ledger.py prints for this tenant: rows per
    table and the reviewer's PIN fingerprint, read from the files."""
    return ledger_mod.read(tenant.root)


def stored_hash(tenant) -> str:
    con = ledger_mod._open(pathlib.Path(tenant.env["app"]["JARVIS_ACCOUNTS_DB"]))
    try:
        return con.execute("SELECT pin_hash FROM accounts WHERE person_key='reviewer'").fetchone()[0] or ""
    finally:
        con.close()


def ledger_script(tenant, pin_path: pathlib.Path):
    """The script itself, the way a person runs it. (exit code, parsed output or stderr)."""
    done = subprocess.run([sys.executable, str(HERE / "demo_tenant_ledger.py"), "--root", str(tenant.root),
                           "--pin-file", str(pin_path)], capture_output=True, text=True, timeout=60)
    return done.returncode, (json.loads(done.stdout) if done.returncode == 0 else done.stderr)


def to_google(answer) -> bool:
    return answer[0] in (302, 307) and str(answer[1] or "").startswith(GOOGLE)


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
        rc, _, err, pin = tenant.seed()
        ck("the seed runs as the app unit and mints the reviewer's PIN", rc == 0 and bool(pin), err[-600:])
        again = tenant.seed()
        ck("run again, the seed shows no PIN: the first one stands", again[0] == 0 and again[3] is None, again[2][-600:])
        got = ask(tenant, pin)
    finally:
        tenant.close()
    if "error" in got:
        ck("the app answered", False, got["error"][-1500:])
        return
    env = tenant.env["app"]
    ck("the unit carries APP_GOOGLE=off and APP_OPERATOR_ACCESS=host, is not Google-only, and still has the "
       "platform's Google client file (as every two-user tenant does)",
       env.get("APP_GOOGLE") == "off" and env.get("APP_OPERATOR_ACCESS") == "host" and "APP_SIGNIN" not in env
       and got["env"] == {"APP_GOOGLE": "off", "APP_OPERATOR_ACCESS": "host", "APP_SIGNIN": None}
       and got["client_file"] is True, (got["env"], got["client_file"]))
    if sandbox:
        ck("the app ran as the unit's own user", got["uid"] == int(tenant.names["app_user"]), got["uid"])

    fixture = json.loads(FIXTURE.read_text())
    ck("from the public side the tenant offers the PIN and nothing else: exactly the file the iPhone test reads",
       got["methods_public"] == fixture == {"pin": True, "passphrase": False, "google": False, "apple": False},
       (got["methods_public"], fixture))
    ck("on the host the operator passphrase is offered; Google is not there either",
       got["methods_host"] == {"pin": True, "passphrase": True, "google": False, "apple": False}, got["methods_host"])
    ck("the reviewer is on the list of people to choose from, as Alex", "Alex" in got["people"], got["people"])

    ck("a wrong PIN is refused (401) and signs nobody in",
       got["pin_wrong"][0] == 401 and got["after_wrong"] == 401, (got["pin_wrong"], got["after_wrong"]))
    ck("the seeded PIN signs the reviewer in from the public side, in a browser",
       got["pin_web"] == [200, "reviewer", "member"] and got["session"][:2] == [200, "reviewer"]
       and got["session"][2] == "Alex", (got["pin_web"], got["session"]))
    ck("and on a phone (POST /api/app/login), which gets a token that works",
       got["pin_phone"] == [200, "reviewer", True] and got.get("phone_session") == [200, "reviewer"],
       (got["pin_phone"], got.get("phone_session")))

    said = "Operator access is not available on this address."
    ck("the operator passphrase, typed correctly from the public side, is refused (403) and signs nobody in",
       got["operator_public"] == [403, None, said] and got["operator_public_session"] == 401,
       (got["operator_public"], got["operator_public_session"]))
    ck("a wrong passphrase gets the same answer, so the public side cannot be used to guess it",
       got["operator_public_wrong"] == got["operator_public"], got["operator_public_wrong"])
    ck("on the host the passphrase still signs the operator in", got["operator_host"] == [200, "operator"],
       got["operator_host"])
    ck("both refusals were counted (signin_operator_refused_public +2) and logged",
       got["counters"]["signin_operator_refused_public"] == 2
       and sum("operator passphrase attempt from the public side was refused" in ln for ln in got["log"]) == 2,
       (got["counters"], got["log"]))

    page = "This Jarvis does not use Google"
    ck("Google sign-in start answers with this tenant's own page (404), sends the browser nowhere and sets no cookie",
       got["google_start"][0] == 404 and got["google_start"][1] is None and page in got["google_start"][2]
       and got["google_start_cookies"] == [], (got["google_start"], got["google_start_cookies"]))
    ck("the phone's sign-in page says the same, with no redirect",
       got["app_start"][0] == 404 and got["app_start"][1] is None and page in got["app_start"][2], got["app_start"])
    ck("connecting a Google account, signed in as the reviewer, is refused the same way",
       got["connect_signed_in"][0] == 404 and got["connect_signed_in"][1] is None
       and page in got["connect_signed_in"][2] and got["connection"] == "disconnected",
       (got["connect_signed_in"], got["connection"]))
    ck("so is Google's callback", got["callback"][0] == 404 and page in str(got["callback"][2]), got["callback"])
    ck("each was counted (google_off_refused +3, app_start_google_off_refused +1) and logged",
       got["counters"]["google_off_refused"] == 3 and got["counters"]["app_start_google_off_refused"] == 1
       and sum("Google is off on this tenant" in ln for ln in got["log"]) == 3, (got["counters"], got["log"]))
    ck("the inbox says there is no mailbox here; it does not ask anyone to connect one",
       got["inbox"][0] == "unavailable" and "Google is not set up for this team" in str(got["inbox"][1]), got["inbox"])


def as_found(tmp: pathlib.Path, manifest: dict) -> None:
    print("\nas ops found it: the same manifest without `google: off` and `operator_access: host`")
    before = copy.deepcopy(manifest)
    ck("the demo manifest has both lines to take out",
       before.pop("google", None) is False and before.pop("operator_access", None) == "host")
    tenant = harness.TwoUser(tmp / "as-found", before)
    try:
        rc, _, err, pin = tenant.seed()
        got = ask(tenant, pin)
        if "error" in got or rc != 0:
            ck("the app answered", False, (got.get("error", "")[-1500:], err[-400:]))
            return
        found(got)
        reapplied(tenant, manifest, pin)
    finally:
        tenant.close()


def found(got: dict) -> None:
    ck("the unit has neither setting", got["env"] == {"APP_GOOGLE": None, "APP_OPERATOR_ACCESS": None, "APP_SIGNIN": None},
       got["env"])
    ck("the public side is offered Google and the operator passphrase beside the PIN: what the host showed",
       got["methods_public"] == {"pin": True, "passphrase": True, "google": True, "apple": False}, got["methods_public"])
    ck("the passphrase signs an operator in from the public side",
       got["operator_public"][0] == 200 and got["operator_public_session"] == 200, got["operator_public"])
    ck("Google sign-in start sends the browser to Google", to_google(got["google_start"]), got["google_start"])
    ck("the phone's sign-in page heads for Google sign-in",
       got["app_start"][:2] == [302, "/api/auth/google/start"], got["app_start"])
    ck("connecting a Google account sends the browser to Google", to_google(got["connect_signed_in"]),
       got["connect_signed_in"])
    ck("the inbox offers to connect a mailbox", got["inbox"][0] == "disconnected", got["inbox"])
    ck("nothing was counted as refused", not any(got["counters"].values()), got["counters"])
    ck("the reviewer's PIN works there too", got["pin_web"] == [200, "reviewer", "member"], got["pin_web"])


def reapplied(tenant, manifest: dict, pin: str) -> None:
    print("\nre-applied: that tenant, with its data, given the manifest as it is now")
    was = ledger(tenant)
    rows = was["rows"]
    ck("before: the seed's rows are there (the reviewer's account, channels and messages, leads, tasks) "
       "and the reviewer has a PIN",
       rows["accounts"].get("accounts", 0) >= 1 and rows["threads"].get("messages", 0) > 0
       and rows["leads"].get("leads", 0) >= 8 and rows["tasks"].get("tasks", 0) >= 8
       and was["reviewer"]["pin_set"] is True and was["reviewer"]["role"] == "member"
       and len(was["reviewer"]["pin_fingerprint"]) == 16, was)
    dbs = [tenant.root / rel for rel in ledger_mod.DATABASES.values()]
    beside = lambda: sorted(f.name for d in {p.parent for p in dbs} for f in d.iterdir()  # noqa: E731
                            if f.name.startswith(tuple(p.name for p in dbs)))
    stand_in = tenant.root.parent / "reviewer-pin.txt"
    stand_in.write_text(pin + "\n")
    stand_in.chmod(0o600)
    rc, printed = ledger_script(tenant, stand_in)
    text = json.dumps(printed)
    ck("demo_tenant_ledger.py, run the way a person runs it, prints the same, says the PIN file is there, "
       "and prints neither the PIN nor its stored hash",
       rc == 0 and {k: printed[k] for k in ("rows", "reviewer")} == was
       and printed["pin_file"]["exists"] is True and printed["pin_file"]["mode"] == "-rw-------"
       and pin not in text and stored_hash(tenant) not in text and len(stored_hash(tenant)) > 20, printed)
    # The app's databases are in WAL mode. A plain read-only open of one with
    # no -shm creates a -shm and a -wal owned by the reader; on a host that is
    # root, and the app could not write them afterwards.
    for path in dbs:   # what the app's last clean close does: fold the -wal in and remove both
        con = sqlite3.connect(path)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
    rc, quiet = ledger_script(tenant, stand_in)
    ck("with the app stopped (no -wal, no -shm) it reads the same and creates no file beside a database",
       rc == 0 and {k: quiet[k] for k in ("rows", "reviewer")} == was and beside() == sorted(p.name for p in dbs),
       beside())
    plain = sqlite3.connect(f"file:{dbs[0]}?mode=ro", uri=True)
    plain.execute("SELECT COUNT(*) FROM accounts").fetchone()
    plain.close()
    ck("a plain read-only open does create them (the check above can fail)",
       f"{dbs[0].name}-shm" in beside(), beside())
    sqlite3.connect(dbs[0]).close()   # a writer's clean close removes them again
    rc = subprocess.run([sys.executable, str(HERE / "demo_tenant_ledger.py"), "--root", str(tenant.root / "hermes")],
                        capture_output=True, text=True).returncode
    ck("pointed at a directory that is not a tenant's, it refuses", rc == 2, rc)
    tenant.reapply(manifest, keep_private=CANARY != "wipe")
    env = tenant.env["app"]
    ck("the unit is rendered again with both settings",
       env.get("APP_GOOGLE") == "off" and env.get("APP_OPERATOR_ACCESS") == "host", env)
    got = ask(tenant, pin)
    if "error" in got:
        ck("the app answered", False, got["error"][-1500:])
        return
    ck("it now offers the PIN and nothing else from the public side",
       got["methods_public"] == json.loads(FIXTURE.read_text()), got["methods_public"])
    ck("the PIN minted before still signs the reviewer in, in a browser and on a phone",
       got.get("pin_web") == [200, "reviewer", "member"] and got.get("pin_phone") == [200, "reviewer", True],
       (got.get("pin_web"), got.get("pin_phone")))
    now = ledger(tenant)
    ck("the reviewer's stored PIN is the one from before (same fingerprint, same role, not disabled)",
       now["reviewer"] == was["reviewer"], (was["reviewer"], now["reviewer"]))
    grew = {"app_devices"}   # the phone sign-in this script just made
    rest = lambda led: {db: {t: c for t, c in tables.items() if t not in grew}  # noqa: E731
                        for db, tables in led["rows"].items()}
    ck("every table has the rows it had (read from the files by this script; only this script's own "
       "phone sign-in was added)", rest(now) == rest(was) and all(rest(now).values()),
       {db: {t: (rows[db].get(t), c) for t, c in tables.items() if rows[db].get(t) != c}
        for db, tables in now["rows"].items()})
    rc, out, err, shown = tenant.seed()
    ck("a seed run after it adds nothing and shows no PIN",
       rc == 0 and shown is None and ledger(tenant) == now, (rc, err[-400:]))


def real_tenant(tmp: pathlib.Path) -> None:
    print("\na real tenant: docs/tenants/eddie.yaml")
    manifest = yaml.safe_load((vdp.TENANTS / "eddie.yaml").read_text())
    ck("it sets neither `google` nor `operator_access`", "google" not in manifest and "operator_access" not in manifest)
    tenant = harness.TwoUser(tmp / "eddie", manifest)
    try:
        got = ask(tenant)
    finally:
        tenant.close()
    if "error" in got:
        ck("the app answered", False, got["error"][-1500:])
        return
    ck("its public side still offers Google, and only Google (signin: google)",
       got["methods_public"]["google"] is True and got["methods_public"]["pin"] is False
       and got["methods_public"]["passphrase"] is False, got["methods_public"])
    ck("Google sign-in start still sends the browser to Google", to_google(got["google_start"]), got["google_start"])
    ck("on the host its operator passphrase works as before", got["operator_host"] == [200, "operator"],
       got["operator_host"])


def refusals(tmp: pathlib.Path, manifest: dict) -> None:
    print("\nrefusals")

    def lines(**changes):
        changed = {**manifest, **changes}
        try:
            return pt.signin_lines(changed).splitlines()
        except SystemExit as exc:
            return f"refused: {exc}"

    here = lines()
    ck("the demo manifest renders exactly the two settings, each once",
       isinstance(here, list) and here.count("Environment=APP_GOOGLE=off") == 1
       and here.count("Environment=APP_OPERATOR_ACCESS=host") == 1
       and not any("APP_SIGNIN" in ln or "APP_APPLE" in ln for ln in here), here)
    plain = lines(google="on", operator_access="public")
    ck("spelt out as on and public, neither line is written",
       isinstance(plain, list) and not any("APP_GOOGLE" in ln or "APP_OPERATOR_ACCESS" in ln for ln in plain), plain)
    ck("`google: \"off\"` as a string reads the same as a bare off",
       lines(google="off") == here, lines(google="off"))
    for label, changes in (("google: sometimes", {"google": "sometimes"}),
                           ("operator_access: nowhere", {"operator_access": "nowhere"}),
                           ("google: off with signin: google", {"signin": "google"})):
        answer = lines(**changes)
        ck(f"the provisioner refuses `{label}`", str(answer).startswith("refused"), answer)

    tenant = harness.TwoUser(tmp / "refusals", manifest)
    try:
        for label, env, why in (
                ("APP_GOOGLE=sometimes", {"APP_GOOGLE": "sometimes"}, "REFUSED: APP_GOOGLE must be on or off"),
                ("APP_OPERATOR_ACCESS=nowhere", {"APP_OPERATOR_ACCESS": "nowhere"},
                 "REFUSED: APP_OPERATOR_ACCESS must be public or host"),
                ("APP_GOOGLE=off with APP_SIGNIN=google", {"APP_SIGNIN": "google"}, "REFUSED: APP_GOOGLE=off with APP_SIGNIN=google")):
            done = tenant.app(START, **EXTRA, **env)
            ck(f"the app does not start with {label}",
               done.returncode != 0 and why in done.stderr and "RESULT" not in done.stdout, done.stderr[-300:])
        done = tenant.app(START, **EXTRA)
        ck("and starts as the manifest sets it", done.returncode == 0 and "RESULT" in done.stdout, done.stderr[-300:])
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
        as_found(tmp, manifest)
        real_tenant(tmp)
        refusals(tmp, manifest)
    print(f"\n{vds.PASS} passed, {vds.FAIL} failed")
    return 0 if vds.FAIL == 0 and vds.PASS else 1


if __name__ == "__main__":
    sys.exit(main())
