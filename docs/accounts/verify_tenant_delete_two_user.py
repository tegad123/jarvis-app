#!/usr/bin/env python3
"""Team deletion on a tenant laid out the way the provisioner lays one out.

docs/accounts/verify_tenant_delete.py proves who may delete and that a
failure rolls back, on a tenant whose every store is under one directory. A
provisioned two-user tenant is not laid out like that, and on it "Delete this
team" refused: every start logged

    tenant_delete: could not read paths during reconcile

because the app's accounts and threads databases are in /opt/<slug>/app-private
and the deletion only allowed databases under HERMES_HOME. Behind that were
two more things the unit does that the deletion did not survive: its writable
directories are separate mounts (a file cannot be renamed from one into
another), and its settings files are read-only to it.

This stamps docs/tenants/appreview.yaml (docs/platform/two_user_harness.py)
and runs the deletion as the app unit, twice:

  layout   the tenant's paths and the unit's environment, everything owned by
           the user running this
  sandbox  the same, as the unit's own user, with the tree read-only except
           the unit's ReadWritePaths, each of those its own mount
           (docs/platform/unit_sandbox.py). Needs root or passwordless sudo;
           without it this part FAILS, it is not skipped.

What it checks, in both:

  start      the app starts without the error above
  before     a member cannot delete; the owner is told what will go and what
             will stay. People sign in with Google (the app's own stand-in
             for it: APP_GOOGLE_OAUTH_MOCK=1 is added to the unit's
             environment, the one thing here a stamped tenant does not have)
  interrupt  files set aside by a deletion that never finished are put back
             at the next start
  failure    a deletion that fails after setting files aside deletes nothing
  delete     the owner confirms with a fresh Google sign-in that carries a
             sign-in time, and a PIN in its place is refused (410) and
             deletes nothing; the deletion empties the four databases and removes
             attachments, voice spool, feed, team file and follow-up state;
             nothing set aside is left on the disk; the answer names what
             stays: the platform tables (the app's database role cannot
             delete), and in the sandbox the settings files
  after      sign-in is off, also after a restart, also after the agent has
             written a row to a database it shares with the app
  ledger     the same read again from the files by this script, not by the app

Not here: Postgres. The platform tables are a SQLite file with DELETE refused
on every table, as the app's Postgres role is refused; Sentinel is switched
off so the app starts without that database.

Canaries, each of which must turn checks red:

    --canary-layout   the unit as it was before the fix (no JARVIS_TENANT_HOME)
    --canary-trash    files are moved into one trash directory, as before
    --canary-done     the closure marker is never stamped done

    LT_PYTHONPATH=/path/to/site-packages python3 docs/accounts/verify_tenant_delete_two_user.py --skills DIR
"""
import importlib.util
import json
import pathlib
import sqlite3
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
APP_ROOT = HERE.parent.parent

if "--skills" not in sys.argv:
    sys.exit("usage: verify_tenant_delete_two_user.py --skills DIR   (a clone of the skills repository)")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


harness = _load("two_user_harness", APP_ROOT / "docs" / "platform" / "two_user_harness.py")
vdp, vds, ck = harness.vdp, harness.vds, harness.ck

import yaml  # noqa: E402

CANARY = next((a[len("--canary-"):] for a in sys.argv if a.startswith("--canary-")), "")

