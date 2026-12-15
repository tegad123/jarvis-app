#!/usr/bin/env python3
"""approval_rules: what waits in Approvals and what does not (Yamin phase one).

Runs the real broker.gate_google, approvals, the text and inbox watchers and
the real platform_store SQL against a throwaway Postgres cluster (the real
alembic migration), inside the tasks box (docs/tasks/env.py) with HERMES_HOME
in the box. The stand-ins are Google itself (broker._execute records the call
and answers what Calendar and Gmail answer: events.insert -> the event with an
id; messages.send -> {id, threadId, labelIds}), the person's calendar read
(person_calendar_events returns events in the window, or raises), and the
model (returns what parse_plan would return from its JSON).

Proves:
- off: a calendar add on a person's own calendar waits in Approvals (presence
  twin: on, the same add runs; the ledger has allowed + executed rows and no
  approval);
- on: guests on an automatic add are taken off (no attendees reach Google,
  sendUpdates none, the guests named in the description);
- on: an add the person asked for in Ask Yamin keeps its guests and runs, from
  the real POST /api/broker/google/person route; the same ask from a tainted
  run waits; invite_guests: never takes guests off even then;
- an approved calendar request the owner saw with guests keeps them;
- a send still waits; the approval saves its held reason in words and the
  queue shows it; an old row without one gets words from its class;
- an expired approval reads "Expired" under the rules ("Expired (time
  passed)" without them);
- texts: a hedged appointment goes on as "Tentative: ..." with the reason in
  the description; a clean one goes on as is; a to-do with a time becomes a
  task due that day with the time in its title and nothing on the calendar;
- email: a clash goes on as tentative, guests are not invited, and the receipt
  line says so; a to-do with a time is a task;
- calendar_auto_add and approval_expiry_by_event behave as on under the rules;
- the provisioner block: off by default, bad values refused.

--canary-strip: guests are not taken off; the guest check must FAIL.
--canary-taint: the taint check is skipped; the tainted-ask check must FAIL.

No network, no tenant, never :8700/:8710.
"""
import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
env.reset()
os.environ["HERMES_HOME"] = str(env.BOX)
(env.BOX / "state").mkdir(parents=True, exist_ok=True)
for leftover in ("jarvis_inbox_log.db", "jarvis_imessage_log.db"):
    (env.BOX / "state" / leftover).unlink(missing_ok=True)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"), "JARVIS_SENTINEL_MODE": "enforce",
                   "JARVIS_SWITCH_SENTINEL": "on", "JARVIS_SWITCH_BROKER": "on", "JARVIS_ALLOW_WRITES": "1",
                   "APP_SESSION_SECRET": "verify-approval-rules-not-a-secret",
                   "API_SERVER_KEY": "verify-approval-rules-broker-key"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "rules-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "rules-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="approval-rules-pg-"))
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

    from app import approval_expiry, approval_rules, approvals, broker, google_connection  # noqa: E402
    from app import imessage_watch as w, inbox_watch, platform_db, tasks_store, threads  # noqa: E402
    import app.platform_store as store  # noqa: E402
    import tenant_config  # noqa: E402
    env.assert_isolated()
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")
    ledger_file = w._ledger().execute("PRAGMA database_list").fetchone()["file"]
    if not str(ledger_file).startswith(str(env.BOX)):
        sys.exit(f"REFUSING: the watcher ledger resolved outside the box: {ledger_file}")

    CHI = ZoneInfo("America/Chicago")
    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    def ctr(name):
        return threads.bump_counter(name, 0)

    def setting(rules=None, **legacy):
        c = json.loads(json.dumps(BASE_RUNTIME))
        app_cfg = c.setdefault("app", {})
        for k in ("approval_rules", "calendar_auto_add", "approval_expiry_by_event"):
            app_cfg.pop(k, None)
        if rules is not None:
            app_cfg["approval_rules"] = rules
        for k, v in legacy.items():
            app_cfg[k] = v
        c.setdefault("client", {})["timezone"] = "America/Chicago"
        RUNTIME.write_text(json.dumps(c))
        tenant_config.reset_cache()

    def sql(q, args=()):
        with platform_db.connect() as c:
            return c.execute(q, args).fetchall()

    def counts():
        a = sql("SELECT count(*) AS n FROM approvals")[0]["n"]
        acts = {r["outcome"]: r["n"] for r in sql("SELECT outcome, count(*) AS n FROM actions GROUP BY outcome")}
        return a, acts

    calls, calendar = [], []
    calendar_down = {"on": False}

    def fake_execute(api, version, method, params, klass, person=None):
        calls.append({"api": api, "method": method, "params": json.loads(json.dumps(params)), "person": person})
        if method == "events.insert":
            body = params.get("body") or {}
            ev = {"id": f"evt{len(calls)}", "status": "confirmed", "summary": body.get("summary"),
                  "start": body.get("start"), "end": body.get("end"), "attendees": body.get("attendees") or []}
            calendar.append(ev)
            return {"result": ev}
        if method == "users.messages.send":
            return {"result": {"id": f"gm{len(calls)}", "threadId": f"th{len(calls)}", "labelIds": ["SENT"]}}
        return {"result": {}}

    def fake_events(person, time_min, time_max):
        if calendar_down["on"]:
            raise RuntimeError("calendar read failed (HTTP 502)")
        lo, hi = datetime.fromisoformat(time_min), datetime.fromisoformat(time_max)
        return [e for e in calendar if e.get("start", {}).get("dateTime")
                and lo <= datetime.fromisoformat(e["start"]["dateTime"]) <= hi]

    broker._execute = fake_execute
    broker.person_calendar_events = fake_events
    if "--canary-strip" in sys.argv:
        approval_rules.strip_guests = lambda params: []

    now = datetime.now(CHI)
    tomorrow = (now + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)

    def ev_params(title, start, guests=(), notify=True):
        body = {"summary": title, "description": "verify",
                "start": {"dateTime": start.isoformat(), "timeZone": "America/Chicago"},
                "end": {"dateTime": (start + timedelta(hours=1)).isoformat(), "timeZone": "America/Chicago"}}
        p = {"calendarId": "primary", "body": body}
        if guests:
            body["attendees"] = [{"email": g} for g in guests]
            if notify:
                p["sendUpdates"] = "all"
        return p

    def ctx(source, skill="imessage", run=""):
        return {"run": run, "session": "", "task": "", "skill": skill, "source": source}

    print("── off: a calendar add on a person's own calendar waits ──")
    setting(None)
    a0, acts0 = counts()
    st, out = broker.gate_google("calendar", "v3", "events.insert", ev_params("Appraisal at Oak", tomorrow.replace(hour=9)),
                                 ctx("imessage:g-off"), person="owner")
    a1, acts1 = counts()
    ck("rules off: approval_required, one approval row, nothing sent to Google",
       st == 403 and out.get("error") == "approval_required" and a1 == a0 + 1 and not calls, [st, out.get("error")])

    print("── on: the same add runs ──")
    setting({"enabled": True})
    st, out = broker.gate_google("calendar", "v3", "events.insert", ev_params("Appraisal at Elm", tomorrow.replace(hour=10)),
                                 ctx("imessage:g-on"), person="owner")
    a2, acts2 = counts()
    ck("presence twin: 200, no approval row, ledger +1 allowed +1 executed, one Google call",
       st == 200 and a2 == a1 and acts2.get("allowed", 0) == acts1.get("allowed", 0) + 1
       and acts2.get("executed", 0) == acts1.get("executed", 0) + 1 and len(calls) == 1 and calls[0]["person"] == "owner",
       [st, a1, a2, acts1, acts2])

    print("── on: guests on an automatic add are taken off ──")
    n0, g0 = len(calls), ctr("calendar_add_guests_not_invited")
    st, out = broker.gate_google("calendar", "v3", "events.insert",
                                 ev_params("Showing at Pine", tomorrow.replace(hour=11), ["buyer@client.example"]),
                                 ctx("gmail:m-guests", skill="inbox"), person="owner")
    sent = calls[-1]["params"] if len(calls) > n0 else {}
    ck("added, but no attendees reached Google and nobody was notified",
       st == 200 and not (sent.get("body") or {}).get("attendees") and sent.get("sendUpdates") == "none",
       [st, sent.get("sendUpdates"), (sent.get("body") or {}).get("attendees")])
    ck("the guests are named in the description, counted",
       "Guests not invited: buyer@client.example" in str((sent.get("body") or {}).get("description"))
       and ctr("calendar_add_guests_not_invited") == g0 + 1)

    print("── asked in Ask Yamin: guests kept, from the real person route ──")
    from starlette.requests import Request  # noqa: E402
    turn = {"person_key": "owner", "role": "owner", "thread_id": "th-verify-1", "ended": None}
    broker._turn_person = lambda ref: dict(turn)
    google_connection.person_status = lambda person: {"status": "connected"}

    def person_route(params, run="run-clean-verify"):
        body = json.dumps({"api": "calendar", "version": "v3", "method": "events.insert", "params": params,
                           "ref": "actor:verify"}).encode()
        headers = [(b"authorization", f"Bearer {os.environ['API_SERVER_KEY']}".encode()),
                   (b"content-type", b"application/json")]
        if run:
            headers.append((b"x-jarvis-run", run.encode()))
        scope = {"type": "http", "method": "POST", "path": "/api/broker/google/person", "headers": headers,
                 "client": ("127.0.0.1", 50000), "query_string": b""}

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        res = asyncio.run(broker.post_google_person(Request(scope, receive)))
        if hasattr(res, "status_code"):
            return res.status_code, json.loads(res.body)
        return 200, res

    n0, asked0 = len(calls), ctr("calendar_add_asked_allowed")
    st, out = person_route(ev_params("Lunch with the Kims", tomorrow.replace(hour=12), ["kim@client.example"]))
    sent = calls[-1]["params"] if len(calls) > n0 else {}
    ck("200, the guest reached Google with sendUpdates all, counted",
       st == 200 and [a.get("email") for a in (sent.get("body") or {}).get("attendees") or []] == ["kim@client.example"]
       and sent.get("sendUpdates") == "all" and ctr("calendar_add_asked_allowed") == asked0 + 1, [st, out, sent])

    tainted_run = "run-tainted-verify"
    store.taint(tainted_run, "read an inbound email", "jarvis")
    real_context = broker._context
    broker._context = lambda request: dict(real_context(request), run=tainted_run)
    if "--canary-taint" in sys.argv:
        store.is_tainted = lambda run: False
    n0, a_before = len(calls), counts()[0]
    st, out = person_route(ev_params("Coffee with Ray", tomorrow.replace(hour=13), ["ray@client.example"]))
    broker._context = real_context
    ck("the same ask from a tainted run waits in Approvals; nothing reaches Google",
       st == 403 and out.get("error") == "approval_required" and len(calls) == n0 and counts()[0] == a_before + 1,
       [st, out.get("error")])

    setting({"enabled": True, "invite_guests": "never"})
    n0 = len(calls)
    st, out = person_route(ev_params("Dinner with Lee", tomorrow.replace(hour=18), ["lee@client.example"]))
    sent = calls[-1]["params"] if len(calls) > n0 else {}
    ck("invite_guests: never takes the guests off even when asked",
       st == 200 and not (sent.get("body") or {}).get("attendees"), [st, sent])
    setting({"enabled": True})

    print("── an approved calendar request keeps the guests the owner saw ──")
    setting(None)
    st, held = broker.gate_google("calendar", "v3", "events.insert",
                                  ev_params("Closing at Cedar", tomorrow.replace(hour=15), ["title@escrow.example"]),
                                  ctx("gmail:m-closing", skill="inbox"), person="owner")
    setting({"enabled": True})
    n0 = len(calls)
    approvals.decide(held["approval_id"], "approved", "owner")
    sent = calls[-1]["params"] if len(calls) > n0 else {}
    ck("approved under the rules: the guest is still on it",
       [a.get("email") for a in (sent.get("body") or {}).get("attendees") or []] == ["title@escrow.example"], sent)

    print("── a send still waits, and saves its held reason ──")
    import base64  # noqa: E402
    from email.message import EmailMessage  # noqa: E402
    m = EmailMessage()
    m["To"], m["From"], m["Subject"] = "client@client.example", "assistant@testco.example.com", "Following up"
    m.set_content("Hi there")
    raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
    n0 = len(calls)
    st, out = broker.gate_google("gmail", "v1", "users.messages.send", {"userId": "me", "body": {"raw": raw}},
                                 ctx("chat_thread:th-send", skill="owner-email"))
    row = store.get_approval(out.get("approval_id") or "") or {}
    ck("an external send waits; nothing reaches Google", st == 403 and out.get("error") == "approval_required"
       and len(calls) == n0, [st, out.get("error")])
    ck("the row saves the words and the policy reason",
       str(row.get("reason") or "").startswith("It goes to someone outside the team.")
       and "external_send needs approval" in str(row.get("reason")), row.get("reason"))
    q = approvals.query(person="owner", role="owner")
    shown = next((i for i in q["approvals"] if i["id"] == row.get("id")), {})
    ck("the queue shows held_reason", shown.get("held_reason") == "It goes to someone outside the team.", shown)
    old = store.create_approval(origin="import", user_id="owner", kind="action", skill="owner-email",
                                summary="Old request", action={"type": "google", "api": "gmail"},
                                action_class="external_send", reason="external_send needs approval")
    shown = next((i for i in approvals.query(person="owner")["approvals"] if i["id"] == old), {})
    ck("an old row without saved words gets words from its class",
       shown.get("held_reason") == "It goes to someone outside the team.", shown.get("held_reason"))

    print("── an expired approval reads Expired ──")
    past = now - timedelta(days=2)
    st, held = broker.gate_google("gmail", "v1", "users.messages.send", {"userId": "me", "body": {"raw": raw}},
                                  ctx("chat_thread:th-exp", skill="owner-email"))
    with platform_db.connect() as c:
        c.execute("UPDATE approvals SET status='expired', decided_at=now(), decided_by='sentinel', "
                  "decision_json='{\"expiry\": \"time_passed\"}' WHERE id=%s", (held["approval_id"],))
    item = next(i for i in approvals.query(person="owner")["approvals"] if i["id"] == held["approval_id"])
    ck("rules on: \"Expired\"", item.get("status_label") == "Expired", item.get("status_label"))
    setting(None)
    item = next(i for i in approvals.query(person="owner")["approvals"] if i["id"] == held["approval_id"])
    ck("rules off: \"Expired (time passed)\"", item.get("status_label") == "Expired (time passed)",
       item.get("status_label"))
    setting({"enabled": True})

    print("── texts: tentative, clean, and a to-do with a time ──")
    plans = {}
    w._extract = lambda chat, text, prior, from_me, sent_at="", already="": w.parse_plan(json.dumps(plans[text]))
    w._text = lambda cipher: cipher.decode()
    w._prior = lambda chat, sent_at: []
    w._context = lambda chat, sent_at: ""
    sent_at = (now - timedelta(minutes=1)).isoformat()
    seq = {"n": 0}

    def text(t, plan, from_me=True, chat="Chat V"):
        seq["n"] += 1
        plans[t] = plan
        guid = f"verify-rules-{seq['n']}"
        w._handle({"guid": guid, "chat": chat, "sender": "me" if from_me else chat, "is_from_me": int(from_me),
                   "sent_at": sent_at, "text_cipher": t.encode()})
        r = w._ledger().execute("SELECT note, task_ids FROM seen WHERE guid=?", (guid,)).fetchone()
        return dict(r) if r else {}

    def cal(title, start):
        return {"tasks": [], "calendar": {"title": title, "start": start.isoformat(),
                                          "end": (start + timedelta(hours=1)).isoformat(), "attendees": []}}

    s = tomorrow.replace(hour=14)
    n0, a0 = len(calls), counts()[0]
    note = text(f"Maybe tomorrow at {s.strftime('%-I%p').lower()} for the inspection, let me check",
                cal("Inspection at Birch", s), chat="Chat T1")
    sent = calls[-1]["params"] if len(calls) > n0 else {}
    ck("hedged: on the calendar as Tentative, the reason in the description, no approval",
       note.get("note") == "added to calendar" and (sent.get("body") or {}).get("summary") == "Tentative: Inspection at Birch"
       and "Tentative because the message hedges on it." in str((sent.get("body") or {}).get("description"))
       and counts()[0] == a0, [note, sent.get("body")])
    s2 = tomorrow.replace(hour=16)
    n0 = len(calls)
    note = text(f"Booked, tomorrow at {s2.strftime('%-I%p').lower()} for the listing photos",
                cal("Listing photos at Elm", s2), chat="Chat T2")
    sent = calls[-1]["params"] if len(calls) > n0 else {}
    ck("clean: on the calendar as is", note.get("note") == "added to calendar"
       and (sent.get("body") or {}).get("summary") == "Listing photos at Elm", [note, sent.get("body")])
    s3 = tomorrow.replace(hour=15)
    n0, t0 = len(calls), ctr("imessage_todo_with_time_to_task")
    note = text(f"I'll call Steph back tomorrow at {s3.strftime('%-I%p').lower()}",
                {"tasks": [{"title": "Call Steph back", "deadline": ""}], "calendar": None}, chat="Chat T3")
    ids = [i for i in (note.get("task_ids") or "").split(",") if i]
    task = tasks_store.get(ids[0]) if ids else {}
    ck("a to-do with a time: a task due that day, time in the title, nothing on the calendar",
       len(calls) == n0 and len(ids) == 1 and task.get("deadline") == s3.date().isoformat()
       and task.get("title") == f"Call Steph back at {s3.strftime('%I:%M %p').lstrip('0')}"
       and ctr("imessage_todo_with_time_to_task") == t0 + 1, [note, task, len(calls) - n0])

    print("── email: a clash goes on as tentative, guests not invited ──")
    s4 = tomorrow.replace(hour=17)
    calendar.append({"id": "own1", "summary": "Dentist", "start": {"dateTime": s4.isoformat()}})
    n0 = len(calls)
    line = inbox_watch._calendar("gm-clash", "Walkthrough", "agent@other.example",
                                 {"title": "Walkthrough at 12 Elm", "start": s4.isoformat(), "end": "",
                                  "attendees": ["agent@other.example"]})
    sent = calls[-1]["params"] if len(calls) > n0 else {}
    ck("tentative title, no attendees, the receipt line says so",
       (sent.get("body") or {}).get("summary") == "Tentative: Walkthrough at 12 Elm"
       and not (sent.get("body") or {}).get("attendees")
       and line == "Added to Spencer's calendar as tentative: Walkthrough at 12 Elm. Nobody else was invited.",
       [line, sent.get("body")])
    plan = inbox_watch.parse_plan(json.dumps(
        {"tasks": [], "calendar": {"title": "Sign the DocuSign for 12 Elm", "start": s4.isoformat(), "end": "",
                                   "attendees": []}}))
    out_plan = w.todo_to_task(plan, "inbox")
    ck("email to-do with a time: a task, no calendar",
       out_plan["calendar"] is None and out_plan["tasks"][-1]["deadline"] == s4.date().isoformat(), out_plan)

    print("── the earlier switches behave as on under the rules ──")
    setting({"enabled": True})
    ck("calendar_auto_add and approval_expiry_by_event read as on",
       w.auto_add_on() is True and approval_expiry.on() is True, [w.auto_add_on(), approval_expiry.on()])
    setting(None)
    ck("and off without it", approval_expiry.on() is False)
    setting(None, approval_expiry_by_event={"enabled": True})
    ck("approval_expiry_by_event alone still works", approval_expiry.on() is True)

    print("── the provisioner block ──")
    spec = importlib.util.spec_from_file_location("provision_tenant", env.APP / "scripts" / "provision_tenant.py")
    prov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prov)

    def dies(manifest):
        try:
            prov.approval_rules(manifest)
            return False
        except SystemExit:
            return True

    ck("absent is off, guests ask_only", prov.approval_rules({}) == {"enabled": False, "invite_guests": "ask_only"})
    ck("enabled + never", prov.approval_rules({"approval_rules": {"enabled": True, "invite_guests": "never"}})
       == {"enabled": True, "invite_guests": "never"})
    ck("bad values refused", dies({"approval_rules": {"enabled": "yes"}})
       and dies({"approval_rules": {"invite_guests": "always"}}) and dies({"approval_rules": {"x": 1}}))

    print(f"\n{sum(ok)}/{len(ok)} passed")
    code = 0 if ok and all(ok) else 1
finally:
    stop_pg()
sys.exit(code)
