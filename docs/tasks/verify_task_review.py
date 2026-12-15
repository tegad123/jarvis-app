#!/usr/bin/env python3
"""Tasks from texts wait for review in Approvals (approval_rules, tasks.reviewed_at).

Runs the real text watcher's _add_tasks, tasks_store and the real routes
(GET /api/tasks, GET /api/tasks/review, POST /api/tasks/{id}/review,
GET /api/approvals) through FastAPI's TestClient on app.main, inside the
tasks box (docs/tasks/env.py). Sessions are cookies signed by the app's own
serializer. The approvals queue itself (Postgres) is played by a stand-in that
returns the real query()'s shape; everything about tasks is real SQLite.

Proves:
- off: a task from texts is on the list at once (presence twin of the hide);
- on: it is filed with reviewed_at NULL, is on no list (GET /api/tasks, the
  digest's open_for, query(), counts) and is in its owner's review queue;
  /api/approvals carries tasks_to_review; no "Created a task" feed line yet;
- a second text with the same item while it waits is not filed again;
- someone else sees no review queue and cannot review it (404);
- keep: on the list, reviewed_at set, one feed line; a second answer is 409;
- dismiss: archived, on no open list;
- an older database gains the column with every existing row on the list
  (no row is rewritten).

--canary-unhidden: unreviewed rows are not filtered; the hide check must FAIL.

No network, no tenant, never :8700/:8710.
"""
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import env  # noqa: E402

env.apply()
env.reset()
os.environ["HERMES_HOME"] = str(env.BOX)
(env.BOX / "state").mkdir(parents=True, exist_ok=True)
(env.BOX / "state" / "jarvis_imessage_log.db").unlink(missing_ok=True)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"),
                   "APP_SESSION_SECRET": "verify-task-review-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "JARVIS_ALLOW_WRITES": "1",
                   "JARVIS_SWITCH_SENTINEL": "off"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "review-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "review-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

from fastapi.testclient import TestClient  # noqa: E402
from app import accounts, auth, config, imessage_watch as w, tasks_store, threads  # noqa: E402
import app.main as main  # noqa: E402
import notify  # noqa: E402
import tenant_config  # noqa: E402

env.assert_isolated()
if not os.environ["JARVIS_TASKS_DB"].startswith(str(env.BOX)):
    sys.exit("REFUSING: the tasks store resolved outside the box")
if "--canary-unhidden" in sys.argv:
    tasks_store._REVIEWED = "1 = 1"

ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


def setting(rules):
    c = json.loads(json.dumps(BASE_RUNTIME))
    c.setdefault("app", {}).pop("approval_rules", None)
    if rules is not None:
        c["app"]["approval_rules"] = rules
    c.setdefault("client", {})["timezone"] = "America/Chicago"
    c.setdefault("skills", {}).setdefault("tasks", {})["source"] = "store"
    RUNTIME.write_text(json.dumps(c))
    tenant_config.reset_cache()


def feed(kind, title=None):
    p = Path(notify.feed_path())
    if not p.exists():
        return 0
    n = 0
    for line in p.read_text().splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("kind") == kind and (title is None or title in str(e.get("headline") or "")):
            n += 1
    return n


for key, role in (("owner", "owner"), ("omar", "member")):
    if not accounts.get(key):
        accounts.add(key, role)


def client(person, role):
    c = TestClient(main.app, raise_server_exceptions=False)
    c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
        {"sid": f"s-{person}", "iat": int(time.time()), "person_key": person, "role": role}))
    c.headers.update({"Origin": "http://testserver"})
    return c


OWNER, OMAR = client("owner", "owner"), client("omar", "member")
main.approvals_mod.query = lambda status=None, person=None, role="owner": {
    "approvals": [], "count": 0, "counts": {"pending": 0, "approved": 0, "rejected": 0, "expired": 0}}
main._approvals_on = lambda: None


def listed(c, **q):
    r = c.get("/api/tasks", params=q)
    return [t["title"] for t in (r.json().get("tasks") or [])] if r.status_code == 200 else [f"HTTP {r.status_code}"]


def add(title, guid):
    return w._add_tasks(guid, "Chat R", [{"title": title, "deadline": ""}], w._recent_task_titles())


print("── off: a task from texts is on the list at once ──")
setting(None)
ids = add("Send Jena the HOA docs", "rv-off-1")
ck("presence twin: on the owner's list, reviewed_at not_required",
   "Send Jena the HOA docs" in listed(OWNER)
   and tasks_store.get(ids[0])["reviewed_at"] == tasks_store.REVIEW_NOT_REQUIRED, [ids, listed(OWNER)])