PREAMBLE = r'''
import errno, io, json, logging, os, sqlite3, sys
from pathlib import Path
sys.path.insert(0, os.environ["VERIFY_DOCS"])
import signin_mock
CANARY = os.environ.get("VERIFY_CANARY", "")
if CANARY == "layout":
    os.environ.pop("JARVIS_TENANT_HOME", None)
buf = io.StringIO()
logging.basicConfig(stream=buf, level=logging.INFO)
from fastapi.testclient import TestClient
from app import accounts, attachments, leads_store, tasks_store, tenant_delete, threads
import app.main as main
if CANARY == "trash":
    tenant_delete._staged_name = lambda path: tenant_delete._closure_dir() / ("was-" + path.name)
if CANARY == "done":
    tenant_delete._tombstone_done = lambda tomb: False

env = os.environ
hermes = Path(env["HERMES_HOME"])
state = hermes / "state"
shared = Path(env["JARVIS_IDENTITY_CONFIG"]).parent
private = accounts.DB_PATH.parent
att = attachments.DATA_DIR
spool = Path(env["JARVIS_TRANSCRIBE_SPOOL"])
feed = Path(env["JARVIS_ACTIVITY_FEED"])
team = Path(env["JARVIS_TEAM_FILE"])
platform = Path(env["JARVIS_PLATFORM_SQLITE"])
tomb = state / "closure" / "tombstone.json"
DBS = {"accounts": accounts.DB_PATH, "leads": leads_store.DB_PATH, "tasks": tasks_store.DB_PATH,
       "threads": threads.DB_PATH, "platform": platform}
FILES = {"attachment": att / "note.txt", "spool": spool / "audio.bin", "feed": feed, "team": team,
         "lead_state": private / "lead_followup_state.json", "lead_lock": private / "lead_followup_state.lock",
         "text_state": private / "text_followup_state.json"}
SETTINGS = {name: shared / name for name in ("identity.json", "runtime.json", "channels.json")}

def counts(path):
    if not Path(path).is_file():
        return 0
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    n = 0
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        n += con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    con.close()
    return n

def people():
    con = sqlite3.connect(f"file:{accounts.DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    finally:
        con.close()

def ledger():
    return {"rows": {k: counts(v) for k, v in DBS.items()}, "people": people(),
            "files": {k: v.exists() for k, v in FILES.items()},
            "settings": {k: v.exists() for k, v in SETTINGS.items()},
            "set_aside": sorted(str(p.name) for d in (private, state, att.parent, shared, state / "closure")
                                if d.is_dir() for p in d.iterdir()
                                if p.name.endswith(".team-deleted") or p.name.startswith("was-") or p.name == "staged.json"),
            "marker": tomb.read_text().strip() if tomb.is_file() else None}

def log_lines():
    return [ln for ln in buf.getvalue().splitlines() if "tenant_delete" in ln]

PUBLIC = {"x-forwarded-for": "203.0.113.9"}
HDR = {"X-Jarvis-Confirm": "delete-tenant", **PUBLIC}
out = {"uid": os.getuid()}
EMAILS = {"owner": "morgan@maplestreet.invalid", "reviewer": "appreview@34dev.com"}

def login(c, who):
    """Google signs `who` in, from the public side. The status of /api/session after."""
    c.cookies.clear()
    signin_mock.google_signin(c, EMAILS[who], headers=PUBLIC)
    r = c.get("/api/session", headers=PUBLIC)
    return r.status_code if r.status_code != 200 or r.json().get("person_key") == who else 0

def proof(c):
    """A fresh Google sign-in as the owner, for deleting the team."""
    got = signin_mock.google_confirm(c, EMAILS["owner"], "team-deletion", headers=PUBLIC)
    return got.get("proof") or "", got
'''

