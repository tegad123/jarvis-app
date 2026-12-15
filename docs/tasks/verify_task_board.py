#!/usr/bin/env python3
"""The task board (task_board: team_edits, calendar) and the backlog archive.

Runs the real task routes on app.main through FastAPI's TestClient, the real
tasks_store (SQLite), task_calendar, broker.gate_google and the real
platform_store SQL against a throwaway Postgres cluster (the real alembic
migration), inside the tasks box (docs/tasks/env.py). Sessions are cookies
signed by the app's own serializer. The stand-ins are Google itself
(broker._execute records the call and answers what Calendar answers:
events.insert -> the event with an id, events.patch -> the event,
events.delete -> an empty body) and a person's connection status
(person_status answers connected or disconnected, the real shape).

Proves:
- off: a member cannot set priority, reassign, archive or tick another's task
  (403); a new task starts off the calendar; the calendar route is 409;
- team_edits: the same member can do all four (presence twin), the ledger
  rows change; a break-glass operator is still refused;
- calendar: a new task starts on, an existing one stays off (no row changed);
  switching on adds an all-day event for today on its person's own calendar
  with no guests, runs without an approval (ledger: executed, no approval);
  a person without Google is skipped and counted, with no Google call;
- the morning job moves yesterday's event to today, once a day, not before
  roll_at; done or archived takes it off; reopened comes back; reassigned
  moves calendars;
- the gate's task rule is proved against the row: a forged move of an event
  no task holds waits in Approvals (twin: the task's own event runs);
- backlog archive: dry run changes nothing; --apply archives exactly the old
  unfinished reviewed tasks (not high, not due ahead, not recent, not waiting
  for review) and writes the undo report first; --undo restores them with
  the status they had;
- an older database gains the three columns with every row off the calendar;
- the provisioner block: off by default, bad values refused.

--canary-forge: the gate trusts any tasks-skill calendar write; the forged
                check must FAIL.

No network, no tenant, never :8700/:8710.
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import env  # noqa: E402

env.apply()
env.reset()
os.environ["HERMES_HOME"] = str(env.BOX)
(env.BOX / "state").mkdir(parents=True, exist_ok=True)
(env.BOX / "state" / "task_calendar_roll.json").unlink(missing_ok=True)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"), "JARVIS_SENTINEL_MODE": "enforce",
                   "JARVIS_SWITCH_SENTINEL": "on", "JARVIS_SWITCH_BROKER": "on", "JARVIS_ALLOW_WRITES": "1",
                   "APP_SESSION_SECRET": "verify-task-board-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "API_SERVER_KEY": "verify-task-board-broker-key"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "board-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "board-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="task-board-pg-"))
shutil.chown(PG_DIR, "postgres", "postgres")
os.chmod(PG_DIR, 0o700)


def as_postgres(*cmd):
    subprocess.run(["runuser", "-u", "postgres", "--", *map(str, cmd)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


as_postgres(PG_BIN / "initdb", "-D", PG_DIR / "data", "-A", "trust", "-U", "postgres")
as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-w", "-l", PG_DIR / "log",
            "-o", f"-k {PG_DIR} -c listen_addresses=''", "start")


def stop_pg():
    try:
        as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-m", "immediate", "stop")
    finally:
        shutil.rmtree(PG_DIR, ignore_errors=True)


code = 1
try:
    from alembic import command
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", str(env.APP / "app" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"postgresql+psycopg://postgres@/postgres?host={PG_DIR}")
    command.upgrade(cfg, "head")
    os.environ["JARVIS_PG_DSN"] = f"host={PG_DIR} dbname=postgres user=postgres"

    from fastapi.testclient import TestClient  # noqa: E402
    from app import accounts, auth, broker, config, google_connection, platform_db  # noqa: E402
    from app import task_calendar, tasks_store, threads  # noqa: E402
    import app.main as main  # noqa: E402
    import tenant_config  # noqa: E402
    env.assert_isolated()
    if not os.environ["JARVIS_TASKS_DB"].startswith(str(env.BOX)):
        sys.exit("REFUSING: the tasks store resolved outside the box")
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")
    if "--canary-forge" in sys.argv:
        broker._task_event = lambda api, method, params, ctx, person: ctx.get("skill") == "tasks"

    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    def ctr(name):
        return threads.bump_counter(name, 0)

    def setting(board=None):
        c = json.loads(json.dumps(BASE_RUNTIME))
        c.setdefault("app", {}).pop("task_board", None)
        if board is not None:
            c["app"]["task_board"] = board
        c.setdefault("client", {})["timezone"] = "America/Chicago"
        c.setdefault("skills", {}).setdefault("tasks", {})["source"] = "store"
        RUNTIME.write_text(json.dumps(c))
        tenant_config.reset_cache()

    def sql(q, args=()):
        with platform_db.connect() as c:
            return c.execute(q, args).fetchall()

    def ledger():
        a = sql("SELECT count(*) AS n FROM approvals")[0]["n"]
        acts = {r["outcome"]: r["n"] for r in sql("SELECT outcome, count(*) AS n FROM actions GROUP BY outcome")}
        return a, acts

    calls = []
    connected = {"owner"}

    def fake_execute(api, version, method, params, klass, person=None):
        calls.append({"api": api, "method": method, "params": json.loads(json.dumps(params)), "person": person})
        if method == "events.insert":
            body = params.get("body") or {}
            return {"result": {"id": f"evt{len(calls)}", "status": "confirmed", "summary": body.get("summary"),
                               "start": body.get("start"), "end": body.get("end")}}
        if method == "events.patch":
            return {"result": {"id": params.get("eventId"), "status": "confirmed",
                               "start": (params.get("body") or {}).get("start")}}
        return {"result": {}}

    broker._execute = fake_execute
    google_connection.person_status = lambda person: {
        "status": google_connection.STATUS_CONNECTED if person in connected else google_connection.STATUS_DISCONNECTED,
        "google_email": None, "connected_at": None, "refreshed_at": None}

    for key, role in (("owner", "owner"), ("omar", "member")):
        if not accounts.get(key):
            accounts.add(key, role)

    def client(person, role):
        c = TestClient(main.app, raise_server_exceptions=False)
        c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
            {"sid": f"s-{person or role}", "iat": int(time.time()), "person_key": person, "role": role}))
        c.headers.update({"Origin": "http://testserver"})
        return c

    OWNER, OMAR, OPERATOR = client("owner", "owner"), client("omar", "member"), client(None, "operator")
    today = tasks_store._today()

    print("── off: the old rules ──")
    setting(None)
    shared = tasks_store.create("Order the HOA docs", "owner", assignee="owner")
    tid = shared["task_id"]
    before = tasks_store.get(tid)
    r_pri = OMAR.patch(f"/api/tasks/{tid}", json={"priority": "high"})
    r_asg = OMAR.post(f"/api/tasks/{tid}/assign", json={"assignee": "omar"})
    r_sts = OMAR.post(f"/api/tasks/{tid}/status", json={"status": "done"})
    r_arc = OMAR.post(f"/api/tasks/{tid}/archive")
    ck("a member cannot set priority, reassign, tick or archive another's task (403 x4), row unchanged",
       [r_pri.status_code, r_asg.status_code, r_sts.status_code, r_arc.status_code] == [403] * 4
       and tasks_store.get(tid) == before, [r_pri.status_code, r_asg.status_code, r_sts.status_code, r_arc.status_code])
    page = OWNER.get("/api/tasks").json()
    ck("board says both off; a new task starts off the calendar",
       page.get("board") == {"team_edits": False, "calendar": False} and before["calendar_on"] == 0, page.get("board"))
    r_cal = OWNER.post(f"/api/tasks/{tid}/calendar", json={"on": True})
    ck("the calendar route is 409 while the calendar is off", r_cal.status_code == 409 and not calls, r_cal.status_code)

    print("── team_edits: anyone on the team ──")
    setting({"team_edits": True})
    r_pri = OMAR.patch(f"/api/tasks/{tid}", json={"priority": "high"})
    r_asg = OMAR.post(f"/api/tasks/{tid}/assign", json={"assignee": "omar"})
    r_sts = OMAR.post(f"/api/tasks/{tid}/status", json={"status": "done"})
    row = tasks_store.get(tid)
    ck("the member sets priority, reassigns and ticks it done (200 x3); the row says so",
       [r_pri.status_code, r_asg.status_code, r_sts.status_code] == [200] * 3
       and row["priority"] == "high" and row["assignee"] == "omar" and row["status"] == "done",
       [r_pri.status_code, r_asg.status_code, r_sts.status_code, row["priority"], row["assignee"], row["status"]])
    r_arc = OMAR.post(f"/api/tasks/{tid}/archive")
    ck("and archives it", r_arc.status_code == 200 and tasks_store.get(tid)["status"] == "archived", r_arc.status_code)
    op = OPERATOR.patch(f"/api/tasks/{tid}", json={"priority": "low"})
    ck("a break-glass operator is still refused", op.status_code in (401, 403)
       and tasks_store.get(tid)["priority"] == "high", op.status_code)
    ck("board says team_edits on", OMAR.get("/api/tasks").json().get("board", {}).get("team_edits") is True)

    print("── calendar: new tasks start on, old ones stay off ──")
    old_task = tasks_store.create("Old shared follow-up", "owner", assignee="owner")
    setting({"team_edits": True, "calendar": True, "roll_at": "05:00"})
    new_task = tasks_store.create("Call the title company", "owner", assignee="owner")
    nid = new_task["task_id"]
    ck("new task calendar_on 1, the one made before stays 0",
       new_task["calendar_on"] == 1 and tasks_store.get(old_task["task_id"])["calendar_on"] == 0)

    a0, acts0 = ledger()
    n0 = len(calls)
    r = OWNER.post(f"/api/tasks/{nid}/calendar", json={"on": True})
    a1, acts1 = ledger()
    ins = calls[n0:]
    body = (ins[0]["params"].get("body") if ins else {}) or {}
    row = tasks_store.get(nid)
    ck("switching on adds an all-day event for today on the owner's own calendar",
       r.status_code == 200 and r.json().get("calendar") == "added" and len(ins) == 1
       and ins[0]["method"] == "events.insert" and ins[0]["person"] == "owner"
       and body.get("start") == {"date": today.isoformat()}
       and body.get("end") == {"date": (today + timedelta(days=1)).isoformat()}
       and "attendees" not in body and body.get("summary") == "Call the title company", [r.text[:300], ins])
    ck("the row holds the event and the day",
       row["calendar_event_id"] == f"evt{n0 + 1}" and row["calendar_day"] == today.isoformat(), row)
    ck("ledger: allowed + executed, no approval",
       a1 == a0 and acts1.get("executed", 0) == acts0.get("executed", 0) + 1
       and acts1.get("approval_required", 0) == acts0.get("approval_required", 0), [a0, a1, acts0, acts1])

    omar_task = tasks_store.create("Drop off the keys", "owner", assignee="omar")
    nc0, n0 = ctr("task_calendar_not_connected"), len(calls)
    r = OMAR.post(f"/api/tasks/{omar_task['task_id']}/calendar", json={"on": True})
    ck("omar has no Google: not_connected, counted, no Google call, no event",
       r.status_code == 200 and r.json().get("calendar") == "not_connected" and len(calls) == n0
       and ctr("task_calendar_not_connected") == nc0 + 1
       and tasks_store.get(omar_task["task_id"])["calendar_event_id"] is None, r.text[:300])

    print("── the morning job ──")
    yesterday = (today - timedelta(days=1)).isoformat()
    tasks_store.set_calendar_event(nid, row["calendar_event_id"], yesterday)
    n0 = len(calls)
    out = task_calendar.roll(today)
    moved = [c for c in calls[n0:] if c["params"].get("eventId") == row["calendar_event_id"]]
    ck("yesterday's event moves to today (events.patch), the row says today",
       moved and moved[0]["method"] == "events.patch"
       and moved[0]["params"]["body"]["start"] == {"date": today.isoformat()}
       and tasks_store.get(nid)["calendar_day"] == today.isoformat() and out.get("moved") == 1, [out, moved])
    ck("omar's task is still skipped, not failed", out.get("not_connected") == 1 and not out.get("failed"), out)

    from zoneinfo import ZoneInfo
    chi = ZoneInfo("America/Chicago")
    early = datetime.combine(today, datetime.min.time(), chi).replace(hour=4)
    late = early.replace(hour=6)
    n0 = len(calls)
    t1 = task_calendar.tick(early.astimezone(timezone.utc))
    t2 = task_calendar.tick(late.astimezone(timezone.utc))
    t3 = task_calendar.tick(late.replace(hour=9).astimezone(timezone.utc))
    ck("tick: not before roll_at, runs once, then already",
       t1["result"] == "not_yet" and t2["result"] == "ran" and t3["result"] == "already"
       and not [c for c in calls[n0:] if c["method"] != "events.patch"], [t1, t2, t3])

    print("── done, reopen, archive, reassign ──")
    eid = tasks_store.get(nid)["calendar_event_id"]
    n0 = len(calls)
    OWNER.post(f"/api/tasks/{nid}/status", json={"status": "done"})
    dels = [c for c in calls[n0:] if c["method"] == "events.delete"]
    ck("done takes the event off and clears the row",
       len(dels) == 1 and dels[0]["params"]["eventId"] == eid and dels[0]["person"] == "owner"
       and tasks_store.get(nid)["calendar_event_id"] is None, dels)
    OWNER.post(f"/api/tasks/{nid}/status", json={"status": "open"})
    n0 = len(calls)
    task_calendar.roll(today)
    ck("reopened: the next morning job puts it back",
       [c["method"] for c in calls[n0:]] == ["events.insert"] and tasks_store.get(nid)["calendar_event_id"], calls[n0:])
    connected.add("omar")
    eid = tasks_store.get(nid)["calendar_event_id"]
    n0 = len(calls)
    OMAR.post(f"/api/tasks/{nid}/assign", json={"assignee": "omar"})
    task_calendar.roll(today)
    seq = [(c["method"], c["person"]) for c in calls[n0:]]
    ck("reassigned: off the owner's calendar, onto omar's",
       ("events.delete", "owner") in seq and ("events.insert", "omar") in seq, seq)
    eid = tasks_store.get(nid)["calendar_event_id"]
    n0 = len(calls)
    OMAR.post(f"/api/tasks/{nid}/archive")
    ck("archived: taken off",
       [(c["method"], c["params"].get("eventId")) for c in calls[n0:]] == [("events.delete", eid)]
       and tasks_store.get(nid)["calendar_event_id"] is None, calls[n0:])
    sw = tasks_store.create("Book the photographer", "owner", assignee="owner")
    OWNER.post(f"/api/tasks/{sw['task_id']}/calendar", json={"on": True})
    n0 = len(calls)
    r = OWNER.post(f"/api/tasks/{sw['task_id']}/calendar", json={"on": False})
    ck("switched off: taken off, calendar_on 0",
       r.json().get("calendar") == "removed" and [c["method"] for c in calls[n0:]] == ["events.delete"]
       and tasks_store.get(sw["task_id"])["calendar_on"] == 0, r.text[:200])

    print("── the gate's task rule is proved against the row ──")
    keep = tasks_store.create("Measure the backyard", "owner", assignee="owner")
    OWNER.post(f"/api/tasks/{keep['task_id']}/calendar", json={"on": True})
    real_eid = tasks_store.get(keep["task_id"])["calendar_event_id"]
    tctx = {"run": "", "session": "", "task": keep["task_id"], "skill": "tasks", "source": f"task:{keep['task_id']}"}
    a0, _ = ledger()
    st_forged, out_forged = broker.gate_google("calendar", "v3", "events.delete",
                                               {"calendarId": "primary", "eventId": "someone-elses-event"},
                                               dict(tctx), person="owner")
    a1, _ = ledger()
    ck("a forged removal of an event no task holds waits in Approvals",
       st_forged == 403 and out_forged.get("error") == "approval_required" and a1 == a0 + 1, [st_forged, out_forged])
    st_real, _ = broker.gate_google("calendar", "v3", "events.patch",
                                    {"calendarId": "primary", "eventId": real_eid,
                                     "body": {"start": {"date": today.isoformat()},
                                              "end": {"date": (today + timedelta(days=1)).isoformat()}}},
                                    dict(tctx), person="owner")
    ck("twin: the task's own event runs", st_real == 200 and ledger()[0] == a1, st_real)

    print("── backlog archive ──")
    sys.path.insert(0, str(env.APP / "scripts"))
    spec = importlib.util.spec_from_file_location("archive_task_backlog", env.APP / "scripts" / "archive_task_backlog.py")
    arch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(arch)
    old = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    made = {}
    for label, fields in (("plain", {}), ("busy", {}), ("high", {"priority": "high"}),
                          ("ahead", {"deadline": (today + timedelta(days=3)).isoformat()}),
                          ("recent", {}), ("waiting", {"needs_review": True})):
        made[label] = tasks_store.create(f"Backlog {label}", "jarvis", source="email", assignee="owner", **fields)["task_id"]
    tasks_store.set_status(made["busy"], "in_progress", by="owner")
    conn = tasks_store._ensure()
    for label in ("plain", "busy", "high", "ahead", "waiting"):
        conn.execute("UPDATE tasks SET created_at = ?, updated_at = ? WHERE task_id = ?", (old, old, made[label]))
    conn.commit()

    def status_map():
        return {k: tasks_store.get(v)["status"] for k, v in made.items()}

    def run(*argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            arch.main(list(argv))
        return buf.getvalue()

    s0 = status_map()
    dry = run("--older-than-days", "14", "--source", "email")
    ck("dry run: matches plain + busy only, changes nothing",
       "tasks matched: 2" in dry and "dry run" in dry and status_map() == s0, [dry, status_map()])
    report = env.BOX / "state" / "backlog-report.json"
    report.unlink(missing_ok=True)
    out = run("--older-than-days", "14", "--source", "email", "--apply", "--report", str(report))
    s1 = status_map()
    rep = json.loads(report.read_text()) if report.exists() else {}
    ck("--apply archives exactly those two and writes the report with their old status",
       {k for k in s1 if s1[k] != s0[k]} == {"plain", "busy"} and s1["plain"] == s1["busy"] == "archived"
       and sorted(e["status"] for e in rep.get("tasks", [])) == ["in_progress", "open"], [out, s0, s1])
    out = run("--undo", str(report), "--apply")
    ck("--undo restores them with the status they had", status_map() == s0, [out, status_map()])

    print("── an older database gains the three columns ──")
    old_db = env.BOX / "old-board.db"
    old_db.unlink(missing_ok=True)
    c = sqlite3.connect(old_db)
    c.executescript("""
    CREATE TABLE tasks (task_id TEXT PRIMARY KEY, title TEXT NOT NULL, detail TEXT, assignee TEXT,
      created_by TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'manual', source_ref TEXT,
      priority TEXT NOT NULL DEFAULT 'medium', deadline TEXT, status TEXT NOT NULL DEFAULT 'open',
      stale INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
      completed_at TEXT, external_ref TEXT, private INTEGER NOT NULL DEFAULT 0, source_owner TEXT);
    """)
    now = datetime.now(timezone.utc).isoformat()
    c.execute("INSERT INTO tasks (task_id, title, created_by, created_at, updated_at, assignee) "
              "VALUES ('tk_old1', 'Old task', 'owner', ?, ?, 'owner')", (now, now))
    c.commit()
    c.close()
    tasks_store.DB_PATH = old_db
    tasks_store._local.conn = None
    tasks_store._initialised = False
    tasks_store.init()
    cols = {r[1] for r in sqlite3.connect(old_db).execute("PRAGMA table_info(tasks)")}
    o = tasks_store.get("tk_old1")
    ck("columns added; the old row is off the calendar with no event",
       {"calendar_on", "calendar_event_id", "calendar_day"} <= cols and o["calendar_on"] == 0
       and o["calendar_event_id"] is None and o["updated_at"] == now, [cols, o])

    print("── provisioner ──")
    spec = importlib.util.spec_from_file_location("prov", env.APP / "scripts" / "provision_tenant.py")
    prov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prov)

    def dies(manifest):
        try:
            prov.task_board(manifest)
            return False
        except SystemExit:
            return True

    ck("absent is off", prov.task_board({}) == {"team_edits": False, "calendar": False, "roll_at": "05:00"})
    ck("on with roll_at", prov.task_board({"task_board": {"team_edits": True, "calendar": True, "roll_at": "06:30"}})
       == {"team_edits": True, "calendar": True, "roll_at": "06:30"})
    ck("bad values refused", dies({"task_board": {"calendar": "yes"}}) and dies({"task_board": {"roll_at": "25:00"}})
       and dies({"task_board": {"x": 1}}))

    print(f"\n{sum(ok)}/{len(ok)} passed")
    code = 0 if ok and all(ok) else 1
finally:
    stop_pg()
sys.exit(code)
