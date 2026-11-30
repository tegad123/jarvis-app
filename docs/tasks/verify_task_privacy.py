#!/usr/bin/env python3
"""Private-source tasks stay with the source owner, and long lists come back one page.

A task taken from someone's texts or personal mail is visible to the source
owner, an explicit assignee, and a real person who created it. Another admin
does not see it by role. An operator does not see it. Anyone who is not the
source owner and can still see the row gets "From a private source" and no
chat id, phone number, or subject.

Runs in a child process against temp SQLite. Prints one RESULT line.
"""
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

CHILD = r'''
import json
import sys
import time
from fastapi.testclient import TestClient
from app import accounts, config, feed, leads_source, leads_store, tasks_store, threads
sys.path.insert(0, str(config.SHARED))
import identity
identity.roster = lambda: {"dana": {}, "priya": {}, "omar": {}, "maya": {}}
import app.main as main
import signin_mock as sm

mail = lambda who: f"{who}@example.com"
for key in ("dana", "priya", "omar", "maya"):
    accounts.add(key)
    accounts.set_email(key, mail(key))

PHONE = "Mom (+12815550199)"
shared = tasks_store.create("Call the title company", "dana", source="manual")
private = tasks_store.create(
    "Meet with Tony", "jarvis", source="chat", assignee="dana",
    detail=f"From Spencer's texts, chat: {PHONE}",
    source_ref="guid-tony", external_ref="imessage:guid-tony:0",
    private=True, source_owner="dana")
assigned = tasks_store.create(
    "Show Amish the house", "jarvis", source="chat", assignee="omar",
    detail=f"From Spencer's texts, chat: {PHONE}",
    source_ref="guid-amish", external_ref="imessage:guid-amish:0",
    private=True, source_owner="dana")
mailed = tasks_store.create(
    "Reply about the inspection", "jarvis", source="email", assignee="dana",
    detail="From seller@example.com, subject: Friday inspection",
    source_ref="gmsg", external_ref="gmail:gmsg:0",
    private=True, source_owner="dana")

# A row written before the column existed: private stays 0 until the backfill.
conn = tasks_store._ensure()
conn.execute(
    "INSERT INTO tasks (task_id, title, detail, assignee, created_by, source, source_ref, "
    "priority, deadline, status, stale, created_at, updated_at, external_ref, private, source_owner) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
    ("tk_old_text", "Get with Kipp", "From Spencer's texts, chat: Mom (+12815550000)",
     "dana", "jarvis", "chat", "old-guid", "medium", None, "open", 0,
     "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00", "imessage:old-guid:0", 0, None))
conn.commit()
marked = tasks_store.backfill_private()
again = tasks_store.backfill_private()
old = tasks_store.get("tk_old_text")

def titles(person, role, **kw):
    rows, cursor, total = tasks_store.query_page(person=person, role=role, limit=50, **kw)
    return [r["title"] for r in rows], cursor, total, rows

omar_titles, _, omar_total, omar_rows = titles("omar", "member")
dana_titles, _, dana_total, dana_rows = titles("dana", "owner")
priya_titles, _, _, _ = titles("priya", "admin")
op_titles, _, _, _ = titles(None, "operator")
assigned_row = next(r for r in omar_rows if r["task_id"] == assigned["task_id"])
dana_private = next(r for r in dana_rows if r["task_id"] == private["task_id"])

c = TestClient(main.app)

def login(who):
    c.cookies.clear()
    sm.google_signin(c, mail(who))

def task_body(who):
    login(who)
    res = c.get("/api/tasks", params={"limit": 40})
    return res.status_code, res.json(), res.text

omar_status, omar_http, omar_text = task_body("omar")
priya_status, priya_http, priya_text = task_body("priya")
dana_status, dana_http, dana_text = task_body("dana")
missing = c.get(f"/api/tasks/{private['task_id']}/status") if False else None
login("priya")
hidden_status = c.post(f"/api/tasks/{private['task_id']}/status", json={"status": "done"}).status_code
login("omar")
own_status = c.post(f"/api/tasks/{assigned['task_id']}/status", json={"status": "in_progress"}).status_code

event = {"headline": "Created a task: Meet with Tony",
         "attachments": [{"type": "task", "task_id": private["task_id"], "owner_person": "dana"}]}
feed_priya = feed.drop_unseen_tasks([event], "priya", "admin")
feed_dana = feed.drop_unseen_tasks([event], "dana", "owner")
feed_omar = feed.drop_unseen_tasks([event], "omar", "member")
feed_op = feed.drop_unseen_tasks([event], None, "operator")
ask_omar = [r["title"] for r in tasks_store.open_for("omar", "member")]
ask_dana = [r["title"] for r in tasks_store.open_for("dana", "owner")]

# 708 shared tasks plus the ones above. Pages of 40, no skips, no private rows.
bench_conn = tasks_store._ensure()
bench_rows = []
for i in range(708):
    stamp = f"2026-02-01T{(i // 3600) % 24:02d}:{(i // 60) % 60:02d}:{i % 60:02d}+00:00"
    bench_rows.append((
        f"tk_bench_{i:04d}", f"Bench task {i}", None, None, "jarvis", "manual", None,
        "medium", None, "open", 0, stamp, stamp, None, 0, None))
bench_conn.executemany(
    "INSERT INTO tasks (task_id, title, detail, assignee, created_by, source, source_ref, "
    "priority, deadline, status, stale, created_at, updated_at, external_ref, private, source_owner) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bench_rows)
bench_conn.commit()

t0 = time.perf_counter()
first, cursor, page_total = tasks_store.query_page(person="omar", role="member", limit=40)
page_s = time.perf_counter() - t0
seen = list(first)
guard = 0
while cursor and guard < 40:
    guard += 1
    nxt, cursor, _ = tasks_store.query_page(person="omar", role="member", limit=40, cursor=cursor)
    seen.extend(nxt)
t1 = time.perf_counter()
full = tasks_store.query()
full_s = time.perf_counter() - t1
page_bytes = len(json.dumps(first))
full_bytes = len(json.dumps(full))
ids = [r["task_id"] for r in seen]
private_ids = {private["task_id"], mailed["task_id"], "tk_old_text"}

# Leads: a member's own rows, one page. Counts stay on the full visible set.
for i in range(300):
    leads_store.create(f"Lead {i}", owner_person="omar", emit=False)
leads_store.create("Maya lead", owner_person="maya", emit=False)
lt0 = time.perf_counter()
lead_page = leads_source.load(viewer="omar", limit=80)
lead_s = time.perf_counter() - lt0
lead_all = leads_source.load(viewer="omar")

# A long channel: the newest page, then the page before it.
channel = threads.create_thread("Long", creator="dana")
threads.add_member(channel["thread_id"], "omar", "dana")
threads.append_messages(channel["thread_id"], *[
    {"role": "user", "content": f"message {i} " + ("word " * 20), "author": "dana"}
    for i in range(400)
])
ct0 = time.perf_counter()
newest = threads.get_history(channel["thread_id"], limit=61)
chat_s = time.perf_counter() - ct0
oldest_on_page = newest[1]["id"] if len(newest) > 60 else newest[0]["id"]
older = threads.get_history(channel["thread_id"], before_id=newest[0]["id"] if len(newest) > 60 else newest[0]["id"], limit=60)
whole = threads.get_history(channel["thread_id"])

out = {
    "backfill_marked": marked,
    "backfill_again": again,
    "old_private": old["private"],
    "old_owner": old["source_owner"],
    "omar_titles": omar_titles,
    "dana_has_private": private["title"] in dana_titles and mailed["title"] in dana_titles,
    "priya_blocked": private["title"] not in priya_titles and mailed["title"] not in priya_titles,
    "operator_blocked": private["title"] not in op_titles,
    "omar_sees_shared": shared["title"] in omar_titles,
    "omar_misses_private": private["title"] not in omar_titles and mailed["title"] not in omar_titles,
    "assigned_detail": assigned_row["detail"],
    "assigned_ref": assigned_row.get("source_ref"),
    "owner_detail": dana_private["detail"],
    "omar_http": omar_status,
    "priya_http": priya_status,
    "dana_http": dana_status,
    "omar_body_has_phone": PHONE in omar_text,
    "priya_body_has_phone": PHONE in priya_text,
    "dana_body_has_phone": PHONE in dana_text,
    "omar_http_count": omar_http.get("counts", {}).get("open"),
    "dana_http_count": dana_http.get("counts", {}).get("open"),
    "priya_hidden_status": hidden_status,
    "omar_own_status": own_status,
    "feed_priya": len(feed_priya),
    "feed_dana": len(feed_dana),
    "feed_omar": len(feed_omar),
    "feed_operator": len(feed_op),
    "ask_omar_has_tony": private["title"] in ask_omar,
    "ask_omar_has_assigned": assigned["title"] in ask_omar,
    "ask_dana_has_tony": private["title"] in ask_dana,
    "page_len": len(first),
    "page_total": page_total,
    "walked": len(seen),
    "unique": len(set(ids)),
    "walk_has_private": bool(private_ids & set(ids)),
    "page_s": round(page_s, 4),
    "full_s": round(full_s, 4),
    "page_bytes": page_bytes,
    "full_bytes": full_bytes,
    "full_rows": len(full),
    "lead_page": len(lead_page["leads"]),
    "lead_next": lead_page["next_offset"],
    "lead_count": lead_page["count"],
    "lead_due": lead_page["counts"].get("due"),
    "lead_all": lead_all["count"],
    "lead_s": round(lead_s, 4),
    "maya_in_omar": any(l["name"] == "Maya lead" for l in lead_page["leads"]),
    "chat_page": len(newest),
    "chat_older": len(older),
    "chat_whole": len(whole),
    "chat_s": round(chat_s, 4),
    "chat_newest_is_last": newest[-1]["content"].startswith("message 399"),
    "chat_older_before": older[-1]["id"] < newest[0]["id"] if older else False,
}
print("RESULT " + json.dumps(out))
'''


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="verify-task-privacy-") as tmp:
        box = pathlib.Path(tmp)
        shared = box / "skills" / "_shared"
        shared.mkdir(parents=True)
        for name, src in vlt.SHARED.items():
            (shared / name).write_text(src)
        (box / "hermes" / "state").mkdir(parents=True)
        team = {"people": {
            "dana": {"name": "Dana Owner", "display_name": "Dana", "roles": ["owner"]},
            "priya": {"name": "Priya Admin", "display_name": "Priya", "roles": ["admin"]},
            "omar": {"name": "Omar Agent", "display_name": "Omar", "roles": ["member"]},
            "maya": {"name": "Maya Agent", "display_name": "Maya", "roles": ["member"]},
        }}
        (box / "identity.json").write_text(json.dumps(team))
        (box / "runtime.json").write_text(json.dumps(
            {"client": {"timezone": "America/Chicago", "slug": "lt"},
             "skills": {"leads": {"source": "store"}, "tasks": {"source": "store"}}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_"))}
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
            "JARVIS_ATTACHMENTS_DIR": str(box / "attachments"),
            "JARVIS_TASKS_DB": str(box / "tasks.db"),
            "JARVIS_ACTIVITY_FEED": str(box / "feed.jsonl"),
            "JARVIS_TEAM_FILE": str(box / "hermes" / "state" / "team.json"),
            "JARVIS_TASKS_SOURCE": "store",
            "JARVIS_LEADS_SOURCE": "store",
            "JARVIS_SWITCH_SENTINEL": "off",
            "APP_SESSION_SECRET": "verify-task-privacy-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_GOOGLE_OAUTH_MOCK": "1",
            "APP_TENANT_SLUG": "lt",
            "APP_LOGIN_MAX_FAILURES": "1000",
        })
        proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                              capture_output=True, text=True, timeout=180)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    if not line:
        print(proc.stdout[-2000:])
        print(proc.stderr[-4000:])
        return 1
    r = json.loads(line[-1][7:])
    checks = [
        ("backfill marks the old text task", r["backfill_marked"] == 1, r["backfill_marked"]),
        ("backfill again is a no-op", r["backfill_again"] == 0, r["backfill_again"]),
        ("old row is private and owned by its assignee", r["old_private"] == 1 and r["old_owner"] == "dana",
         (r["old_private"], r["old_owner"])),
        ("member sees the shared task", r["omar_sees_shared"], r["omar_titles"]),
        ("member does not see the owner's texts or mail", r["omar_misses_private"], r["omar_titles"]),
        ("owner sees their private tasks", r["dana_has_private"], True),
        ("other admin does not", r["priya_blocked"], r["priya_blocked"]),
        ("operator does not", r["operator_blocked"], r["operator_blocked"]),
        ("assignee sees a redacted source line", r["assigned_detail"] == "From a private source"
         and not r["assigned_ref"], r["assigned_detail"]),
        ("source owner still sees the chat line", "texts, chat:" in (r["owner_detail"] or ""), r["owner_detail"]),
        ("member HTTP list has no phone number", r["omar_http"] == 200 and not r["omar_body_has_phone"],
         r["omar_http"]),
        ("admin HTTP list has no phone number", r["priya_http"] == 200 and not r["priya_body_has_phone"],
         r["priya_http"]),
        ("owner HTTP list still has the phone number", r["dana_http"] == 200 and r["dana_body_has_phone"],
         r["dana_http"]),
        ("member open count is smaller than the owner's",
         r["omar_http_count"] < r["dana_http_count"], (r["omar_http_count"], r["dana_http_count"])),
        ("admin cannot change a private task", r["priya_hidden_status"] == 404, r["priya_hidden_status"]),
        ("assignee can move their own task", r["omar_own_status"] == 200, r["omar_own_status"]),
        ("activity hides the private title from admin, member, and operator",
         r["feed_priya"] == 0 and r["feed_omar"] == 0 and r["feed_operator"] == 0 and r["feed_dana"] == 1,
         (r["feed_priya"], r["feed_omar"], r["feed_operator"], r["feed_dana"])),
        ("ask list hides the private title from the member and shows the assigned one",
         not r["ask_omar_has_tony"] and r["ask_omar_has_assigned"] and r["ask_dana_has_tony"],
         (r["ask_omar_has_tony"], r["ask_omar_has_assigned"], r["ask_dana_has_tony"])),
        ("a page is 40 of the member's tasks", r["page_len"] == 40 and r["page_total"] == r["walked"],
         (r["page_len"], r["page_total"], r["walked"])),
        ("paging visits each visible task once and no private one",
         r["unique"] == r["walked"] and not r["walk_has_private"], (r["unique"], r["walk_has_private"])),
        ("the page is smaller than the full table", r["page_bytes"] < r["full_bytes"],
         (r["page_bytes"], r["full_bytes"], r["page_s"], r["full_s"], r["full_rows"])),
        ("leads page is 80 of the member's own, with a next page",
         r["lead_page"] == 80 and r["lead_next"] == 80 and r["lead_count"] == 300 and not r["maya_in_omar"],
         (r["lead_page"], r["lead_next"], r["lead_count"], r["maya_in_omar"], r["lead_s"])),
        ("a long thread returns the newest page, not all 400",
         r["chat_page"] == 61 and r["chat_newest_is_last"] and r["chat_older"] == 60
         and r["chat_older_before"] and r["chat_whole"] == 400,
         (r["chat_page"], r["chat_older"], r["chat_whole"], r["chat_s"])),
    ]
    failed = 0
    for name, ok, detail in checks:
        print(("ok  " if ok else "FAIL") + " " + name + ("" if ok else f"  {detail!r}"))
        failed += not ok
    print(f"page {r['page_bytes']} bytes in {r['page_s']}s; full table {r['full_bytes']} bytes, {r['full_rows']} rows, {r['full_s']}s")
    print(f"leads page {r['lead_s']}s; chat page {r['chat_s']}s for {r['chat_whole']} messages")
    print(f"{len(checks) - failed}/{len(checks)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