DELETE = PREAMBLE + r'''
def tries(fn):
    try:
        fn()
        return "ok"
    except OSError as exc:
        return errno.errorcode.get(exc.errno, str(exc.errno))

# What kind of place this process is in.
probe = private / "probe.txt"
probe.write_text("x")
out["place"] = {
    "write_settings": tries(lambda: (shared / "probe.txt").write_text("x")),
    "move_between_writable_dirs": tries(lambda: probe.rename(state / "probe.txt")),
    "read_agent_env": tries(lambda: (hermes / ".env").read_text()),
    "accounts_db_under_hermes": hermes in accounts.DB_PATH.parents,
    "attachments_under_hermes": hermes in att.parents,
}
for p in (probe, state / "probe.txt", shared / "probe.txt"):
    try:
        p.unlink()
    except OSError:
        pass

for key, role in (("owner", "owner"), ("reviewer", "member")):
    accounts.add(key, role)
    accounts.set_email(key, EMAILS[key])
lead = leads_store.create("Two-user lead", owner_person="reviewer", emit=False)
tasks_store.create("Two-user task", created_by="jarvis")
tc = threads._ensure()
tc.execute("INSERT INTO threads (thread_id, name, created_by, created_at) VALUES ('t2','Chat','user','2026-01-01T00:00:00+00:00')")
tc.execute("INSERT INTO messages (thread_id, role, content, ts) VALUES ('t2','user','hello','2026-01-01T00:00:00+00:00')")
tc.commit()
att.mkdir(parents=True, exist_ok=True)
spool.mkdir(parents=True, exist_ok=True)
for name, path in FILES.items():
    with open(path, "a") as fh:
        fh.write('{"seeded": "%s"}\n' % name)

# Stands for the tenant's Postgres database: the app's role there may not delete.
con = sqlite3.connect(platform)
for name in tenant_delete.PLATFORM_TABLES:
    con.execute(f"CREATE TABLE {name} (detail text)")
    con.execute(f"INSERT INTO {name} (detail) VALUES ('platform row')")
    con.execute(f"CREATE TRIGGER {name}_no_delete BEFORE DELETE ON {name} "
                f"BEGIN SELECT RAISE(ABORT, 'permission denied for table {name}'); END")
con.commit()
con.close()
out["seeded"] = ledger()

with TestClient(main.app, base_url="https://appreview.test") as c:
    out["start_log"] = log_lines()
    out["member"] = [login(c, "reviewer"), c.get("/api/account/tenant-deletion", headers=PUBLIC).status_code,
                     c.post("/api/account/tenant-deletion/challenge", headers=HDR).status_code]
    out["owner_login"] = login(c, "owner")
    told = c.get("/api/account/tenant-deletion", headers=PUBLIC)
    out["told"] = [told.status_code, told.json()]

    # A deletion that set files aside and then the process died: nothing was
    # committed, there is no marker, and the next start has to put them back.
    try:
        tenant_delete._stage_files(tenant_delete._layout())
        out["interrupted"] = ledger()
        tenant_delete.reconcile()
        out["interrupted_put_back"] = ledger()
    except Exception as exc:
        out["interrupted"] = out["interrupted_put_back"] = {"error": f"{type(exc).__name__}: {exc}"}

    ch = c.post("/api/account/tenant-deletion/challenge", headers=HDR)
    body = ch.json() if ch.status_code == 200 else {}
    out["challenge"] = [ch.status_code, body.get("phrase") or body.get("detail")]
    (state / "closure").mkdir(parents=True, exist_ok=True)
    (state / "closure" / "failpoint").write_text("after_stage")
    with_pin = c.post("/api/account/tenant-deletion", headers=HDR,
                      json={"confirm": body.get("phrase", ""), "pin": "aaaa-bbbb-cccc", "nonce": body.get("nonce", "")})
    no_proof = c.post("/api/account/tenant-deletion", headers=HDR,
                      json={"confirm": body.get("phrase", ""), "nonce": body.get("nonce", "")})
    out["unconfirmed"] = [with_pin.status_code, no_proof.status_code]
    out["after_unconfirmed"] = ledger()
    fresh, said = proof(c)
    out["proof"] = {k: (bool(v) if k == "proof" else v) for k, v in said.items()}
    failed = c.post("/api/account/tenant-deletion", headers=HDR,
                    json={"confirm": body.get("phrase", ""), "google_proof": fresh, "nonce": body.get("nonce", "")})
    out["failed"] = [failed.status_code, failed.json().get("detail")]
    out["after_failed"] = ledger()
    (state / "closure" / "failpoint").unlink(missing_ok=True)

    ch = c.post("/api/account/tenant-deletion/challenge", headers=HDR)
    body = ch.json() if ch.status_code == 200 else {}
    spent = c.post("/api/account/tenant-deletion", headers=HDR,
                   json={"confirm": body.get("phrase", ""), "google_proof": fresh, "nonce": body.get("nonce", "")})
    out["spent_proof"] = [spent.status_code, ledger()]
    ch = c.post("/api/account/tenant-deletion/challenge", headers=HDR)
    body = ch.json() if ch.status_code == 200 else {}
    fresh, _ = proof(c)
    done = c.post("/api/account/tenant-deletion", headers=HDR,
                  json={"confirm": body.get("phrase", ""), "google_proof": fresh, "nonce": body.get("nonce", "")})
    out["done"] = [done.status_code, done.json()]
    out["after"] = ledger()
    out["session"] = c.get("/api/session", headers=PUBLIC).status_code
    start = c.get("/api/auth/google/start", headers=PUBLIC, follow_redirects=False)
    out["google_after"] = [start.status_code, start.json().get("detail") if start.status_code == 401 else None,
                           login(c, "owner")]
    out["after_google"] = ledger()
    signin = c.post("/api/login", headers=PUBLIC, json={"passphrase": env["APP_PASSPHRASE"]})
    out["signin"] = [signin.status_code, signin.json().get("detail")]
    out["delete_log"] = log_lines()

# What the agent can still do on a provisioned tenant: it shares this database.
con = sqlite3.connect(leads_store.DB_PATH)
con.execute("CREATE TABLE IF NOT EXISTS written_later (note text)")
con.execute("INSERT INTO written_later (note) VALUES ('a row the agent wrote after the team was deleted')")
con.commit()
con.close()
print("RESULT " + json.dumps(out))
'''

