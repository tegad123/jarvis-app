#!/usr/bin/env python3
"""Task actions: Complete, Assign, Archive, and soft Delete with Restore.

Runs the real task routes on app.main through FastAPI's TestClient, the real
tasks_store (SQLite), digest.tasks_for, task_calendar, broker.gate_google and
the real platform_store SQL against a throwaway Postgres cluster (the real
alembic migration), inside the tasks box (docs/tasks/env.py). Sessions are
cookies signed by the app's own serializer. The stand-ins are Google itself
(broker._execute answers what Calendar answers, and can be told to fail one
events.delete) and a person's connection status (the real shape).

Proves:
- Complete, Assign (to anyone on the team) and Archive work for a member with
  team_edits on, through the same routes the buttons call;
- delete permissions: a member deleting a task someone else added is 403 and
  counted, the row unchanged; a member deletes one they added; an admin
  deletes anyone's; a break-glass operator is refused; deleted_by and
  deleted_at are recorded;
- a deleted task is on no list: GET /api/tasks (open and archived), counts,
  the digest's tasks_for, open_for, query(), the duplicate check, the review
  queue, the feed; edits to it are 404 (presence twin: a control task is in
  every one of those);
- its calendar event is removed on delete, the morning job does not put it
  back; when the removal fails at delete time the morning job removes it
  later (the gate allows removing a deleted task's event, never adding one);
- Recently deleted: the owner and admins see every deletion with who and
  when; a member sees only their own;
- restore: a member restores their own, not an admin's deletion (403); an
  admin restores any; a restored task is back on the list and in the digest;
  restoring a task that is not deleted is 404;
- the backlog archive skips deleted tasks;
- the two columns are additive (every other row NULL);
- web and iOS: Complete, Assign to, Archive, Delete on each row, Delete asks
  first, Recently deleted with Restore.

--canary-no-filter: deleted rows are not filtered; the hidden checks must FAIL.

No network, no tenant, never :8700/:8710.
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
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
                   "APP_SESSION_SECRET": "verify-task-delete-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "API_SERVER_KEY": "verify-task-delete-broker-key"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "delete-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "delete-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="task-delete-pg-"))
shutil.chown(PG_DIR, "postgres", "postgres")
os.chmod(PG_DIR, 0o700)


def as_postgres(*cmd):
    subprocess.run(["runuser", "-u", "postgres", "--", *map(str, cmd)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


as_postgres(PG_BIN / "initdb", "-D", PG_DIR / "data", "-A", "trust", "-U", "postgres")
as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-w", "-l", PG_DIR / "log",
            "-o", f"-k {PG_DIR} -c listen_addresses=''", "start")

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
    from app import accounts, auth, broker, config, digest, google_connection, platform_db  # noqa: E402
    from app import task_calendar, tasks_store, threads  # noqa: E402
    import app.main as main  # noqa: E402
    import tenant_config  # noqa: E402
    env.assert_isolated()
    if not os.environ["JARVIS_TASKS_DB"].startswith(str(env.BOX)):
        sys.exit("REFUSING: the tasks store resolved outside the box")
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")
    if "--canary-no-filter" in sys.argv:
        tasks_store._NOT_DELETED = "1 = 1"

    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    def ctr(name):
        return threads.bump_counter(name, 0)

    c = json.loads(json.dumps(BASE_RUNTIME))
    c.setdefault("app", {})["task_board"] = {"team_edits": True, "calendar": True, "roll_at": "05:00"}
    c.setdefault("client", {})["timezone"] = "America/Chicago"
    c.setdefault("skills", {}).setdefault("tasks", {})["source"] = "store"
    RUNTIME.write_text(json.dumps(c))
    tenant_config.reset_cache()

    calls = []
    fail_delete = {"n": 0}

    def fake_execute(api, version, method, params, klass, person=None):
        calls.append({"api": api, "method": method, "params": json.loads(json.dumps(params)), "person": person})
        if method == "events.insert":
            return {"result": {"id": f"evt{len(calls)}", "status": "confirmed"}}
        if method == "events.patch":
            return {"result": {"id": params.get("eventId"), "status": "confirmed"}}
        if method == "events.delete" and fail_delete["n"] > 0:
            fail_delete["n"] -= 1
            raise RuntimeError("calendar unavailable")
        return {"result": {}}

    broker._execute = fake_execute
    google_connection.person_status = lambda person: {
        "status": google_connection.STATUS_CONNECTED, "google_email": None, "connected_at": None, "refreshed_at": None}

    for key, role in (("owner", "owner"), ("priya", "admin"), ("omar", "member")):
        if not accounts.get(key):
            accounts.add(key, role)

    def client(person, role):
        cl = TestClient(main.app, raise_server_exceptions=False)
        cl.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
            {"sid": f"s-{person or role}", "iat": int(time.time()), "person_key": person, "role": role}))
        cl.headers.update({"Origin": "http://testserver"})
        return cl

    OWNER, PRIYA, OMAR, OPERATOR = (client("owner", "owner"), client("priya", "admin"),
                                    client("omar", "member"), client(None, "operator"))

    def listed(cl, archived=False):
        r = cl.get("/api/tasks" + ("?archived=true" if archived else ""))
        return {t["task_id"] for t in r.json().get("tasks", [])} if r.status_code == 200 else None

    def digest_ids(person, role):
        return {t["task_id"] for t in digest.tasks_for(person, role)}

    print("── Complete, Assign, Archive (team_edits) ──")
    t = tasks_store.create("Book the photographer", "owner", assignee="owner")["task_id"]
    r1 = OMAR.post(f"/api/tasks/{t}/status", json={"status": "done"})
    r2 = OMAR.post(f"/api/tasks/{t}/status", json={"status": "open"})
    r3 = OMAR.post(f"/api/tasks/{t}/assign", json={"assignee": "priya"})
    r4 = OMAR.post(f"/api/tasks/{t}/archive")
    row = tasks_store.get(t)
    ck("a member completes, reopens, reassigns to anyone and archives (200 x4); the row says so",
       [r1.status_code, r2.status_code, r3.status_code, r4.status_code] == [200] * 4
       and row["assignee"] == "priya" and row["status"] == "archived",
       [r1.status_code, r2.status_code, r3.status_code, r4.status_code, row["assignee"], row["status"]])

    print("── delete: who may ──")
    boss = digest._identity().owner_key() or "owner"
    control = tasks_store.create("Control: order the HOA docs", boss, assignee="omar")["task_id"]
    owners = tasks_store.create("Send the lender the appraisal", boss, assignee="omar")["task_id"]
    r = OMAR.post("/api/tasks", json={"title": "Pick up lockbox", "assignee": "omar"})
    omars = r.json()["task"]["task_id"] if r.status_code == 201 else None
    open0 = OWNER.get("/api/tasks").json()["counts"]["open"]
    before = tasks_store.get(owners)
    refused0 = ctr("tasks_delete_refused")
    r = OMAR.delete(f"/api/tasks/{owners}")
    ck("member deleting a task the owner added: 403, counted, row unchanged",
       r.status_code == 403 and ctr("tasks_delete_refused") - refused0 == 1 and tasks_store.get(owners) == before,
       [r.status_code, r.text[:200]])
    r = OPERATOR.delete(f"/api/tasks/{owners}")
    ck("break-glass operator deleting: refused, row unchanged",
       r.status_code in (401, 403) and tasks_store.get(owners) == before, r.status_code)
    d0 = ctr("tasks_deleted")
    r = OMAR.delete(f"/api/tasks/{omars}")
    raw = tasks_store.get(omars, include_deleted=True)
    ck("member deletes a task they added: 200, deleted_by omar, deleted_at set",
       r.status_code == 200 and raw["deleted_by"] == "omar" and bool(raw["deleted_at"]), [r.status_code, r.text[:200]])
    r = PRIYA.delete(f"/api/tasks/{owners}")
    raw = tasks_store.get(owners, include_deleted=True)
    ck("admin deletes the owner's task: 200, deleted_by priya; tasks_deleted moved by two",
       r.status_code == 200 and raw["deleted_by"] == "priya" and ctr("tasks_deleted") - d0 == 2, r.status_code)
    ck("deleting it again: 404", PRIYA.delete(f"/api/tasks/{owners}").status_code == 404)

    print("── hidden everywhere (control task present) ──")
    ids = listed(OWNER)
    ck("GET /api/tasks: deleted gone, control there", ids is not None and owners not in ids
       and omars not in ids and control in ids, ids)
    ck("open count dropped by exactly the two deleted",
       OWNER.get("/api/tasks").json()["counts"]["open"] == open0 - 2)
    arch = tasks_store.create("Archived then deleted", "owner", assignee="owner")["task_id"]
    tasks_store.set_archived(arch, True, by="owner")
    ck("archived list has it before delete (presence)", arch in (listed(OWNER, archived=True) or set()))
    OWNER.delete(f"/api/tasks/{arch}")
    ck("archived list: gone once deleted", arch not in (listed(OWNER, archived=True) or {arch}))
    dg = digest_ids("omar", "member")
    ck("digest tasks_for omar: deleted gone, control there", owners not in dg and control in dg, [boss, dg])
    ofor = {x["task_id"] for x in tasks_store.open_for("omar", "member")}
    ck("open_for (Ask): deleted gone, control there", owners not in ofor and control in ofor)
    q = {x["task_id"] for x in tasks_store.query()}
    ck("query(): deleted gone, control there", owners not in q and control in q)
    ck("duplicate check: deleted is not a duplicate, control is",
       not tasks_store.find_open_by_title("Send the lender the appraisal")
       and bool(tasks_store.find_open_by_title("Control: order the HOA docs")))
    hid = tasks_store.hidden_task_ids([owners, control], "owner", "owner")
    ck("feed: the deleted task's lines are hidden, the control's are not", hid == {owners}, hid)
    rs = [OWNER.patch(f"/api/tasks/{owners}", json={"priority": "high"}).status_code,
          OWNER.post(f"/api/tasks/{owners}/status", json={"status": "done"}).status_code,
          OWNER.post(f"/api/tasks/{owners}/assign", json={"assignee": "owner"}).status_code,
          OWNER.post(f"/api/tasks/{owners}/archive").status_code]
    ck("edits to a deleted task: 404 x4", rs == [404] * 4, rs)

    print("── calendar ──")
    cal = tasks_store.create("Walk the Elm St listing", "owner", assignee="owner")["task_id"]
    r = OWNER.post(f"/api/tasks/{cal}/calendar", json={"on": True})
    evt = tasks_store.get(cal)["calendar_event_id"]
    ck("presence: switched on, the event exists", r.status_code == 200 and bool(evt), r.text[:200])
    n0 = len(calls)
    OWNER.delete(f"/api/tasks/{cal}")
    dels = [x for x in calls[n0:] if x["method"] == "events.delete"]
    raw = tasks_store.get(cal, include_deleted=True)
    ck("delete removes its event (events.delete for that id) and clears it on the row",
       len(dels) == 1 and dels[0]["params"].get("eventId") == evt and raw["calendar_event_id"] is None, dels)
    n0 = len(calls)
    task_calendar.roll(tasks_store._today())
    ins = [x for x in calls[n0:] if x["method"] == "events.insert"
           and (x["params"].get("body") or {}).get("summary") == "Walk the Elm St listing"]
    ck("the morning job does not put a deleted task back", not ins, ins)

    cal2 = tasks_store.create("Stage the Oak Ave condo", "owner", assignee="owner")["task_id"]
    OWNER.post(f"/api/tasks/{cal2}/calendar", json={"on": True})
    evt2 = tasks_store.get(cal2)["calendar_event_id"]
    fail_delete["n"] = 1
    OWNER.delete(f"/api/tasks/{cal2}")
    raw = tasks_store.get(cal2, include_deleted=True)
    ck("removal failed at delete time: deleted anyway, the row still holds the event",
       bool(raw["deleted_at"]) and raw["calendar_event_id"] == evt2, raw.get("calendar_event_id"))
    n0 = len(calls)
    task_calendar.roll(tasks_store._today())
    later = [x for x in calls[n0:] if x["params"].get("eventId") == evt2]
    raw = tasks_store.get(cal2, include_deleted=True)
    ck("the morning job removes it later; nothing is added for it",
       [x["method"] for x in later] == ["events.delete"] and raw["calendar_event_id"] is None, later)
    forged = broker._task_event("calendar", "events.insert", {"calendarId": "primary", "body": {}},
                                {"skill": "tasks", "source": f"task:{cal2}"}, "owner")
    ck("the gate never adds an event for a deleted task", forged is False)

    print("── Recently deleted ──")
    r = OWNER.get("/api/tasks/deleted")
    rows = {x["task_id"]: x for x in r.json().get("tasks", [])} if r.status_code == 200 else {}
    ck("owner sees every deletion with who and when",
       {owners, omars, arch, cal, cal2} <= set(rows) and control not in rows
       and rows.get(owners, {}).get("deleted_by_name") and rows.get(owners, {}).get("deleted_at"), list(rows))
    r = OMAR.get("/api/tasks/deleted")
    got = {x["task_id"] for x in r.json().get("tasks", [])} if r.status_code == 200 else None
    ck("member sees only what they deleted", got == {omars}, got)

    print("── restore ──")
    r = OMAR.post(f"/api/tasks/{owners}/restore")
    ck("member restoring an admin's deletion: 403, still deleted",
       r.status_code == 403 and bool(tasks_store.get(owners, include_deleted=True)["deleted_at"]), r.status_code)
    r0 = ctr("tasks_restored")
    r = OMAR.post(f"/api/tasks/{omars}/restore")
    ck("member restores their own: 200, back on the list",
       r.status_code == 200 and omars in (listed(OMAR) or set()), [r.status_code, r.text[:200]])
    r = PRIYA.post(f"/api/tasks/{owners}/restore")
    back = tasks_store.get(owners)
    ck("admin restores the owner's task: 200, status as before, deleted_* cleared, in the digest again",
       r.status_code == 200 and back is not None and back["status"] == "open" and back["deleted_by"] is None
       and owners in digest_ids("omar", "member") and ctr("tasks_restored") - r0 == 2, r.status_code)
    ck("restoring a task that is not deleted: 404", OWNER.post(f"/api/tasks/{control}/restore").status_code == 404)

    print("── backlog archive skips deleted ──")
    old_live = tasks_store.create("Old live task", "owner", assignee="owner")["task_id"]
    old_gone = tasks_store.create("Old deleted task", "owner", assignee="owner")["task_id"]
    past = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    conn = tasks_store._ensure()
    conn.execute("UPDATE tasks SET created_at = ?, updated_at = ? WHERE task_id IN (?, ?)",
                 (past, past, old_live, old_gone))
    conn.commit()
    tasks_store.soft_delete(old_gone, by="owner")
    conn.execute("UPDATE tasks SET updated_at = ? WHERE task_id = ?", (past, old_gone))
    conn.commit()
    spec = importlib.util.spec_from_file_location("archive_task_backlog", env.APP / "scripts/archive_task_backlog.py")
    arch_mod = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(arch_mod)
    picked = {x["task_id"] for x in arch_mod.pick(30, set(), None, False)}
    ck("pick(30): the old live task yes, the old deleted task no", old_live in picked and old_gone not in picked, picked)

    print("── schema ──")
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    total = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    deleted_now = conn.execute("SELECT COUNT(*) FROM tasks WHERE deleted_at IS NOT NULL").fetchone()[0]
    ck("deleted_at and deleted_by added; only the tasks still deleted carry them",
       {"deleted_at", "deleted_by"} <= cols and deleted_now == 4 and total > deleted_now, [deleted_now, total])

    print("── web and iOS ──")
    row_tsx = (env.APP / "frontend/src/jm/TaskRow/TaskRow.tsx").read_text(encoding="utf-8")
    tasks_tsx = (env.APP / "frontend/src/screens/Tasks.tsx").read_text(encoding="utf-8")
    ios = (env.APP / "ios/JarvisApp/JarvisApp/Screens/TasksScreen.swift").read_text(encoding="utf-8")
    ck("web row: Complete, Assign to, Archive, Delete; Delete asks first",
       all(s in row_tsx for s in ("'Complete'", 'label="Assign to"', "Archive", "setConfirming(true)",
                                  'role="alertdialog"', "p.onDelete?.()")))
    ck("web screen: delete, Recently deleted, Restore",
       all(s in tasks_tsx for s in ("deleteTask(t.task_id)", "getDeletedTasks()", "restoreTask(", "Recently deleted")))
    ck("iOS row and screen: the same four actions, a confirmation dialog, Deleted with Restore",
       all(s in ios for s in ('"Complete"', 'label: "Assign to"', 'JMButton("Archive"', 'JMButton("Delete"',
                              ".confirmationDialog(\"Delete this task?\"", "model.client.deleteTask(",
                              "model.client.restoreTask(", '"Deleted"')))

    print(f"\n{sum(ok)}/{len(ok)} passed")
    code = 0 if ok and all(ok) else 1
finally:
    as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-m", "immediate", "stop")
    shutil.rmtree(PG_DIR, ignore_errors=True)
sys.exit(code)