print("── on: it waits for review and is on no list ──")
setting({"enabled": True})
created0 = feed("task.created", "Order the survey for 12 Elm")
waiting0 = threads.bump_counter("tasks_review_waiting", 0)
ids = add("Order the survey for 12 Elm", "rv-on-1")
tid = ids[0] if ids else ""
row = tasks_store.get(tid) or {}
ck("filed with reviewed_at NULL, counted", len(ids) == 1 and row.get("reviewed_at") is None
   and threads.bump_counter("tasks_review_waiting", 0) == waiting0 + 1, row)
ck("on no list: /api/tasks, open_for (digest), query(), counts",
   "Order the survey for 12 Elm" not in listed(OWNER)
   and all(t["task_id"] != tid for t in tasks_store.open_for("owner", "owner"))
   and all(t["task_id"] != tid for t in tasks_store.query())
   and OWNER.get("/api/tasks").json()["counts"]["open"] == tasks_store.counts_for("owner", "owner")["open"],
   listed(OWNER))
ck("no feed line yet", feed("task.created", "Order the survey for 12 Elm") == created0)
rq = OWNER.get("/api/tasks/review")
ck("in the owner's review queue", rq.status_code == 200 and [t["task_id"] for t in rq.json()["tasks"]] == [tid],
   rq.text[:300])
ap = OWNER.get("/api/approvals")
ck("/api/approvals carries tasks_to_review = 1", ap.status_code == 200 and ap.json().get("tasks_to_review") == 1,
   ap.text[:300])

print("── the same item again while it waits is not filed twice ──")
again = add("Order the survey for 12 Elm", "rv-on-2")
ck("not filed again", again == [] and len(OWNER.get("/api/tasks/review").json()["tasks"]) == 1, again)

print("── someone else ──")
other_q = OMAR.get("/api/tasks/review")
other_post = OMAR.post(f"/api/tasks/{tid}/review", json={"decision": "keep"})
ck("omar sees no queue and cannot review it (404); it still waits",
   other_q.status_code == 200 and other_q.json()["tasks"] == [] and other_post.status_code == 404
   and tasks_store.get(tid)["reviewed_at"] is None, [other_q.text[:200], other_post.status_code])

print("── keep ──")
r = OWNER.post(f"/api/tasks/{tid}/review", json={"decision": "keep"})
ck("kept: on the list, reviewed_at set, one feed line",
   r.status_code == 200 and "Order the survey for 12 Elm" in listed(OWNER)
   and tasks_store.get(tid)["reviewed_at"] not in (None, tasks_store.REVIEW_NOT_REQUIRED)
   and feed("task.created", "Order the survey for 12 Elm") == created0 + 1, [r.status_code, r.text[:200]])
r2 = OWNER.post(f"/api/tasks/{tid}/review", json={"decision": "dismiss"})
ck("a second answer is 409 and changes nothing", r2.status_code == 409 and tasks_store.get(tid)["status"] == "open",
   r2.status_code)
bad = OWNER.post(f"/api/tasks/{tid}/review", json={"decision": "maybe"})
ck("an unknown decision is 422", bad.status_code == 422, bad.status_code)

print("── dismiss ──")
ids = add("Text the stager about Friday", "rv-on-3")
d = OWNER.post(f"/api/tasks/{ids[0]}/review", json={"decision": "dismiss"})
ck("dismissed: archived, on no open list, out of the queue",
   d.status_code == 200 and tasks_store.get(ids[0])["status"] == "archived"
   and "Text the stager about Friday" not in listed(OWNER)
   and OWNER.get("/api/tasks/review").json()["tasks"] == [], [d.status_code, d.text[:200]])

print("── an older database gains the column; every existing row stays on the list ──")
old = env.BOX / "old-tasks.db"
old.unlink(missing_ok=True)
conn = sqlite3.connect(old)
conn.executescript("""
CREATE TABLE tasks (task_id TEXT PRIMARY KEY, title TEXT NOT NULL, detail TEXT, assignee TEXT,
  created_by TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'manual', source_ref TEXT,
  priority TEXT NOT NULL DEFAULT 'medium', deadline TEXT, status TEXT NOT NULL DEFAULT 'open',
  stale INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  completed_at TEXT, external_ref TEXT, private INTEGER NOT NULL DEFAULT 0, source_owner TEXT);
""")
now = datetime.now(timezone.utc).isoformat()
conn.execute("INSERT INTO tasks (task_id, title, created_by, source, created_at, updated_at, assignee) "
             "VALUES ('tk_old1', 'Old shared task', 'owner', 'manual', ?, ?, 'owner')", (now, now))
conn.commit()
conn.close()
tasks_store.DB_PATH = old
tasks_store._local.conn = None
tasks_store._initialised = False
tasks_store.init()
cols = {r[1] for r in sqlite3.connect(old).execute("PRAGMA table_info(tasks)")}
ck("the column is added and the old row reads not_required, on the list",
   "reviewed_at" in cols and tasks_store.get("tk_old1")["reviewed_at"] == tasks_store.REVIEW_NOT_REQUIRED
   and any(t["task_id"] == "tk_old1" for t in tasks_store.query()), cols)

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