RESTART = PREAMBLE + r'''
with TestClient(main.app, base_url="https://appreview.test") as c:
    out["start_log"] = log_lines()
    out["later_rows"] = counts(leads_store.DB_PATH)
    start = c.get("/api/auth/google/start", headers=PUBLIC, follow_redirects=False)
    out["google_after"] = [start.status_code, start.json().get("detail") if start.status_code == 401 else None,
                           login(c, "owner")]
    signin = c.post("/api/login", headers=PUBLIC, json={"passphrase": env["APP_PASSPHRASE"]})
    out["signin"] = [signin.status_code, signin.json().get("detail")]
    operator = c.post("/api/login", json={"passphrase": env["APP_PASSPHRASE"]})
    out["operator"] = operator.status_code
    out["after"] = ledger()
print("RESULT " + json.dumps(out))
'''

def same(now: dict, was: dict) -> bool:
    """The ledger is what it was. The threads database also holds the app's
    counters, and the accounts database one row per trip to Google; both only
    grow, so those two counts may be higher. The people in the accounts
    database are counted on their own and must be the same."""
    if "error" in now:
        return False
    grows = ("threads", "accounts")
    rest = lambda led: {k: v for k, v in led["rows"].items() if k not in grows}  # noqa: E731
    return rest(now) == rest(was) and all(now["rows"][k] >= was["rows"][k] for k in grows) \
        and all(now[k] == was[k] for k in ("people", "files", "settings", "set_aside", "marker"))


GONE = {"attachment", "spool", "feed", "team", "lead_state", "lead_lock", "text_state"}
OLD_ERROR = "could not read paths during reconcile"
REFUSED = "team deletion will be refused"


