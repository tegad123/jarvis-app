#!/usr/bin/env python3
"""approval_expiry_by_event: an approval for an event at a set time expires
once the event has ended, labelled "Expired (time passed)"; everything else
(to-dos on the calendar, sends, config changes) waits for the owner. Identical
pending requests are filed once. A calendar hold from a text gets a title
that names what, where and with whom when the text does.

Runs the real platform_store SQL against a throwaway Postgres cluster (initdb
in a temp dir, socket only, the real alembic migration), inside the tasks box
(docs/tasks/env.py) for runtime.json and counters. The only stand-in is
push.approval_waiting, which records instead of notifying.

Proves:
- off by default: a 25-hour-old request for a future event expires (the
  24-hour rule, label "not decided within 24 hours"); presence twin: the same
  request with the setting on stays pending;
- on: a past event expires once, as time passed, counted, with an audit row;
  a future event stays pending with expires_at = its end; a to-do on the
  calendar, a send and a config change filed days ago stay pending with no
  expiry shown, and can still be decided by signed callback;
- a row filed under the 24-hour rule is judged by what it is once the setting
  is on, and its expires_at is brought in line;
- an all-day event lasts to the end of its day (Google's end date is exclusive);
- an identical pending request returns the waiting id, writes no row, pushes
  nothing and leaves a `deduped` audit row; a different start, title or body
  is a new request, and so is a repeat of one already decided;
- generic titles are filled from the text; nothing invented when the text
  names nothing; times and weekdays are not read as addresses;
- an unreadable setting is counted and treated as off;
- the provisioner block defaults off and refuses bad values.

--canary-todo stops treating to-dos as to-dos: the to-do check must FAIL.
--canary-dedupe turns the duplicate lookup off: the dedupe check must FAIL.

No network, no tenant, never :8700/:8710.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
for stale in (env.BOX / "threads.db",):
    stale.unlink(missing_ok=True)
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())
os.environ["APP_SESSION_SECRET"] = "verify-approval-expiry-not-a-secret"

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="apr-expiry-pg-"))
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


try:
    from alembic import command
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", str(env.APP / "app" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"postgresql+psycopg://postgres@/postgres?host={PG_DIR}")
    command.upgrade(cfg, "head")
    os.environ["JARVIS_PG_DSN"] = f"host={PG_DIR} dbname=postgres user=postgres"

    from app import approval_expiry as ax, approvals, imessage_watch as w, platform_db, push, threads  # noqa: E402
    import app.platform_store as store  # noqa: E402
    import tenant_config  # noqa: E402
    env.assert_isolated()
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")

    pushed = []
    push.approval_waiting = lambda aid, user, action: pushed.append(aid)
    if "--canary-todo" in sys.argv:
        ax.is_todo = lambda title: False
    if "--canary-dedupe" in sys.argv:
        store.pending_duplicate = lambda *a, **k: None

    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    def ctr(name):
        return threads.bump_counter(name, 0)

    def setting(value):
        c = json.loads(json.dumps(BASE_RUNTIME))
        c.setdefault("app", {}).pop("approval_expiry_by_event", None)
        if value is not None:
            c["app"]["approval_expiry_by_event"] = value
        RUNTIME.write_text(json.dumps(c))
        tenant_config.reset_cache()

    def sql(q, args=()):
        with platform_db.connect() as c:
            return c.execute(q, args).fetchall()

    def row(aid):
        return store.get_approval(aid)

    def audit(outcome, aid):
        return sql("SELECT count(*) AS n FROM actions WHERE event='approval' AND outcome=%s AND approval_id=%s",
                   (outcome, aid))[0]["n"]

    now = datetime.now(timezone.utc)

    def cal(title, start, end=None, person="owner"):
        body = {"summary": title, "start": {"dateTime": start.isoformat(), "timeZone": "America/Chicago"},
                "end": {"dateTime": (end or start + timedelta(hours=1)).isoformat(), "timeZone": "America/Chicago"}}
        return {"type": "google", "api": "calendar", "version": "v3", "method": "events.insert",
                "params": {"calendarId": "primary", "body": body}, "person": person}

    def file(action, created, summary=None, kind="action", origin="broker", skill="imessage"):
        title = (action.get("params") or {}).get("body", {}).get("summary") or action.get("title") or "x"
        return store.create_approval(origin=origin, user_id="owner", kind=kind, skill=skill,
                                     summary=summary or f"Add '{title}' to the calendar", action=action,
                                     created_at=created)

    def view(aid):
        return next(i for i in approvals.query(person="owner")["approvals"] if i["id"] == aid)

    print("off by default: the 24-hour rule")
    setting(None)
    old_future = file(cal("Showing at 934 Dorothy St", now + timedelta(days=2)), now - timedelta(hours=25))
    store.expire_due(now)
    r = row(old_future)
    ck("a 25-hour-old request for a future event expires with the setting off",
       r["status"] == "expired" and r["decided_by"] == "sentinel", r["status"])
    ck("it is labelled as not decided within 24 hours, not as rejected",
       view(old_future).get("status_label") == ax.LABEL_LEGACY, view(old_future).get("status_label"))

    print("on: by what the request is")
    setting({"enabled": True})
    twin = file(cal("Showing at 212 E 24th", now + timedelta(days=2)), now - timedelta(hours=25))
    past = file(cal("Dinner with Matt", now - timedelta(hours=3)), now - timedelta(days=2))
    future_end = now + timedelta(days=1, hours=1)
    future = file(cal("Meeting with Tony", now + timedelta(days=1), future_end), now - timedelta(days=2))
    todo = file(cal("Call Steph back", now - timedelta(days=4)), now - timedelta(days=5))
    todo_sign = file(cal("Sign DocuSign document for closing", now - timedelta(days=3)), now - timedelta(days=5))
    send = file({"action": "send_email", "to": "x@client.example", "subject": "s", "body": "b"},
                now - timedelta(days=5), summary="Send a follow-up", origin="producer", skill="owner-email")
    conf = file({"changes": [{"key": "k", "current": 1, "proposed": 2}]}, now - timedelta(days=5),
                summary="Change a setting", kind="config-change", origin="producer", skill="jarvis")
    producer_past = file({"action": "create_event", "title": "Showing", "start": (now - timedelta(hours=5)).isoformat(),
                          "end": (now - timedelta(hours=4)).isoformat()}, now - timedelta(days=1),
                         summary="Add a showing", origin="producer", skill="email-to-calendar")
    all_day = file({"type": "google", "api": "calendar", "method": "events.insert",
                    "params": {"body": {"summary": "Open house", "start": {"date": now.date().isoformat()},
                                        "end": {"date": (now.date() + timedelta(days=1)).isoformat()}}}},
                   now - timedelta(days=2))
    with platform_db.connect() as c:
        c.execute("UPDATE approvals SET expires_at=%s WHERE id=%s", (now - timedelta(hours=1), twin))
    e0 = ctr("approval_expired_time_passed")
    n = store.expire_due(now)
    ck("presence twin: the same 25-hour-old future event stays pending with the setting on",
       row(twin)["status"] == "pending", row(twin)["status"])
    ck("a row filed under the 24-hour rule gets its event's end as expires_at",
       row(twin)["expires_at"] == ax.due(row(twin)["action_json"], row(twin)["created_at"], True))
    ck("an event that has ended expires", row(past)["status"] == "expired", row(past)["status"])
    ck("... recorded as time passed, with when it ended",
       (row(past)["decision_json"] or {}).get("expiry") == ax.TIME_PASSED
       and (row(past)["decision_json"] or {}).get("event_ends"))
    ck("... labelled 'Expired (time passed)'", view(past).get("status_label") == "Expired (time passed)")
    ck("... with an expired row in the audit log", audit("expired", past) == 1)
    ck("a producer's create_event that has ended expires too", row(producer_past)["status"] == "expired")
    ck("exactly the two ended events expired, counted",
       n == 2 and ctr("approval_expired_time_passed") == e0 + 2, f"n={n}")
    ck("an event still to come stays pending, expiring at its end",
       row(future)["status"] == "pending" and row(future)["expires_at"] == future_end)
    ck("a to-do on the calendar whose slot passed days ago stays pending",
       row(todo)["status"] == "pending" and row(todo_sign)["status"] == "pending",
       f"{row(todo)['status']}/{row(todo_sign)['status']}")
    ck("a send and a config change filed 5 days ago stay pending",
       row(send)["status"] == "pending" and row(conf)["status"] == "pending")
    ck("an all-day event today is still on", row(all_day)["status"] == "pending")
    store.expire_due(now + timedelta(days=1))
    ck("... and expires once its day is over", row(all_day)["status"] == "expired")
    v = view(todo)
    ck("a request that never expires shows no expiry", v["expires_at"] is None and row(todo)["expires_at"] == ax.NEVER)
    ck("an event shows its end as expiry", datetime.fromisoformat(view(future)["expires_at"]) == future_end)
    token = v["callbacks"]["reject"]
    answer = approvals.answer_from_callback(todo, token, "owner")
    ck("its signed callback is accepted now", answer["decision"] == approvals.REJECTED)
    decided = approvals.decide(todo, "rejected", "owner")
    ck("the owner can still decide it", decided["status"] == "rejected"
       and decided["status_label"] == "Rejected" and decided["decided_by"] == "owner")
    store.expire_due(now + timedelta(days=400))
    ck("a year on, the send and the config change are still pending",
       row(send)["status"] == "pending" and row(conf)["status"] == "pending")

    print("identical pending requests are filed once")
    start = now + timedelta(days=3)
    total = lambda: sql("SELECT count(*) AS n FROM approvals")[0]["n"]  # noqa: E731
    first = file(cal("Showing at 11 Tiel Way", start), now)
    rows0, push0, d0 = total(), len(pushed), ctr("approval_duplicate_skipped")
    again = file(cal("Showing at 11 Tiel Way", start), now)
    ck("an identical request returns the waiting one's id", again == first, f"{again} vs {first}")
    ck("... writes no new row and pushes nothing", total() == rows0 and len(pushed) == push0,
       f"rows {rows0}->{total()} pushes {push0}->{len(pushed)}")
    ck("... and is a deduped row in the audit log, counted",
       audit("deduped", first) == 1 and ctr("approval_duplicate_skipped") == d0 + 1)
    other_time = file(cal("Showing at 11 Tiel Way", start + timedelta(hours=2)), now)
    other_title = file(cal("Showing at 212 E 24th", start), now)
    ck("presence twin: a different start or title is a new request, and pushes",
       len({first, other_time, other_title}) == 3 and len(pushed) == push0 + 2)
    s1 = file({"action": "send_email", "to": "a@client.example", "subject": "Hi", "body": "one"}, now,
              summary="Send hi", origin="producer", skill="owner-email")
    s2 = file({"action": "send_email", "to": "a@client.example", "subject": "Hi", "body": "one"}, now,
              summary="Send hi", origin="producer", skill="owner-email")
    s3 = file({"action": "send_email", "to": "a@client.example", "subject": "Hi", "body": "two"}, now,
              summary="Send hi", origin="producer", skill="owner-email")
    ck("an identical send is filed once; a different body is new", s1 == s2 and s3 != s1)
    approvals.decide(first, "rejected", "owner")
    after = file(cal("Showing at 11 Tiel Way", start), now)
    ck("a repeat of a decided request is filed anew", after != first and row(after)["status"] == "pending")

    print("titles")
    cases = [
        ("Appointment", [], "Showing at 934 Dorothy St with Jena tomorrow at 3pm", "Showing at 934 Dorothy St with Jena"),
        ("", [], "Dinner with Shu Liu Friday 7pm", "Dinner with Shu Liu"),
        ("Meeting", ["Walk 212 E 24th with the buyer"], "ok 10am works", "Walk 212 E 24th with the buyer"),
        ("Photos w/Jorge - 934 Dorothy Street", [], "photos 10am", "Photos w/Jorge - 934 Dorothy Street"),
        ("Appointment", [], "see you at 2:30 Tomorrow", "Appointment"),
        ("Appointment", [], "yes 10 Monday works", "Appointment"),
        ("", [], "inspection at 1320 Alexander St 9am", "Inspection at 1320 Alexander St"),
    ]
    for title, tasks, text, want in cases:
        got = w.meaningful_title(title, tasks, text)
        ck(f"{title or '(none)'!r} + {text!r} -> {want!r}", got == want, got)
    f0, g0 = ctr("imessage_calendar_title_filled"), ctr("imessage_calendar_title_generic")
    s = (now + timedelta(days=1)).isoformat()
    plan = w._complete_plan({"tasks": [], "calendar": {"title": "Appointment", "start": s, "end": "", "attendees": []}},
                            "Showing at 934 Dorothy St with Jena tomorrow at 3pm", now.isoformat(), [])
    ck("a held invite from a text gets the filled title, counted",
       plan["calendar"]["title"] == "Showing at 934 Dorothy St with Jena"
       and ctr("imessage_calendar_title_filled") == f0 + 1)
    plan = w._complete_plan({"tasks": [], "calendar": {"title": "Appointment", "start": s, "end": "", "attendees": []}},
                            "yes 3pm tomorrow works", now.isoformat(), [])
    ck("a text that names nothing keeps 'Appointment', counted as generic",
       plan["calendar"]["title"] == "Appointment" and ctr("imessage_calendar_title_generic") == g0 + 1)

    print("setting and provisioner")
    RUNTIME.write_text("{not json")
    tenant_config.reset_cache()
    u0 = ctr("approval_expiry_setting_unreadable")
    real_get = tenant_config.get
    tenant_config.get = lambda *a, **k: (_ for _ in ()).throw(ValueError("unreadable"))
    try:
        ck("an unreadable setting is counted and treated as off",
           ax.on() is False and ctr("approval_expiry_setting_unreadable") == u0 + 1)
    finally:
        tenant_config.get = real_get
    setting({"enabled": True})
    ck("enabled: true reads as on", ax.on() is True)
    setting({"enabled": "true"})
    ck("enabled: 'true' (a string) reads as off", ax.on() is False)
    spec = importlib.util.spec_from_file_location("prov", env.APP / "scripts" / "provision_tenant.py")
    prov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prov)

    def dies(m):
        try:
            prov.approval_expiry_by_event(m)
        except SystemExit:
            return True
        return False

    ck("the provisioner block defaults off, takes enabled: true, refuses bad values",
       prov.approval_expiry_by_event({}) == {"enabled": False}
       and prov.approval_expiry_by_event({"approval_expiry_by_event": {"enabled": True}}) == {"enabled": True}
       and dies({"approval_expiry_by_event": {"enabled": "yes"}})
       and dies({"approval_expiry_by_event": {"after": "24h"}})
       and dies({"approval_expiry_by_event": True}))
    setting(None)
finally:
    stop_pg()
    RUNTIME.write_text(json.dumps(BASE_RUNTIME))

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
