#!/usr/bin/env python3
"""Owner-only deletion of one tenant's local records.

Two synthetic tenants. The process under test is tenant A. Tenant B is another
directory this process is not configured to touch. Nothing here talks to a
live tenant or to the network.

Proves: a member and an admin cannot delete; GET does not delete; a missing
header, a cross-origin Origin, a wrong phrase, no fresh sign-in, a made-up one,
one made for something else and a PIN delete nothing;
a failed attempt rolls back and its nonce cannot be replayed; a fresh nonce
removes A's rows and files; B and a non-data file in A's skills tree stay;
old sessions and every sign-in are refused; the morning job does not send;
the per-person deletion request is still not a deletion.

People sign in with Google (docs/signin_mock.py, the app's own mock). The
deletion is confirmed with a fresh Google sign-in whose time Google states
(app/reauth.py; docs/accounts/verify_reauth.py holds its canaries).
"""
import importlib.util
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile

APP_ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "verify_lead_tracker", APP_ROOT / "docs" / "leads" / "verify_lead_tracker.py")
vlt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vlt)

CHILD = r'''
import json, os, sqlite3
from datetime import datetime, timezone
from pathlib import Path
from fastapi.testclient import TestClient
from app import accounts, leads_store, reauth, tasks_store, threads, metrics, browser, imessage
import signin_mock as sm
import app.lead_followup as lead_followup
import app.text_followup as text_followup
import app.leads_import as leads_import
import app.main as main

box = Path(os.environ["HERMES_HOME"]).parents[0]
mail = lambda who: f"{who}@example.com"
for key in ("dana", "priya", "omar", "maya"):
    accounts.add(key)
    accounts.set_email(key, mail(key))
lead = leads_store.create("Tenant A Lead", owner_person="omar", emit=False)
leads_store.add_touch(lead["lead_id"], "omar", "note", note="a note")
conn = leads_store._ensure()
conn.execute("INSERT INTO lead_send_log (log_id, at, external_ref, subject) VALUES ('sl1','t','SPN-1','subj')")
conn.commit()
tasks_store.create("Tenant A task", created_by="jarvis")
tc = threads._ensure()
tc.execute("INSERT INTO threads (thread_id, name, created_by, created_at) VALUES ('tA','Chat','user','2026-01-01T00:00:00+00:00')")
tc.execute("INSERT INTO messages (thread_id, role, content, ts) VALUES ('tA','user','hello from A','2026-01-01T00:00:00+00:00')")
tc.commit()
metrics._conn()
tc.execute("INSERT INTO counter_days (name, day, value) VALUES ('seed','2026-10-28',1)")
tc.execute("INSERT INTO measurements (name, value, ts, day, ref) VALUES ('latency',1,'2026-10-28T00:00:00+00:00','2026-10-28','m1')")
tc.commit()
browser._db().execute(
    "INSERT INTO browser_logins (person_key, site, username, secret_cipher, created_at, updated_at) "
    "VALUES ('omar','example.test','o',X'00','t','t')")
browser._db().commit()
from app import mls
for who in ("omar", "dana"):
    browser._db().execute("INSERT INTO browser_sites (person_key, site, state, connected_at) VALUES (?, 'harmls.com', 'connected', 't')", (who,))
    mls._db().execute("INSERT INTO mls_runs (person_key, thread_id, query_json, state, result_json, started_at) "
                      "VALUES (?, 'dm', '{}', 'done', '{\"listings\": []}', 't')", (who,))
browser._db().execute(
    "INSERT INTO browser_logins (person_key, site, username, secret_cipher, created_at, updated_at) "
    "VALUES ('dana','example.test','d',X'00','t','t')")
browser._db().commit()
mls._db().commit()
def per_person():
    q = lambda sql: {k: n for k, n in browser._db().execute(sql).fetchall()}
    return {"sites": q("SELECT person_key, COUNT(*) FROM browser_sites GROUP BY person_key"),
            "logins": q("SELECT person_key, COUNT(*) FROM browser_logins GROUP BY person_key"),
            "runs": q("SELECT person_key, COUNT(*) FROM mls_runs GROUP BY person_key")}
imessage._db().execute(
    "INSERT INTO imessages (person_key, guid, is_from_me, sent_at, text_cipher) "
    "VALUES ('omar','g1',0,'t',X'00')")
imessage._db().commit()
accounts._ensure().execute("INSERT INTO google_connection (id, status) VALUES (1, 'connected')")
accounts._ensure().execute("INSERT INTO person_google (person_key, status) VALUES ('dana','connected')")
accounts._ensure().commit()
att = Path(os.environ["JARVIS_ATTACHMENTS_DIR"])
att.mkdir(parents=True, exist_ok=True)
(att / "note.txt").write_text("attachment-A")
spool = Path(os.environ["JARVIS_TRANSCRIBE_SPOOL"])
spool.mkdir(parents=True, exist_ok=True)
(spool / "audio.bin").write_text("audio-A")
Path(os.environ["JARVIS_ACTIVITY_FEED"]).write_text('{"event":"a"}\n')
Path(os.environ["JARVIS_TEAM_FILE"]).write_text('{"people":{}}\n')
ident = Path(os.environ["JARVIS_IDENTITY_CONFIG"])
(ident.parent / "channels.json").write_text('{"channels":[]}\n')
(ident.parent / "keep.txt").write_text("SKILL-CODE")
accounts.DB_PATH.with_name("lead_followup_state.json").write_text("{}\n")
accounts.DB_PATH.with_name("text_followup_state.json").write_text("{}\n")

platform_sql = """
CREATE TABLE actions (id integer primary key, detail text);
CREATE TABLE held_actions (action_id integer, action_json text);
CREATE TABLE approvals (id text, summary text);
CREATE TABLE grants (id text, user_id text);
CREATE TABLE policies (id integer, user_id text);
CREATE TABLE usage (day text, model text, requests integer);
"""
def seed_platform(path, marker):
    con = sqlite3.connect(path)
    con.executescript(platform_sql)
    con.execute("INSERT INTO actions (detail) VALUES (?)", (marker,))
    con.execute("INSERT INTO held_actions (action_id, action_json) VALUES (1, ?)", (marker,))
    con.execute("INSERT INTO approvals (id, summary) VALUES ('apr_aaaaaaaaaaaa', ?)", (marker,))
    con.execute("INSERT INTO grants (id, user_id) VALUES ('g', ?)", (marker,))
    con.execute("INSERT INTO policies (user_id) VALUES (?)", (marker,))
    con.execute("INSERT INTO usage (day, model, requests) VALUES ('2026-10-28','m',1)")
    con.commit()
    con.close()
seed_platform(os.environ["JARVIS_PLATFORM_SQLITE"], "platform-A")

b = Path(os.environ["TENANT_B"])
b.mkdir(parents=True)
seed_platform(b / "platform.sqlite", "platform-B")
con = sqlite3.connect(b / "leads.db")
con.execute("CREATE TABLE leads (name TEXT)")
con.execute("INSERT INTO leads (name) VALUES ('TENANT-B-KEEP')")
con.commit(); con.close()
(b / "keep.txt").write_text("TENANT-B-KEEP")
(b / "identity.json").write_text('{"people":{"other":{}}}')

def counts(path):
    if not Path(path).is_file():
        return 0
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    n = 0
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        n += con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    con.close()
    return n

dbs = {
    "accounts": os.environ["JARVIS_ACCOUNTS_DB"],
    "leads": os.environ["JARVIS_LEADS_DB"],
    "tasks": os.environ["JARVIS_TASKS_DB"],
    "threads": os.environ["JARVIS_THREADS_DB"],
    "platform": os.environ["JARVIS_PLATFORM_SQLITE"],
}
before = {k: counts(v) for k, v in dbs.items()}

c = TestClient(main.app)
calls = []
lead_followup.send_now = lambda *a, **k: calls.append("lead") or {"result": "sent"}
lead_followup.settings = lambda: {"enabled": True, "time_local": "10:00", "suggest": False}
lead_followup._people = lambda: ["omar"]
text_calls = []
text_followup.send_now = lambda *a, **k: text_calls.append("text") or {"result": "sent"}
text_followup.settings = lambda: {"enabled": True, "times_local": ["10:00"], "older_than_hours": 2, "lookback_days": 7}
text_followup._people = lambda: ["omar"]
now = datetime(2026, 10, 28, 15, 30, tzinfo=timezone.utc)
job_before = lead_followup.tick(now)
text_before = text_followup.tick(now)
import_before = leads_import.run()
HDR = {"X-Jarvis-Confirm": "delete-tenant"}
PHRASE = "delete alpha"

def login(who):
    """Sign in with Google. The person signed in afterwards, or None."""
    c.cookies.clear()
    last = sm.google_signin(c, mail(who))
    return sm.signed_in(c), last

def proof(who, purpose, **kw):
    return sm.google_confirm(c, mail(who), purpose, sheet=TestClient(main.app), **kw).get("proof")

out = {}
out["job_before"] = [len(calls), job_before.get("omar"), len(text_calls), text_before.get("omar"), import_before]
login("omar")
out["member"] = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": PHRASE, "google_proof": proof("omar", reauth.ACCOUNT_DELETION), "nonce": "not-a-real-nonce"}).status_code
out["member_ask"] = c.post("/api/account/confirm/google", json={"purpose": reauth.TEAM_DELETION}).status_code
login("priya")
out["admin"] = c.post("/api/account/tenant-deletion/challenge", headers=HDR).status_code
PB = per_person()
r = c.post("/api/account/deletion-request", json={"confirm": "request-account-deletion",
           "google_proof": proof("priya", reauth.ACCOUNT_DELETION), "person_key": "omar"})
body = r.json()
out["personal"] = [r.status_code, body.get("deleted"), body.get("deletion"), counts(dbs["leads"]) >= before["leads"]]
out["personal_browser_before"] = PB
out["personal_browser"] = per_person()
out["personal_erased_counter"] = threads.bump_counter("browser_person_erased", 0)
out["personal_erase_failed"] = threads.bump_counter("browser_person_erase_failed", 0)
login("maya")
maya = c.cookies.get("jarvis_session")
op = c.post("/api/login", json={"passphrase": "test-operator-pass"})
out["operator_before"] = op.status_code
login("dana")
snap = {k: counts(v) for k, v in dbs.items()}
g = c.get("/api/account/tenant-deletion")
out["get"] = g.status_code
out["removes_text"] = " ".join(g.json().get("removes") or [])
out["get_same"] = {k: counts(v) for k, v in dbs.items()} == snap
ch = c.post("/api/account/tenant-deletion/challenge", headers=HDR)
out["challenge"] = ch.status_code
nonce = ch.json().get("nonce")
phrase = ch.json().get("phrase")
def ctr(name):
    return int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)
fresh = proof("dana", reauth.TEAM_DELETION)
out["have_proof"] = bool(fresh)
spent0 = ctr("google_reauth_proof_spent")
out["no_header"] = c.post("/api/account/tenant-deletion", json={"confirm": phrase, "google_proof": fresh, "nonce": nonce}).status_code
out["cross"] = c.post("/api/account/tenant-deletion", headers={**HDR, "Origin": "https://evil.example"},
    json={"confirm": phrase, "google_proof": fresh, "nonce": nonce}).status_code
out["bad_phrase"] = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": "delete beta", "google_proof": fresh, "nonce": nonce}).status_code
out["unspent"] = ctr("google_reauth_proof_spent") - spent0
out["no_proof"] = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": phrase, "nonce": nonce}).status_code
out["bad_proof"] = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": phrase, "google_proof": "made-up-" + "x" * 24, "nonce": nonce}).status_code
out["other_proof"] = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": phrase, "google_proof": proof("dana", reauth.ACCOUNT_DELETION), "nonce": nonce}).status_code
out["undated"] = sm.google_confirm(c, mail("dana"), reauth.TEAM_DELETION, auth_time="none",
                                   sheet=TestClient(main.app)).get("confirm_error")
out["stale"] = sm.google_confirm(c, mail("dana"), reauth.TEAM_DELETION, auth_time=int(now.timestamp()) - 10 ** 6,
                                 sheet=TestClient(main.app)).get("confirm_error")
out["pin"] = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": phrase, "pin": "abcd-1234-wxyz", "nonce": nonce}).status_code
seen = {k: counts(v) for k, v in dbs.items()}
# The refusals add rows (spent confirmations, counters). None may take one away.
out["nothing_gone"] = [all(seen[k] >= snap[k] for k in dbs),
                       all(seen[k] == snap[k] for k in ("leads", "tasks", "platform"))]
fail = Path(os.environ["HERMES_HOME"]) / "state" / "closure" / "failpoint"
fail.write_text("after_stage")
failed = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": phrase, "google_proof": fresh, "nonce": nonce})
out["rolled_back"] = [failed.status_code, "still here" in failed.json().get("detail",""), counts(dbs["leads"]) > 0,
                      (att / "note.txt").read_text() == "attachment-A", not (Path(os.environ["HERMES_HOME"]) / "state" / "closure" / "tombstone.json").exists()]
replay = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": phrase, "google_proof": fresh, "nonce": nonce})
out["replay_proof"] = replay.status_code
replay = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": phrase, "google_proof": proof("dana", reauth.TEAM_DELETION), "nonce": nonce})
out["replay"] = replay.status_code
ch2 = c.post("/api/account/tenant-deletion/challenge", headers=HDR)
done = c.post("/api/account/tenant-deletion", headers=HDR,
    json={"confirm": ch2.json()["phrase"], "google_proof": proof("dana", reauth.TEAM_DELETION),
          "nonce": ch2.json()["nonce"]})
body = done.json()
out["confirmed_with"] = body.get("confirmed_with")
out["done"] = [done.status_code, body.get("action"), body.get("deleted_local"), body.get("sign_in_blocked"),
               "Gmail mailbox was not deleted" in " ".join(body.get("still_exists") or []),
               "Backups" in " ".join(body.get("still_exists") or [])]
out["done_detail"] = body.get("detail")
out["after"] = {k: counts(v) for k, v in dbs.items()}
out["after_named"] = {t: accounts._ensure().execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("browser_sites", "browser_logins", "mls_runs")}
out["removed"] = body.get("removed")
out["files_gone"] = not (att / "note.txt").exists() and not (spool / "audio.bin").exists() and not Path(os.environ["JARVIS_ACTIVITY_FEED"]).exists() and not ident.exists()
out["skill_kept"] = (ident.parent / "keep.txt").read_text() == "SKILL-CODE"
out["tenant_b"] = (b / "keep.txt").read_text() == "TENANT-B-KEEP" and counts(b / "leads.db") == 1 and counts(b / "platform.sqlite") > 0 and "other" in (b / "identity.json").read_text()
out["session"] = c.get("/api/session").status_code
c.cookies.set("jarvis_session", maya)
out["old_member_session"] = c.get("/api/session").status_code
who, last = login("dana")
out["login_owner"] = [who, last.status_code, "This team was deleted" in last.text]
out["login_member"] = login("maya")[0]
operator = c.post("/api/login", json={"passphrase": "test-operator-pass"})
out["login_operator"] = operator.status_code
out["login_detail"] = operator.json().get("detail")
out["confirm_after"] = c.post("/api/account/confirm/google", json={"purpose": reauth.TEAM_DELETION}).status_code
job_after = lead_followup.tick(now)
text_after = text_followup.tick(now)
out["jobs_after"] = [len(calls), job_after.get("_"), len(text_calls), text_after.get("_"), leads_import.run()]
out["tombstone"] = (Path(os.environ["HERMES_HOME"]) / "state" / "closure" / "tombstone.json").is_file()
print("RESULT " + json.dumps(out))
'''


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="verify-tenant-delete-") as tmp:
        box = pathlib.Path(tmp)
        hermes = box / "hermes"
        shared = box / "skills" / "_shared"
        shared.mkdir(parents=True)
        for name, src in vlt.SHARED.items():
            (shared / name).write_text(src)
        (hermes / "state").mkdir(parents=True)
        team = {"people": {
            "dana": {"name": "Dana Owner", "display_name": "Dana", "roles": ["owner"]},
            "priya": {"name": "Priya Admin", "display_name": "Priya", "roles": ["admin"]},
            "omar": {"name": "Omar Agent", "display_name": "Omar", "roles": ["member"]},
            "maya": {"name": "Maya Agent", "display_name": "Maya", "roles": ["member"]},
        }}
        (shared / "identity.json").write_text(json.dumps(team))
        (shared / "runtime.json").write_text(json.dumps(
            {"client": {"timezone": "America/Chicago", "slug": "alpha"},
             "skills": {"leads": {"source": "store"}}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_"))}
        extra = os.environ.get("LT_PYTHONPATH", "")
        env.update({
            "APP_ROOT": str(APP_ROOT),
            "PYTHONPATH": os.pathsep.join(x for x in (extra, str(APP_ROOT), str(APP_ROOT / "docs")) if x),
            "HERMES_HOME": str(hermes),
            "JARVIS_SKILLS_ROOT": str(box / "skills"),
            "LT_RUNTIME": str(shared / "runtime.json"),
            "LT_IDENTITY": str(shared / "identity.json"),
            "JARVIS_IDENTITY_CONFIG": str(shared / "identity.json"),
            "JARVIS_RUNTIME_CONFIG": str(shared / "runtime.json"),
            "JARVIS_LEADS_DB": str(hermes / "state" / "leads.db"),
            "JARVIS_ACCOUNTS_DB": str(hermes / "state" / "accounts.db"),
            "JARVIS_THREADS_DB": str(hermes / "state" / "threads.db"),
            "JARVIS_TASKS_DB": str(hermes / "state" / "tasks.db"),
            "JARVIS_ACTIVITY_FEED": str(hermes / "state" / "activity_feed.jsonl"),
            "JARVIS_TEAM_FILE": str(hermes / "state" / "team.json"),
            "JARVIS_ATTACHMENTS_DIR": str(hermes / "attachments"),
            "JARVIS_TRANSCRIBE_SPOOL": str(hermes / "spool"),
            "JARVIS_PLATFORM_SQLITE": str(hermes / "state" / "platform.sqlite"),
            "JARVIS_SWITCH_SENTINEL": "off",
            "APP_SESSION_SECRET": "verify-tenant-delete-session",
            "APP_COOKIE_SECURE": "0",
            "APP_TENANT_SLUG": "alpha",
            "APP_PASSPHRASE": "test-operator-pass",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_GOOGLE_OAUTH_MOCK": "1",
            "APP_LOGIN_MAX_FAILURES": "1000",
            "JARVIS_TENANT_DELETE_TEST": "1",
            "TENANT_B": str(box / "tenant-b"),
        })
        proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                              capture_output=True, text=True, timeout=180)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    if not line:
        print(proc.stdout[-2000:])
        print(proc.stderr[-4000:])
        return 1
    r = json.loads(line[-1][7:])
    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    ck("the morning job and the text job send before deletion, and the sheet import does not think the team is gone",
       r["job_before"][0] == 1 and r["job_before"][1] == "sent" and r["job_before"][2] == 1
       and r["job_before"][4] == 2, r["job_before"])
    ck("a member cannot delete the team, or ask Google to confirm one",
       r["member"] == 403 and r["member_ask"] == 403, [r["member"], r["member_ask"]])
    ck("an admin cannot start team deletion", r["admin"] == 403, r["admin"])
    ck("a personal deletion request is still not a deletion and leaves the leads",
       r["personal"] == [200, False, "pending", True], r["personal"])
    pb, pa = r["personal_browser_before"], r["personal_browser"]
    ck("seeded: omar and dana each have a connected site and an MLS run, and saved logins (presence)",
       pb["sites"] == {"omar": 1, "dana": 1} and pb["runs"] == {"omar": 1, "dana": 1}
       and pb["logins"] == {"omar": 1, "dana": 1}, pb)
    ck("removing omar clears his connected sites, saved logins and MLS runs, and only his",
       pa == {"sites": {"dana": 1}, "logins": {"dana": 1}, "runs": {"dana": 1}}
       and r["personal_erased_counter"] >= 1, (pa, r["personal_erased_counter"], r["personal_erase_failed"]))
    ck("an operator can sign in before deletion", r["operator_before"] == 200, r["operator_before"])
    ck("reading the description does not delete", r["get"] == 200 and r["get_same"] is True, r["get"])
    ck("a challenge is issued to the owner", r["challenge"] == 200)
    ck("a missing header and a cross-origin Origin are refused",
       r["no_header"] == 403 and r["cross"] == 403, [r["no_header"], r["cross"]])
    ck("a wrong phrase deletes nothing and does not spend the owner's confirmation",
       r["have_proof"] is True and r["bad_phrase"] == 422 and r["unspent"] == 0, [r["bad_phrase"], r["unspent"]])
    ck("no fresh sign-in, a made-up one, and one made for closing a sign-in delete nothing",
       [r["no_proof"], r["bad_proof"], r["other_proof"]] == [422, 401, 401],
       [r["no_proof"], r["bad_proof"], r["other_proof"]])
    ck("Google cannot confirm it without saying when the owner signed in, or when that was long ago",
       [r["undated"], r["stale"]] == ["undated", "stale"], [r["undated"], r["stale"]])
    ck("a PIN is answered 410 and deletes nothing", r["pin"] == 410, r["pin"])
    ck("after all of those, no database lost a row, and leads, tasks and the platform store are as they were",
       r["nothing_gone"] == [True, True], r["nothing_gone"])
    ck("a failure puts the data and the attachment back and leaves sign-in on",
       r["rolled_back"] == [500, True, True, True, True], r["rolled_back"])
    ck("the Google confirmation that attempt used cannot be used again", r["replay_proof"] == 401, r["replay_proof"])
    ck("the used nonce cannot be replayed, even with a new confirmation", r["replay"] == 409, r["replay"])
    ck("the owner deletion reports local removal and the external limits",
       r["done"][0] == 200 and r["done"][1:] == ["team-deleted", True, True, True, True],
       [r["done"], r.get("done_detail")])
    ck("the answer says a Google sign-in confirmed it and its time was checked",
       r["confirmed_with"] == {"by": "google", "sign_in_time_checked": True}, r["confirmed_with"])
    ck("tenant A databases are empty", all(v == 0 for v in r["after"].values()), r["after"])
    ck("the browser and MLS tables are among them (named)",
       r["after_named"] == {"browser_sites": 0, "browser_logins": 0, "mls_runs": 0}, r["after_named"])
    ck("the description names browser profiles and MLS results",
       "Browser profiles" in r["removes_text"] and "MLS search results" in r["removes_text"], r["removes_text"])
    ck("browser off here: no profile claim either way (not listed removed, no failure line)",
       "browser_profiles" not in (r["removed"] or []), r["removed"])
    ck("attachments, spool, feed and identity for A are gone, and skill code is not",
       r["files_gone"] is True and r["skill_kept"] is True, [r["files_gone"], r["skill_kept"]])
    ck("tenant B is unchanged", r["tenant_b"] is True, r["tenant_b"])
    ck("the current session, an old member session, and every sign-in are refused",
       r["session"] == 401 and r["old_member_session"] == 401 and r["login_owner"][0] is None
       and r["login_owner"][2] is True and r["login_member"] is None and r["login_operator"] == 401
       and r["login_detail"] == "This team was deleted. Sign-in is off." and r["confirm_after"] == 401,
       [r["session"], r["old_member_session"], r["login_owner"], r["login_member"], r["login_detail"],
        r["confirm_after"]])
    ck("jobs do not run after deletion",
       r["jobs_after"] == [1, "tenant_closed", 1, "tenant_closed", 3], r["jobs_after"])
    ck("the closure marker remains", r["tombstone"] is True)
    print(f"\n{sum(ok)}/{len(ok)} passed")
    return 0 if ok and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