def tables(path: pathlib.Path) -> dict:
    """{table: rows} for every table that has any."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        out = {name: con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for (name,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name != 'sqlite_sequence'").fetchall()}
        if out.get("threads"):
            out["threads"] = sorted(r[0] for r in con.execute("SELECT thread_id FROM threads"))
        return {k: v for k, v in out.items() if v}
    finally:
        con.close()


# What a start writes to the threads database with no team in it: its own
# counters, and the empty "Ask Jarvis" line it makes on first use.
APP_OWN = {"counters", "counter_days"}


def one(label: str, tmp: pathlib.Path, demo: dict, sandbox: bool) -> None:
    print(f"\n{label}")
    try:
        tenant = harness.TwoUser(tmp / label, demo, sandbox=sandbox)
    except PermissionError as exc:
        ck("the unit's sandbox can be built here (root, or sudo that asks no password)", False, exc)
        return
    env = tenant.app_env()
    extra = {"JARVIS_SWITCH_SENTINEL": "off", "JARVIS_PLATFORM_SQLITE": str(tenant.private / "platform.sqlite"),
             "JARVIS_TENANT_DELETE_TEST": "1", "VERIFY_CANARY": CANARY,
             # Nothing here can reach Google. A stamped tenant's start-up check refuses this setting.
             "APP_GOOGLE_OAUTH_MOCK": "1", "VERIFY_DOCS": str(APP_ROOT / "docs")}
    try:
        got = tenant.result(DELETE, **extra)
        again = tenant.result(RESTART, **extra) if "error" not in got else {}
    finally:
        tenant.close()
    if "error" in got:
        ck("the deletion ran to the end of its script", False, got["error"][-1500:])
        return
    place = got["place"]
    print(f"    as uid {got['uid']}: settings {place['write_settings']}, a move between writable directories "
          f"{place['move_between_writable_dirs']}, the agent's secrets {place['read_agent_env']}")

    ck("the tenant is laid out as a provisioned one: accounts and attachments are not under HERMES_HOME, "
       "and the unit names the tenant's directory",
       place["accounts_db_under_hermes"] is False and place["attachments_under_hermes"] is False
       and env.get("JARVIS_TENANT_HOME") == str(tenant.root)
       and env.get("JARVIS_ACCOUNTS_DB") == str(tenant.private / "jarvis_accounts.db")
       and env.get("JARVIS_ATTACHMENTS_DIR") == str(tenant.data / "attachments"), place)
    if sandbox:
        ck("the app runs as the unit's user: it cannot write its settings (read-only), cannot move a file "
           "from one writable directory into another (separate mounts), and cannot read the agent's secrets",
           got["uid"] == int(tenant.names["app_user"]) and place["write_settings"] == "EROFS"
           and place["move_between_writable_dirs"] == "EXDEV" and place["read_agent_env"] == "EACCES", place)
    else:
        ck("here everything belongs to one user, so nothing is refused by ownership or mounts",
           place["write_settings"] == "ok" and place["move_between_writable_dirs"] == "ok", place)

    seeded = got["seeded"]
    ck("before: rows in all four databases and the platform tables, and every file is there",
       all(seeded["rows"][k] > 0 for k in ("accounts", "leads", "tasks", "threads", "platform"))
       and all(seeded["files"].values()) and all(seeded["settings"].values()) and seeded["marker"] is None, seeded)

    print("  start")
    ck("the app starts without 'could not read paths during reconcile' or any other deletion error",
       not any(OLD_ERROR in ln or REFUSED in ln or "ERROR" in ln for ln in got["start_log"]), got["start_log"])

    print("  before")
    ck("a member signs in with Google and cannot read or start team deletion", got["member"] == [200, 403, 403],
       got["member"])
    status, told = got["told"]
    stays = " ".join(told.get("not_removed") or [])
    ck("the owner is told what goes and what stays, and nothing is deleted by asking",
       got["owner_login"] == 200 and status == 200 and told.get("phrase") == f"delete {tenant.slug}"
       and "Gmail mailbox" in stays and "closure marker" in stays, (status, told))
    ck("and the settings files are said to stay exactly when this process cannot remove them",
       ("settings files on the host are not deleted" in stays) == sandbox, stays)
    ck("nothing is said to be outside the team's directory", "outside this team's directory" not in stays, stays)

    print("  interrupt")
    mid, back = got["interrupted"], got["interrupted_put_back"]
    ck("files set aside by a deletion that died are off their paths, with the list of them on disk",
       "error" not in mid and not any(mid["files"].values()) and "staged.json" in mid["set_aside"]
       and mid["marker"] is None, mid)
    ck("the next start puts every one back and leaves no marker", same(back, seeded), back)

    print("  confirmation")
    ck("with a PIN where the confirmation goes the deletion is refused (410), and with no confirmation at all (422)",
       got["unconfirmed"] == [410, 422], got["unconfirmed"])
    ck("and nothing was deleted by either", same(got["after_unconfirmed"], seeded), got["after_unconfirmed"])
    ck("the owner's fresh Google sign-in gives a proof for deleting the team, with a sign-in time",
       got["proof"] == {"proof": True, "purpose": "team-deletion", "dated": "1"}, got["proof"])

    print("  failure")
    ck("a deletion that fails after setting files aside answers 500 and says the data is still here",
       got["challenge"][0] == 200 and got["failed"][0] == 500 and "still here" in str(got["failed"][1]),
       (got["challenge"], got["failed"]))
    ck("and it is: same rows, same files, no marker, nothing left set aside", same(got["after_failed"], seeded),
       got["after_failed"])
    ck("the proof that deletion used is spent: sent again it is refused (401) and changes nothing",
       got["spent_proof"][0] == 401 and same(got["spent_proof"][1], seeded), got["spent_proof"])

    print("  delete")
    status, body = got["done"]
    after = got["after"]
    still = " ".join(body.get("still_exists") or [])
    print(f"    rows before {seeded['rows']}\n    rows after  {after['rows']}")
    ck("the owner's deletion answers 200: local records deleted, sign-in blocked",
       status == 200 and body.get("action") == "team-deleted" and body.get("deleted_local") is True
       and body.get("sign_in_blocked") is True, (status, body))
    ck("accounts, leads, tasks and threads are empty",
       [after["rows"][k] for k in ("accounts", "leads", "tasks", "threads")] == [0, 0, 0, 0], after["rows"])
    ck("attachments, voice spool, feed, team file and follow-up state are gone",
       {k for k, there in after["files"].items() if not there} == GONE, after["files"])
    ck("nothing that was set aside is left on the disk", after["set_aside"] == [], after["set_aside"])
    ck("the platform tables keep their rows and the answer says they were not deleted",
       after["rows"]["platform"] == seeded["rows"]["platform"] and "Platform tables were not deleted" in still,
       (after["rows"]["platform"], still))
    if sandbox:
        ck("the settings files stay, as the unit allows, and the answer says so",
           all(after["settings"].values()) and "settings files on the host are not deleted" in still,
           (after["settings"], still))
    else:
        ck("the settings files are removed, and the answer does not say they stay",
           not any(after["settings"].values()) and "settings files" not in still, (after["settings"], still))
    ck("the closure marker is there and stamped done",
       json.loads(after["marker"] or "{}") == {"closed": True, "kind": "team", "done": True}, after["marker"])

    print("  after")
    off = "This team was deleted. Sign-in is off."
    ck("the owner's session is over, Google sign-in is refused before it starts and the passphrase is refused: "
       "the team was deleted",
       got["session"] == 401 and got["google_after"] == [401, off, 401] and got["signin"] == [401, off],
       (got["session"], got["google_after"], got["signin"]))
    ck("and trying to sign in wrote nothing to the emptied databases",
       got["after_google"]["rows"] == after["rows"], (got["after_google"]["rows"], after["rows"]))
    if "error" in again:
        ck("the app starts again after the deletion", False, again["error"][-1500:])
        return
    ck("after a restart, with a row the agent wrote later in a shared database, sign-in is still off",
       again["later_rows"] > 0 and again["signin"] == [401, off] and again["google_after"] == [401, off, 401]
       and again["operator"] == 401 and json.loads(again["after"]["marker"] or "{}").get("done") is True,
       (again.get("later_rows"), again.get("signin"), again.get("google_after"), again.get("operator"),
        again["after"]["marker"]))
    ck("and that start logs no deletion error and puts nothing back",
       not any("ERROR" in ln for ln in again["start_log"]) and again["after"]["files"] == after["files"],
       again["start_log"])

    print("  ledger")
    private, state = tenant.private, tenant.root / "hermes" / "state"
    files = {"accounts": private / "jarvis_accounts.db", "threads": private / "jarvis_threads.db",
             "leads": state / "jarvis_leads.db", "tasks": state / "jarvis_tasks.db"}
    read = {k: tables(p) for k, p in files.items() if p.is_file()}
    print(f"    read from the files: {read}")
    chat = {k: v for k, v in read.get("threads", {}).items() if k not in APP_OWN}
    ck("read from the files by this script: accounts and tasks have no rows; leads has only the row written "
       "afterwards; threads has no message and no channel, only what a start writes for itself",
       set(read) == set(files) and read["accounts"] == {} and read["tasks"] == {}
       and read["leads"] == {"written_later": 1} and chat in ({}, {"threads": ["direct"]}), read)
    left = [str(p.relative_to(tenant.root)) for p in (
        tenant.data / "attachments", tenant.data / "tmp-transcribe", state / "activity_feed.jsonl",
        state / "team.json", private / "lead_followup_state.json", private / "text_followup_state.json") if p.exists()]
    aside = [str(p.relative_to(tenant.root)) for p in tenant.root.rglob("*.team-deleted")]
    ck("and the files are not on the disk, under their names or set aside", left == [] and aside == [], (left, aside))
    ck("the marker is on the disk", (state / "closure" / "tombstone.json").is_file())


def main() -> int:
    demo = yaml.safe_load((vdp.TENANTS / "appreview.yaml").read_text())
    with tempfile.TemporaryDirectory(prefix="verify-delete-two-user-") as tmp:
        tmp = pathlib.Path(tmp)
        tree, what, pinned = vdp.skills_tree(sys.argv[sys.argv.index("--skills") + 1], demo["skills_origin_sha"], tmp)
        vds.SKILLS = str(tree)
        print(f"stamping {demo['slug']} from {what}")
        ck("the skills tree is the commit the manifest pins", pinned, what)
        one("layout", tmp, demo, sandbox=False)
        one("sandbox", tmp, demo, sandbox=True)
    print(f"\n{vds.PASS} passed, {vds.FAIL} failed")
    return 0 if vds.FAIL == 0 and vds.PASS else 1


if __name__ == "__main__":
    sys.exit(main())
