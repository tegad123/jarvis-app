#!/usr/bin/env python3
"""The task digest sent by the app, and the mailbox it must not break.

Runs app/digest.py, the broker and the real platform_store SQL against a
throwaway Postgres cluster (the real alembic migration), inside the tasks box
(docs/tasks/env.py) with HERMES_HOME moved into the box. The only stand-ins are
Google itself (broker._execute records the call and answers the shapes Gmail
answers: messages.send -> {id, threadId, labelIds}; messages.get metadata ->
payload.headers) and the connection row's status (connected / needs_reauth).

Proves:
- off unless app.digest.enabled: a passed slot sends nothing;
- on: one tick sends exactly one Gmail message, from the team mailbox to the
  owner, through gate_google (the ledger has the allowed + executed rows under
  skill task-manager, source digest:*), and records its positions keyed on the
  real Message-ID; the state file records the slot as sent by the app;
- a second tick in the same slot sends nothing (presence twin: a later slot sends);
- a slot the old timer already recorded in the shared state file is skipped;
- what is listed: the owner's digest is the team's, her block first; her own
  texts task and someone else's task are in it, a finished task is not;
- mailbox not connected: nothing sent, the slot is NOT used up, one feed alert
  per slot however many ticks fail, a counter per tick; once connected the
  same slot goes out;
- a missing OAuth client file leaves the connection's status as it was;
- inbox watcher: not connected is counted per tick with one feed alert per
  change; mail read more than a day late gets its tasks filed and no receipt,
  fresh mail still gets one;
- short format: overdue, due today, high priority and new since the last
  digest, each task once, numbered in the order the positions record; the
  rest only as counts; a task the person kept from their texts is in it (and
  in the full format), one still waiting for review and an unreviewed texts
  task are not; the reply commands stay;
- team-wide: the owner's (and an admin's) list is exactly their Tasks list,
  so another person's texts task stays out; a member's stays their own; both
  formats group by assignee (recipient first, unassigned last), number every
  listed task 1..N across the blocks in the positions' order, and the full
  format lists every task it is given; past due by more than 90 days is
  hidden from the team-wide digest (90 exactly is kept), counted in the
  header, subject and per-person counts, with 1..N still contiguous; a
  member's own digest is not filtered;
- the provisioner's digest block: off by default, in_app maps to app.digest,
  format full|short, bad values refused.

--canary-shared-state: the app ignores the timer's record; the shared-state
check must FAIL.
--canary-reauth: the old _oauth_client marking; the OAuth check must FAIL.
--canary-no-new: the short digest forgets the last digest; the new-section
check must FAIL.
--canary-member-only: send() treats the owner as a member again; the
grouped-send check must FAIL.
--canary-no-hide: nothing is hidden; the hidden checks must FAIL.

No network, no tenant, never :8700/:8710.
"""
import importlib.util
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
for leftover in ("digest_last_run.json", "digest_sent_by_recipient.json", "jarvis_inbox_log.db"):
    (env.BOX / "state" / leftover).unlink(missing_ok=True)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"), "JARVIS_SENTINEL_MODE": "enforce",
                   "JARVIS_SWITCH_SENTINEL": "on", "JARVIS_SWITCH_BROKER": "on", "JARVIS_ALLOW_WRITES": "1",
                   "APP_SESSION_SECRET": "verify-app-digest-not-a-secret"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="app-digest-pg-"))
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

    from app import accounts, broker, digest, google_connection, inbox, inbox_watch, platform_db  # noqa: E402
    from app import tasks_store, threads  # noqa: E402
    import notify  # noqa: E402
    import tenant_config  # noqa: E402
    env.assert_isolated()
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")
    if not str(digest.state_path()).startswith(str(env.BOX)):
        sys.exit(f"REFUSING: digest state resolved outside the box: {digest.state_path()}")

    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    def ctr(name):
        return threads.bump_counter(name, 0)

    def setting(value):
        c = json.loads(json.dumps(BASE_RUNTIME))
        c.setdefault("app", {}).pop("digest", None)
        if value is not None:
            c["app"]["digest"] = value
        c.setdefault("client", {})["timezone"] = "America/Chicago"
        c.setdefault("skills", {}).setdefault("task-manager", {})["digest_times_local"] = ["05:00", "15:00"]
        RUNTIME.write_text(json.dumps(c))
        tenant_config.reset_cache()

    def sql(q, args=()):
        with platform_db.connect() as c:
            return c.execute(q, args).fetchall()

    def feed(kind):
        p = Path(notify.feed_path())
        if not p.exists():
            return 0
        return sum(1 for line in p.read_text().splitlines() if line.strip() and json.loads(line).get("kind") == kind)

    MAILBOX = "assistant@testco.example.com"
    OWNER = "dana@testco.example.com"
    status = {"status": google_connection.STATUS_CONNECTED, "google_email": MAILBOX}
    google_connection.status_public = lambda: dict(status, connected_at=None, refreshed_at=None)
    calls = []

    def fake_execute(api, version, method, params, klass, person=None):
        calls.append((api, method, params, person))
        if method == "users.messages.send":
            n = len([c for c in calls if c[1] == method])
            return {"result": {"id": f"gm{n}", "threadId": f"th{n}", "labelIds": ["SENT"]}}
        if method == "users.messages.get":
            return {"result": {"id": params["id"], "payload": {"headers": [
                {"name": "Message-ID", "value": f"<{params['id']}@mail.gmail.com>"}]}}}
        if method == "users.messages.modify":
            return {"result": {"id": params["id"], "labelIds": []}}
        raise AssertionError(f"unexpected Google call {api}.{method}")

    broker._execute = fake_execute
    sends = lambda: [c for c in calls if c[1] == "users.messages.send"]

    import identity  # noqa: E402
    _roster = identity.roster
    identity.roster = lambda: {**_roster(), "owner": {}}
    for key in ("dana", "omar"):
        accounts.add(key)
        accounts.set_email(key, f"{key}@testco.example.com")
    mine = [tasks_store.create(t, "jarvis", assignee="dana", priority=p) for t, p in
            (("Call the title company", "high"), ("Order the yard sign", "medium"), ("Book the photographer", "low"))]
    texts = tasks_store.create("Meet with Tony", "jarvis", source="chat", assignee="dana",
                               detail="From Dana's texts, chat: Tony", external_ref="imessage:g1:0",
                               private=True, source_owner="dana")
    theirs = tasks_store.create("Omar's showing prep", "jarvis", assignee="omar")
    finished = tasks_store.create("Already done", "jarvis", assignee="dana")
    tasks_store.set_status(finished["task_id"], "done", "dana")

    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/Chicago")
    today = datetime.now(tz).date()
    at = lambda h, m=0, d=0: datetime(today.year, today.month, today.day, h, m, tzinfo=tz) + timedelta(days=d)

    print("off unless enabled")
    setting(None)
    out = digest.tick(at(5, 10).astimezone(timezone.utc))
    ck("a passed slot with the digest off sends nothing", out["result"] == "off" and not sends(), out)

    print("on: one slot, one email")
    setting({"enabled": True})
    if "--canary-shared-state" in sys.argv:
        digest.load_state = lambda: {}
    out = digest.tick(at(5, 10).astimezone(timezone.utc))
    ck("the 5AM slot sends", out["result"] == "sent", out)
    ck("exactly one Gmail send", len(sends()) == 1, len(sends()))
    from email import message_from_bytes
    import base64
    raw = sends()[0][2]["body"]["raw"] if sends() else ""
    msg = message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))) if raw else {}
    ck("from the team mailbox to the owner, from the org connection",
       msg.get("From") == MAILBOX and msg.get("To") == OWNER and sends()[0][3] is None,
       f"{msg.get('From')} -> {msg.get('To')}")
    from email.header import decode_header, make_header
    subject = str(make_header(decode_header(str(msg.get("Subject") or ""))))
    ck("subject is the digest's: the owner's digest counts the team",
       subject.startswith("[JARVIS] 5 Open Tasks \u2014 5AM"), subject)
    led = sql("SELECT outcome, reason FROM actions WHERE skill='task-manager' AND source_kind='digest' ORDER BY id")
    ck("ledger: allowed then executed, through gate_google's rules",
       [r["outcome"] for r in led] == ["allowed", "executed"]
       and all(r["reason"] in ("scheduled task digest to the owner", "internal_send is auto") for r in led),
       [dict(r) for r in led])
    conn = tasks_store._ensure()
    rows = conn.execute("SELECT position, task_id, rfc_message_id FROM digest_map ORDER BY position").fetchall()
    # Inside a priority the list's own order holds: newest first.
    ck("positions recorded for every listed task: the owner's block first, high first, then Omar's",
       [r["task_id"] for r in rows] == [mine[0]["task_id"], texts["task_id"], mine[1]["task_id"],
                                        mine[2]["task_id"], theirs["task_id"]], [tuple(r) for r in rows])
    ck("keyed on the real Message-ID", rows and rows[0]["rfc_message_id"] == "<gm1@mail.gmail.com>")
    body = msg.get_payload()[0].get_payload(decode=True).decode() if raw else ""
    ck("listed: the owner's open tasks, her own texts task, and Omar's",
       all(t["title"] in body for t in mine + [texts, theirs]))
    ck("left off: the finished task", finished["title"] not in body)
    ck("reply commands kept", "done 9" in body and "priority 7 high" in body)
    st = digest.load_state()
    ck("state: slot recorded as sent by the app", st.get("last_slot", "").endswith("T05:00") and st.get("by") == "app", st)

    print("same slot again; next slot")
    out = digest.tick(at(5, 20).astimezone(timezone.utc))
    ck("a second tick in the slot sends nothing", out["result"] == "already_sent" and len(sends()) == 1, out)
    out = digest.tick(at(15, 5).astimezone(timezone.utc))
    ck("presence twin: the 3PM slot sends", out["result"] == "sent" and len(sends()) == 2, out)

    print("the old timer's record is honoured")
    s = json.loads(digest.state_path().read_text())
    s.update({"last_slot": at(5, d=1).strftime("%Y-%m-%dT%H:%M"), "by": None, "result": "sent"})
    digest.state_path().write_text(json.dumps(s))
    out = digest.tick(at(5, 30, d=1).astimezone(timezone.utc))
    ck("a slot digest_tick.py already sent is skipped", out["result"] == "already_sent" and len(sends()) == 2, out)

    print("mailbox not connected")
    status["status"] = google_connection.STATUS_NEEDS_REAUTH
    a0, c0 = feed("digest.failed"), ctr("digest_not_connected")
    for minute in (5, 10, 15):
        out = digest.tick(at(15, minute, d=1).astimezone(timezone.utc))
    ck("nothing sent", out["result"] == "not_connected" and len(sends()) == 2, out)
    ck("the slot is not used up", digest.load_state()["last_slot"] != at(15, d=1).strftime("%Y-%m-%dT%H:%M"),
       digest.load_state())
    ck("one feed alert for the slot, a counter per tick",
       feed("digest.failed") == a0 + 1 and ctr("digest_not_connected") == c0 + 3,
       f"alerts {feed('digest.failed') - a0}, counter {ctr('digest_not_connected') - c0}")
    status["status"] = google_connection.STATUS_CONNECTED
    out = digest.tick(at(15, 20, d=1).astimezone(timezone.utc))
    ck("connected again: the same slot goes out", out["result"] == "sent" and len(sends()) == 3, out)

    print("a missing OAuth client leaves the connection alone")
    probe = env.BOX / "oauth-probe.py"
    probe.write_text(f"""
import json, os, sys
sys.path.insert(0, {str(env.APP)!r})
os.environ.pop('YAMIN_OAUTH_CLIENT', None); os.environ.pop('GOOGLE_OAUTH_CLIENT', None)
from app import accounts, google_connection as g
c = accounts._ensure()
c.execute("INSERT OR REPLACE INTO google_connection (id, google_email, token_cipher, status, connected_at) "
          "VALUES (1, 'x@testco.example.com', 'cipher', 'connected', '2026-12-01')")
c.commit()
if {('--canary-reauth' in sys.argv)!r}:
    g._mark_last_error('oauth_client_missing')
try:
    g._oauth_client()
except g.OAuthClientMissing:
    pass
g.mark_needs_reauth('OAuthClientMissing')
r = c.execute("SELECT status, last_error FROM google_connection WHERE id=1").fetchone()
print(json.dumps([r['status'], r['last_error']]))
""")
    pr = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True,
                        env={**os.environ, "JARVIS_ACCOUNTS_DB": str(env.BOX / "probe-accounts.db")})
    (env.BOX / "probe-accounts.db").unlink(missing_ok=True)
    got = json.loads(pr.stdout.strip().splitlines()[-1]) if pr.stdout.strip() else pr.stderr[-300:]
    ck("status stays connected, no last_error", got == ["connected", None], got)

    print("inbox watcher")
    status["status"] = google_connection.STATUS_NEEDS_REAUTH
    a0, c0 = feed("inbox.not_watching"), ctr("inbox_watch_not_connected")
    for _ in range(3):
        inbox_watch.tick()
    ck("not connected: counted per tick, one alert",
       ctr("inbox_watch_not_connected") == c0 + 3 and feed("inbox.not_watching") == a0 + 1,
       f"counter {ctr('inbox_watch_not_connected') - c0}, alerts {feed('inbox.not_watching') - a0}")
    status["status"] = google_connection.STATUS_CONNECTED
    receipts = []
    inbox_watch._extract = lambda s, sub, b: {"tasks": [{"title": f"Task from {sub}", "deadline": ""}], "calendar": None}
    inbox_watch._receipt = lambda *a, **k: receipts.append(a[1]) or "sent"
    now_ms = int(time.time() * 1000)

    def mail(gid, age_hours, subject):
        return {"id": gid, "threadId": f"t-{gid}", "internalDate": str(now_ms - int(age_hours * 3600_000)),
                "payload": {"mimeType": "text/plain", "headers": [
                    {"name": "From", "value": "Omar <omar@testco.example.com>"},
                    {"name": "Subject", "value": subject}, {"name": "Message-ID", "value": f"<{gid}@x>"}],
                    "body": {"data": base64.urlsafe_b64encode(b"please do it").decode()}}}

    late0 = ctr("inbox_receipt_skipped_late")
    inbox_watch._handle(None, mail("old1", 72, "TASKS TO ADD"), MAILBOX)
    inbox_watch._handle(None, mail("new1", 1, "Fresh ask"), MAILBOX)
    titles = [r["title"] for r in tasks_store._ensure().execute("SELECT title FROM tasks").fetchall()]
    ck("mail read three days late: its task is filed", "Task from TASKS TO ADD" in titles)
    ck("... and no receipt goes, counted",
       "TASKS TO ADD" not in " ".join(receipts) and ctr("inbox_receipt_skipped_late") == late0 + 1, receipts)
    ck("presence twin: fresh mail gets its receipt", any("Fresh ask" in r for r in receipts), receipts)

    print("short format")
    from app import digest as dg
    yesterday = (today - timedelta(days=1)).isoformat()
    old_at = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    short = {}
    for label, title, fields in (
            ("overdue", "Send the inspection report", {"deadline": yesterday, "priority": "high"}),
            ("today", "Confirm the appraisal", {"deadline": today.isoformat(), "priority": "low"}),
            ("high", "Call the lender back", {"priority": "high"}),
            ("rest1", "Update the CMA", {"priority": "medium"}),
            ("rest2", "File the old flyers", {"priority": "low"})):
        short[label] = tasks_store.create(title, "jarvis", assignee="omar", **fields)
    unreviewed = tasks_store.create("Meet Rita at the bank", "jarvis", source="chat", assignee="omar",
                                    detail="From Omar's texts, chat: Rita", external_ref="imessage:g4:0",
                                    private=True, source_owner="omar")
    conn = tasks_store._ensure()
    conn.execute("UPDATE tasks SET created_at = ? WHERE assignee = 'omar'", (old_at,))
    conn.commit()
    # Dana's sends today are at the real three-per-recipient limit; Omar gets
    # a full digest first, so "new since the last digest" has a last digest.
    OMAR = "omar@testco.example.com"
    setting({"enabled": True, "to": OMAR})
    first = dg.send("5AM", datetime.now(timezone.utc))
    time.sleep(0.01)
    short["new"] = tasks_store.create("Pick up the lockbox", "jarvis", assignee="omar", priority="medium")
    kept = tasks_store.create("Text Jena the HOA docs", "jarvis", source="chat", assignee="omar",
                              detail="From Omar's texts, chat: Jena", external_ref="imessage:g2:0",
                              private=True, source_owner="omar", needs_review=True)
    tasks_store.review(kept["task_id"], "keep", by="omar")
    waiting = tasks_store.create("Ask Tony about the deposit", "jarvis", source="chat", assignee="omar",
                                 detail="From Omar's texts, chat: Tony", external_ref="imessage:g3:0",
                                 private=True, source_owner="omar", needs_review=True)
    if "--canary-no-new" in sys.argv:
        dg.last_sent = lambda to: None
    setting({"enabled": True, "format": "short", "to": OMAR})
    n0 = len(sends())
    out = dg.send("5AM", datetime.now(timezone.utc))
    raw = sends()[-1][2]["body"]["raw"] if len(sends()) == n0 + 1 else ""
    sm = message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))) if raw else None
    sbody = sm.get_payload()[0].get_payload(decode=True).decode() if sm else ""

    def section(name):
        lines, on = [], False
        for line in sbody.splitlines():
            if line.startswith("--- "):
                on = line.startswith(f"--- {name.upper()}")
                continue
            if on and line.startswith("  #"):
                lines.append(line)
            elif on and not line.strip():
                on = False
        return " ".join(lines)

    ck("a full digest to omar first, then the short one: sent, one email",
       first["result"] == "sent" and out["result"] == "sent" and sm is not None,
       [out, [dict(r) for r in sql("SELECT outcome, reason FROM actions ORDER BY id DESC LIMIT 2")]])
    ck("overdue / due today / high priority sections hold their tasks",
       "Send the inspection report" in section("Overdue") and "Confirm the appraisal" in section("Due today")
       and "Call the lender back" in section("High priority"), sbody[:900])
    ck("an overdue high-priority task is listed once",
       sbody.count("Send the inspection report") == 1, sbody.count("Send the inspection report"))
    ck("new since the last digest: the new task and the one kept from texts",
       "Pick up the lockbox" in section("New since") and "Text Jena the HOA docs" in section("New since"),
       section("New since"))
    ck("the rest are counts only", "Update the CMA" not in sbody and "File the old flyers" not in sbody
       and f"Plus {out['counts']['rest']} more open" in sbody and out["counts"]["rest"] >= 2, out.get("counts"))
    ck("left off and uncounted: waiting for review; unreviewed texts task",
       "Ask Tony about the deposit" not in sbody and "Meet Rita at the bank" not in sbody
       and all(t["task_id"] not in (waiting["task_id"], unreviewed["task_id"])
               for t in dg.tasks_for("omar", None)), sbody[:300])
    mapped = conn.execute("SELECT position, task_id FROM digest_map WHERE digest_id = ? ORDER BY position",
                          (out.get("digest_id"),)).fetchall()
    order = [int(line.split("#")[1].split()[0]) for line in sbody.splitlines() if line.startswith("  #")]
    titles_in_order = [line.split(" ", 3)[3].split(" | ")[0] for line in sbody.splitlines() if line.startswith("  #")]
    ck("numbers are the positions recorded, in order",
       order == list(range(1, len(order) + 1)) and [r["position"] for r in mapped] == order
       and [tasks_store.get(r["task_id"])["title"] for r in mapped] == titles_in_order, [order, titles_in_order])
    ck("reply commands kept", "done 9" in sbody and "priority 7 high" in sbody)
    full = dg.build(dg.tasks_for("omar", None), "5AM", datetime.now(timezone.utc))
    ck("full format: the kept texts task is listed too; the unreviewed ones are not",
       "Text Jena the HOA docs" in full["plain"] and "Meet Rita at the bank" not in full["plain"]
       and "Ask Tony about the deposit" not in full["plain"])

    print("team-wide: the owner's digest, one block per person")
    loose = tasks_store.create("Water the staging plants", "jarvis", priority="medium")
    ago = lambda n: (today - timedelta(days=n)).isoformat()
    old = {"d120": tasks_store.create("Ancient: renew the 2025 listing", "jarvis", assignee="dana", deadline=ago(120)),
           "d91": tasks_store.create("Ancient: chase the June invoice", "jarvis", assignee="dana", deadline=ago(91)),
           "d90": tasks_store.create("Edge: return the lockbox key", "jarvis", assignee="dana", deadline=ago(90)),
           "o200": tasks_store.create("Ancient: Omar's spring open house", "jarvis", assignee="omar",
                                      deadline=ago(200), priority="high")}
    team = dg.tasks_for("dana", "owner")
    ids = {t["task_id"] for t in team}
    ck("the owner's list is the team's: Omar's work and an unassigned task are in it",
       theirs["task_id"] in ids and short["rest1"]["task_id"] in ids and loose["task_id"] in ids)
    ck("her own texts task is in it; Omar's texts tasks are not, even the one he kept",
       texts["task_id"] in ids and not ids & {kept["task_id"], unreviewed["task_id"], waiting["task_id"]})
    ck("it is exactly her Tasks list",
       ids == {t["task_id"] for t in tasks_store.query_page(status=tasks_store.ACTIVE, person="dana",
                                                            role="owner", limit=None)[0]})
    ck("an admin's digest is the team's too, without someone else's texts task",
       theirs["task_id"] in {t["task_id"] for t in dg.tasks_for("omar", "admin")}
       and texts["task_id"] not in {t["task_id"] for t in dg.tasks_for("omar", "admin")})
    ck("a member's digest is still only the work given to them",
       {t["assignee"] for t in dg.tasks_for("omar", "member")} == {"omar"})
    if "--canary-member-only" in sys.argv:
        dg.team_wide = lambda role: False
    now_utc = datetime.now(timezone.utc)
    for fmt in ("full", "short"):
        b = (dg.build(team, "3PM", now_utc, me="dana", grouped=True) if fmt == "full"
             else dg.build_short(team, "3PM", now_utc, dg.last_sent(OMAR), me="dana", grouped=True))
        lines = b["plain"].splitlines()
        heads = [line for line in lines if line.startswith("=== ")]
        numbered = [int(line.split("#")[1].split()[0]) for line in lines if line.startswith("  #")]
        block_of = {}
        current = None
        for line in lines:
            if line.startswith("=== "):
                current = line
            elif line.startswith("  #"):
                block_of[int(line.split("#")[1].split()[0])] = current
        ck(f"{fmt}: blocks are the recipient, then the others by name, unassigned last",
           len(heads) == 3 and "DANA" in heads[0].upper() and "OMAR" in heads[1].upper()
           and heads[2].startswith("=== UNASSIGNED"), heads)
        ck(f"{fmt}: every listed task has a number, 1..N without gaps, matching the positions",
           numbered == list(range(1, len(numbered) + 1)) and [p for p, _ in b["positions"]] == numbered
           and len(numbered) == b["counts"]["listed"] > 0, [numbered, b["counts"]])
        assignee_of = {t["task_id"]: t.get("assignee") or "" for t in team}
        ck(f"{fmt}: each number sits in its assignee's block",
           all(("DANA" if assignee_of[tid] == "dana" else "OMAR" if assignee_of[tid] == "omar" else "UNASSIGNED")
               in block_of[p].upper() for p, tid in b["positions"]), b["positions"][:6])
        ck(f"{fmt}: per-person counts add up to the total",
           sum(v["open"] for v in b["people"].values()) == b["counts"]["total"] == len(team), b["people"])
    full_team = dg.build(team, "3PM", now_utc, me="dana", grouped=True)
    ck("full: every open task the owner can see is listed (no cap)",
       full_team["counts"]["listed"] == sum(1 for t in team if t.get("priority") in dg.PRIORITIES) == len(team),
       full_team["counts"])
    short_team = dg.build_short(team, "3PM", now_utc, dg.last_sent(OMAR), me="dana", grouped=True)
    ck("short: Omar's block keeps its sections and counts its rest",
       "Plus" in short_team["plain"] and "more open for" in short_team["plain"]
       and "Update the CMA" not in short_team["plain"], short_team["plain"][-600:])
    # Dana is at the three-a-day limit; Omar has had two today. As an admin
    # his digest is the team's, his own block first.
    accounts.add("omar", "admin")
    print("team-wide: past due by more than 90 days is hidden, and counted")
    if "--canary-no-hide" in sys.argv:
        dg.split_long_overdue = lambda rows, today: (list(rows), [])
    kept, hidden = dg.split_long_overdue(team, today)
    hid = {t["task_id"] for t in hidden}
    ck("hidden: 120, 91 and 200 days past due; kept: exactly 90 days past due",
       hid == {old["d120"]["task_id"], old["d91"]["task_id"], old["o200"]["task_id"]}
       and old["d90"]["task_id"] in {t["task_id"] for t in kept}, sorted(hid))
    for fmt in ("full", "short"):
        b = (dg.build(kept, "3PM", now_utc, me="dana", grouped=True, hidden=hidden) if fmt == "full"
             else dg.build_short(kept, "3PM", now_utc, dg.last_sent(OMAR), me="dana", grouped=True, hidden=hidden))
        lines = b["plain"].splitlines()
        nums = [int(line.split("#")[1].split()[0]) for line in lines if line.startswith("  #")]
        ck(f"{fmt}: the header says how many are hidden", f"+{len(hidden)} older than 90 days hidden" in lines[1]
           and len(hidden) == 3, lines[1])
        ck(f"{fmt}: no hidden task is in the email", not any(t["title"] in b["plain"] for t in hidden))
        ck(f"{fmt}: numbering stays 1..N over the listed tasks, matching the positions",
           nums == list(range(1, len(nums) + 1)) == [p for p, _ in b["positions"]] and b["counts"]["listed"] == len(nums))
        ck(f"{fmt}: subject and counts still count the hidden ones",
           b["counts"]["hidden"] == 3 and b["counts"]["total"] == len(team)
           and b["subject"].startswith(f"[JARVIS] {len(team)} Open Tasks"), [b["subject"], b["counts"]])
        hp = {name: v["hidden"] for name, v in b["people"].items() if v["hidden"]}
        ck(f"{fmt}: hidden counted per person (Dana 2, Omar 1)", sorted(hp.values()) == [1, 2]
           and sum(v["open"] + v["hidden"] for v in b["people"].values()) == len(team), b["people"])
    ck("a member's own digest is not filtered: Omar's 200-day task stays in it",
       old["o200"]["task_id"] in {t["task_id"] for t in dg.tasks_for("omar", "member")})
    n0 = len(sends())
    setting({"enabled": True, "format": "short", "to": OMAR})
    out = dg.send("3PM", now_utc)
    raw = sends()[-1][2]["body"]["raw"] if len(sends()) == n0 + 1 else ""
    sent_body = (message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
                 .get_payload()[0].get_payload(decode=True).decode()) if raw else ""
    sent_heads = [line for line in sent_body.splitlines() if line.startswith("=== ")]
    ck("send(): an admin's short digest goes out grouped, his block first, Dana's work in it",
       out.get("result") == "sent" and len(sent_heads) >= 2 and "OMAR" in sent_heads[0].upper()
       and "Call the title company" in sent_body and "Meet with Tony" not in sent_body,
       [out.get("result"), sent_heads])
    ck("send(): it hides the three and says so; the 90-day one is listed",
       "+3 older than 90 days hidden" in sent_body and "Ancient:" not in sent_body
       and "Edge: return the lockbox key" in sent_body and out.get("counts", {}).get("hidden") == 3,
       [sent_body.splitlines()[1:2], out.get("counts")])
    accounts.add("omar", "member")
    if out.get("result") != "sent":
        print("   (send refused:", out, ")")

    print("provisioner")
    spec = importlib.util.spec_from_file_location("prov", env.APP / "scripts" / "provision_tenant.py")
    prov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prov)
    ck("off by default", prov.app_digest({})["enabled"] is False)
    got = prov.app_digest({"digest": {"in_app": True, "times_local": ["05:00", "15:00"], "to": "S@X.com"}})
    ck("in_app maps to app.digest", got == {"enabled": True, "times_local": ["05:00", "15:00"], "to": "s@x.com",
                                            "format": "full"}, got)
    ck("format short passes through", prov.app_digest({"digest": {"in_app": True, "format": "short"}})["format"] == "short")
    for bad in ({"digest": {"in_app": "yes"}}, {"digest": {"to": "nobody"}}, {"digest": {"bogus": 1}},
                {"digest": {"format": "tiny"}}):
        try:
            prov.app_digest(bad)
            ck(f"refuses {bad}", False)
        except SystemExit:
            ck(f"refuses {bad}", True)

    print(f"\n{sum(ok)}/{len(ok)} passed")
    rc = 0 if all(ok) else 1
finally:
    stop_pg()
    RUNTIME.write_text(json.dumps(BASE_RUNTIME))
sys.exit(rc)
