#!/usr/bin/env python3
"""calendar_auto_add: a passing invite with a future start goes straight onto
the owner's own calendar; past, now-ish and duplicate ones are dropped;
anything ambiguous waits in Approvals as before.

Drives the real imessage_watch._handle and approvals.auto_approve_calendar
inside the tasks box (docs/tasks/env.py), with HERMES_HOME and runtime.json
in the box. The setting is read through the real tenant_config from the box
runtime.json. Stand-ins return only what the real ones return:
- the model returns what parse_plan would return from its JSON;
- gate_google files an approval row with the real columns and returns the
  real held answer (403, approval_required, approval_id);
- the platform store keeps those rows in memory; resolve_approval is the
  same conditional pending -> decided update; expire_due must never run;
- execute_approved returns the real shape ({state, status, grant_id,
  action_id, event_id}) and puts the event on a fake calendar;
- person_calendar_events reads that calendar, or raises like a failed read.

Proves:
- off by default: a passing invite waits in Approvals (presence twin: the same
  kind of invite with the setting on is added, approved by the setting, once);
- auto-approval never expires other pending rows;
- a start within 15 minutes is dropped (presence twin: 20 minutes out is added);
- someone else's text, tentative wording, a time that reads two ways, a
  calendar that cannot be read, and another event at that exact time each
  leave the invite in Approvals, counted;
- an event already on the calendar is not filed at all;
- the 14-day dedupe still holds a repeat back with the setting on;
- a failed creation is counted;
- auto_approve_calendar refuses anything but a pending calendar insert;
- an unreadable setting is counted and treated as off;
- the provisioner block defaults off and refuses bad values.

--canary-now turns the now-ish drop off: that check must FAIL.
--canary-calendar makes the calendar read return nothing: the
"already on the calendar" check must FAIL.

No network, no tenant, never :8700/:8710. Prints only the fixtures' own words.
"""
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
BOX_HOME = env.BOX / "autocal-hermes"
os.environ["HERMES_HOME"] = str(BOX_HOME)
(BOX_HOME / "state").mkdir(parents=True, exist_ok=True)
for stale in (env.BOX / "tasks.db", env.BOX / "threads.db", BOX_HOME / "state" / "jarvis_imessage_log.db"):
    stale.unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "autocal-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "autocal-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

from app import approvals, broker, imessage_watch as w, threads  # noqa: E402
import app.platform_store as platform_store  # noqa: E402
import tenant_config  # noqa: E402

env.assert_isolated()
CHI = ZoneInfo("America/Chicago")
ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


def counter(name):
    return threads.bump_counter(name, 0)


def setting(value):
    """value: None removes the block; a dict is written as app.calendar_auto_add."""
    cfg = json.loads(json.dumps(BASE_RUNTIME))
    cfg.setdefault("app", {}).pop("calendar_auto_add", None)
    if value is not None:
        cfg["app"]["calendar_auto_add"] = value
    RUNTIME.write_text(json.dumps(cfg))
    os.environ["JARVIS_RUNTIME_CONFIG"] = str(RUNTIME)
    tenant_config.reset_cache()


ledger_file = w._ledger().execute("PRAGMA database_list").fetchone()["file"]
if not str(ledger_file).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: the watcher ledger resolved outside the box: {ledger_file}")

if "--canary-now" in sys.argv:
    w.NOW_ISH = timedelta(days=-1)

now = datetime.now(CHI)
sent = now - timedelta(minutes=1)
tomorrow = (now + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
later = (now + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)

plans, gate_calls, executed, expired = {}, [], [], []
rows = {}
calendar = []
calendar_down = {"on": False}
execute_fails = {"on": False}


def at(day, hour):
    return day.replace(hour=hour)


def clock(t):
    return t.strftime("%-I %p").lower().replace(" ", "")


def fake_extract(chat, new_text, prior, from_me, sent_at="", already=""):
    return w.parse_plan(json.dumps(plans.get(new_text, {"tasks": [], "calendar": None})))


def fake_gate(api, version, method, params, ctx, person=None):
    gate_calls.append({"summary": params["body"]["summary"], "start": params["body"]["start"]["dateTime"]})
    aid = f"appr-{len(rows) + 1}"
    rows[aid] = {
        "id": aid, "origin": "broker", "user_id": "", "kind": "action", "skill": ctx.get("skill"),
        "summary": f"calendar events.insert {params['body']['summary']}", "action_class": "write",
        "action_json": {"type": "google", "api": api, "version": version, "method": method,
                        "params": params, "person": person},
        "reason": "a person's write is approved by its owner", "source_kind": "", "source_id": "",
        "status": "pending", "created_at": datetime.now(timezone.utc), "decided_at": None,
        "decided_by": None, "decision_json": None,
    }
    return 403, {"error": "approval_required", "detail": "Waiting for approval.", "approval_id": aid}


def fake_get(aid):
    row = rows.get(aid)
    return dict(row) if row else None


def fake_resolve(aid, status, decided_by, decision):
    row = rows.get(aid)
    if not row or row["status"] != "pending":
        return False
    row.update(status=status, decided_by=decided_by, decision_json=dict(decision),
               decided_at=datetime.now(timezone.utc))
    return True


def fake_annotate(aid, extra):
    rows[aid]["decision_json"] = {**(rows[aid]["decision_json"] or {}), **extra}


def fake_expire(now_):
    expired.append(now_)
    return 0


def fake_execute(row, scope, decided_by):
    executed.append({"id": row["id"], "scope": scope, "by": decided_by})
    if execute_fails["on"]:
        return {"state": "failed", "status": 500, "grant_id": "g1", "action_id": None,
                "reason": "Google refused the request."}
    body = row["action_json"]["params"]["body"]
    calendar.append({"id": f"evt{len(executed)}", "summary": body["summary"], "start": body["start"]})
    return {"state": "executed", "status": 200, "grant_id": "g1", "action_id": f"act{len(executed)}",
            "event_id": f"evt{len(executed)}"}


def fake_events(person, time_min, time_max):
    if calendar_down["on"]:
        raise RuntimeError("calendar read failed (HTTP 502)")
    if "--canary-calendar" in sys.argv:
        return []
    lo, hi = datetime.fromisoformat(time_min), datetime.fromisoformat(time_max)
    return [e for e in calendar if lo <= datetime.fromisoformat(e["start"]["dateTime"]) <= hi]


verdicts = []
_real_verdict = w.auto_verdict


def recording_verdict(*a, **k):
    out = _real_verdict(*a, **k)
    verdicts.append(out)
    return out


w.auto_verdict = recording_verdict
w._extract = fake_extract
w._text = lambda cipher: cipher.decode()
broker.gate_google = fake_gate
broker.execute_approved = fake_execute
broker.person_calendar_events = fake_events
platform_store.get_approval = fake_get
platform_store.resolve_approval = fake_resolve
platform_store.annotate_approval = fake_annotate
platform_store.expire_due = fake_expire
platform_store.recent_skill_approvals = lambda skills, since: [
    {k: r[k] for k in ("status", "skill", "created_at", "action_json")}
    for r in rows.values() if r["skill"] in skills and r["created_at"] >= since]
w._prior = lambda chat, sent_at: []
w._context = lambda chat, sent_at: ""

n = {"i": 0}


def handle(text, chat, start, title, from_me=True):
    n["i"] += 1
    guid = f"verify-autocal-{n['i']}"
    plans[text] = {"tasks": [], "calendar": {"title": title, "start": start.isoformat(),
                                             "end": (start + timedelta(hours=1)).isoformat(), "attendees": []}}
    w._handle({"guid": guid, "chat": chat, "sender": "me" if from_me else chat,
               "is_from_me": 1 if from_me else 0, "sent_at": sent.isoformat(), "text_cipher": text.encode()})
    row = w._ledger().execute("SELECT note FROM seen WHERE guid=?", (guid,)).fetchone()
    return row["note"] if row else ""


def snap():
    return len(gate_calls), len(executed), sum(1 for r in rows.values() if r["status"] == "pending")


print("── off by default: a passing invite waits in Approvals ──")
setting(None)
s1 = at(tomorrow, 8)
before = snap()
note = handle(f"Confirmed, see you tomorrow at {clock(s1)} for the appraisal", "Chat A", s1, "Appraisal at Oak St")
g, e, p = snap()
ck("setting absent: filed to Approvals, nothing executed",
   (g, e, p) == (before[0] + 1, before[1], before[2] + 1) and note == "calendar", [before, (g, e, p), note])

print("── on: the same kind of invite goes straight onto the calendar ──")
setting({"enabled": True})
s2 = at(tomorrow, 10)
added0 = counter("imessage_calendar_auto_added")
before = snap()
note = handle(f"Booked, tomorrow at {clock(s2)} for the listing photos", "Chat B", s2, "Listing photos at Elm")
g, e, p = snap()
last = rows[f"appr-{len(rows)}"]
ck("presence twin: added once, approved by the setting, nothing left pending",
   (g, e, p) == (before[0] + 1, before[1] + 1, before[2]) and note == "added to calendar"
   and counter("imessage_calendar_auto_added") == added0 + 1, [before, (g, e, p), note])
ck("the approval row records who decided and how",
   last["status"] == "approved" and last["decided_by"] == approvals.AUTO_CALENDAR_BY
   and (last["decision_json"] or {}).get("via") == "calendar_auto_add"
   and (last["decision_json"] or {}).get("execution", {}).get("state") == "executed", last)
ck("the event is on the calendar at the stated time",
   any(ev["summary"] == "Listing photos at Elm" and ev["start"]["dateTime"].startswith(s2.isoformat()[:16])
       for ev in calendar), calendar)
ck("auto-approval expired no other pending row", expired == [] and rows["appr-1"]["status"] == "pending",
   [expired, rows["appr-1"]["status"]])

print("── a start within 15 minutes is dropped; 20 minutes out is added ──")
soon = (now + timedelta(minutes=10)).replace(second=0, microsecond=0)
drop0, before = counter("imessage_calendar_auto_dropped"), snap()
handle(f"See you at {soon.strftime('%-I:%M %p')} today for the call", "Chat C", soon, "Call with lender")
ck("10 minutes out: nothing filed, counted",
   snap() == before and counter("imessage_calendar_auto_dropped") == drop0 + 1
   and verdicts[-1] == ("drop", "starts now or has started"), [before, snap(), verdicts[-1:]])
soon2 = (now + timedelta(minutes=20)).replace(second=0, microsecond=0)
day_word = "today" if soon2.date() == now.date() else "tomorrow"
before = snap()
handle(f"See you at {soon2.strftime('%-I:%M %p')} {day_word} for the walk", "Chat D", soon2, "Walk with buyer")
ck("presence twin: 20 minutes out is added", snap()[1] == before[1] + 1, [before, snap()])

print("── ambiguous invites wait in Approvals ──")
held0 = counter("imessage_calendar_auto_held")
s3 = at(tomorrow, 12)
before = snap()
handle(f"Can you do tomorrow at {clock(s3)} for the showing", "Chat E", s3, "Showing at Pine", from_me=False)
ck("someone else's text: held, counted",
   snap() == (before[0] + 1, before[1], before[2] + 1) and counter("imessage_calendar_auto_held") == held0 + 1
   and verdicts[-1] == ("hold", "someone else's text"), [before, snap(), verdicts[-1:]])
s4 = at(tomorrow, 14)
before = snap()
handle(f"Maybe tomorrow at {clock(s4)} for the inspection, let me check", "Chat F", s4, "Inspection at Birch")
ck("tentative wording: held", snap() == (before[0] + 1, before[1], before[2] + 1)
   and verdicts[-1] == ("hold", "tentative wording"), [before, snap(), verdicts[-1:]])
s5 = at(later, 16)
before = snap()
handle(f"Tomorrow at {clock(s5)} works for the closing", "Chat G", s5, "Closing at Cedar")
ck("the text says tomorrow but the start is the day after: held",
   snap() == (before[0] + 1, before[1], before[2] + 1)
   and verdicts[-1] == ("hold", "the time reads two ways"), [before, snap(), verdicts[-1:]])
s6 = at(tomorrow, 18)
calendar_down["on"] = True
chk0, before = counter("imessage_calendar_auto_check_failed"), snap()
handle(f"Locked in for tomorrow at {clock(s6)} for the CMA review", "Chat H", s6, "CMA review")
calendar_down["on"] = False
ck("calendar unreadable: held, counted",
   snap() == (before[0] + 1, before[1], before[2] + 1)
   and counter("imessage_calendar_auto_check_failed") == chk0 + 1
   and verdicts[-1] == ("hold", "calendar could not be checked"), [before, snap(), verdicts[-1:]])
s7 = at(later, 9)
calendar.append({"id": "own1", "summary": "Dentist", "start": {"dateTime": s7.isoformat()}})
before = snap()
handle(f"See you at {clock(s7)} on {s7.strftime('%-m/%-d')} for the HOA meeting", "Chat I", s7, "HOA meeting")
ck("another event at that exact time: held", snap() == (before[0] + 1, before[1], before[2] + 1)
   and verdicts[-1] == ("hold", "something else is on the calendar then"), [before, snap(), verdicts[-1:]])

print("── already on the calendar: not filed at all ──")
s8 = at(later, 12)
calendar.append({"id": "own2", "summary": "Survey review with title", "start": {"dateTime": s8.isoformat()}})
drop0, before = counter("imessage_calendar_auto_dropped"), snap()
note = handle(f"Confirmed {clock(s8)} on {s8.strftime('%-m/%-d')} for the survey review", "Chat J", s8,
              "Survey review")
ck("nothing filed, counted, noted as already filed",
   snap() == before and counter("imessage_calendar_auto_dropped") == drop0 + 1
   and note == "calendar already filed" and verdicts[-1] == ("drop", "already on the calendar"),
   [before, snap(), note, verdicts[-1:]])

print("── the 14-day dedupe still holds a repeat back ──")
dup0, before = counter("imessage_calendar_duplicate_skipped"), snap()
handle(f"Yes tomorrow at {clock(s2)} works for the photos", "Chat B", s2, "Listing photos")
ck("no second filing for the same appointment",
   snap() == before and counter("imessage_calendar_duplicate_skipped") == dup0 + 1, [before, snap()])

print("── a failed creation is counted ──")
s9 = at(later, 18)
execute_fails["on"] = True
fail0, before = counter("imessage_calendar_auto_failed"), snap()
note = handle(f"See you at {clock(s9)} on {s9.strftime('%-m/%-d')} for the final walk-through", "Chat K", s9,
              "Final walk-through")
execute_fails["on"] = False
ck("counted, and the note does not claim it was added",
   counter("imessage_calendar_auto_failed") == fail0 + 1 and note == "calendar" and snap()[1] == before[1] + 1,
   [note, before, snap()])

print("── auto_approve_calendar accepts nothing but a pending calendar insert ──")
rows["mail-1"] = dict(rows["appr-1"], id="mail-1", action_json={
    "type": "google", "api": "gmail", "version": "v1", "method": "users.messages.send", "params": {},
    "person": "owner"})
try:
    approvals.auto_approve_calendar("mail-1")
    refused = False
except ValueError:
    refused = True
ck("a mail send is refused and stays pending", refused and rows["mail-1"]["status"] == "pending",
   rows["mail-1"]["status"])
try:
    approvals.auto_approve_calendar("appr-2")
    refused = False
except ValueError:
    refused = True
ck("an already decided row is refused", refused)

print("── an unreadable setting is counted and treated as off ──")
os.environ["JARVIS_RUNTIME_CONFIG"] = str(env.BOX / "no-such-runtime.json")
tenant_config.reset_cache()
un0 = counter("imessage_calendar_auto_setting_unreadable")
ck("off, and counted", w.auto_add_on() is False and counter("imessage_calendar_auto_setting_unreadable") == un0 + 1)
setting({"enabled": "yes"})
ck("a non-boolean enabled is off", w.auto_add_on() is False)
setting(None)

print("── the backfill adds only what the setting would add, and leaves the rest pending ──")
import contextlib  # noqa: E402
import io  # noqa: E402
import sqlite3  # noqa: E402
from app import imessage  # noqa: E402

texts = sqlite3.connect(":memory:")
texts.row_factory = sqlite3.Row
texts.execute("CREATE TABLE imessages (guid TEXT, person_key TEXT, chat TEXT, sender TEXT, is_from_me INT, "
              "sent_at TEXT, text_cipher BLOB)")
imessage._db = lambda: texts
platform_store.list_approvals = lambda: sorted(rows.values(), key=lambda r: r["created_at"], reverse=True)
b_day = (now + timedelta(days=3)).replace(minute=0, second=0, microsecond=0)


def pending(key, chat, title, start, text, from_me=True, age_min=0):
    _, content = fake_gate("calendar", "v3", "events.insert", {"calendarId": "primary", "body": {
        "summary": title, "description": f"From Spencer's texts, chat: {chat}",
        "start": {"dateTime": start.isoformat(), "timeZone": "America/Chicago"},
        "end": {"dateTime": (start + timedelta(hours=1)).isoformat(), "timeZone": "America/Chicago"}}},
        {"skill": "imessage"}, person="owner")
    aid = content["approval_id"]
    rows[aid].update(source_kind="imessage", source_id=key,
                     created_at=datetime.now(timezone.utc) - timedelta(minutes=age_min))
    texts.execute("INSERT INTO imessages VALUES (?,?,?,?,?,?,?)",
                  (key, "owner", chat, "me" if from_me else chat, 1 if from_me else 0,
                   (sent - timedelta(minutes=age_min)).isoformat(), text.encode()))
    return aid


bf_add = pending("bf-1", "Chat P", "Buyer consult", at(b_day, 10),
                 f"See you {b_day.strftime('%-m/%-d')} at 10am for the buyer consult")
bf_dup = pending("bf-2", "Chat P", "Buyer consultation", at(b_day, 10) + timedelta(minutes=30),
                 f"Confirmed {b_day.strftime('%-m/%-d')} at 10:30am for the consult", age_min=30)
bf_past = pending("bf-3", "Chat Q", "Open house", now - timedelta(hours=3), "See you at the open house at 2pm")
bf_other = pending("bf-4", "Chat R", "Lender call", at(b_day, 13),
                   f"Can we talk {b_day.strftime('%-m/%-d')} at 1pm", from_me=False)
calendar.append({"id": "own3", "summary": "Seller meeting", "start": {"dateTime": at(b_day, 16).isoformat()}})
bf_cal = pending("bf-5", "Chat S", "Seller meeting", at(b_day, 16),
                 f"Booked {b_day.strftime('%-m/%-d')} at 4pm for the seller meeting")
bf_mine = pending("bf-6", "Chat T", "Showing at Maple", at(b_day, 19),
                  f"Confirmed {b_day.strftime('%-m/%-d')} at 7pm for the showing", age_min=60)
bf_theirs = pending("bf-7", "Chat T", "Showing", at(b_day, 19),
                    f"Can you show it {b_day.strftime('%-m/%-d')} at 7pm", from_me=False, age_min=5)
spec_bf = importlib.util.spec_from_file_location("calendar_auto_backfill",
                                                 env.APP / "scripts" / "calendar_auto_backfill.py")
backfill = importlib.util.module_from_spec(spec_bf)
spec_bf.loader.exec_module(backfill)


def run_backfill(*argv):
    buf, old = io.StringIO(), sys.argv
    sys.argv = ["calendar_auto_backfill.py", *argv]
    try:
        with contextlib.redirect_stdout(buf):
            backfill.main()
    finally:
        sys.argv = old
    return json.loads(buf.getvalue())


e0 = len(executed)
dry = run_backfill()
BF = (bf_add, bf_dup, bf_past, bf_other, bf_cal, bf_mine, bf_theirs)
ck("dry run: would add the two passing invites, executes nothing, changes no row",
   sorted(r["id"] for r in dry["rows"]) == sorted([bf_add, bf_mine]) and len(executed) == e0
   and all(rows[a]["status"] == "pending" for a in BF), dry)
res = run_backfill("--apply")
statuses = {a: rows[a]["status"] for a in BF}
ck("apply: exactly those two are approved by the backfill and created",
   res["created"] == 2 and sorted(r["id"] for r in res["rows"]) == sorted([bf_add, bf_mine])
   and len(executed) == e0 + 2
   and all(rows[a]["status"] == "approved"
           and (rows[a]["decision_json"] or {}).get("via") == "calendar_auto_backfill" for a in (bf_add, bf_mine)),
   [res, statuses])
ck("a newer failing invite for the same appointment does not hide Spencer's passing one",
   statuses[bf_mine] == "approved" and statuses[bf_theirs] == "pending", statuses)
ck("the duplicate, the past one, someone else's and the one already on the calendar stay pending",
   all(statuses[a] == "pending" for a in (bf_dup, bf_past, bf_other, bf_cal))
   and res["left_pending"].get("same appointment as a newer pending invite") == 1
   and res["left_pending"].get("starts now or has started", 0) >= 1
   and res["left_pending"].get("someone else's text") == 2
   and res["left_pending"].get("already on the calendar") == 1, [statuses, res["left_pending"]])
ck("the backfill expired nothing", expired == [], expired)
again = run_backfill("--apply")
ck("a second run adds nothing more", again["created"] == 0 and len(executed) == e0 + 2, again)

print("── the provisioner block ──")
spec = importlib.util.spec_from_file_location("provision_tenant", env.APP / "scripts" / "provision_tenant.py")
prov = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prov)


def dies(manifest):
    try:
        prov.calendar_auto_add(manifest)
        return False
    except SystemExit:
        return True


ck("absent is off", prov.calendar_auto_add({}) == {"enabled": False})
ck("enabled: true is on", prov.calendar_auto_add({"calendar_auto_add": {"enabled": True}}) == {"enabled": True})
ck("a string or an unknown key is refused",
   dies({"calendar_auto_add": {"enabled": "true"}}) and dies({"calendar_auto_add": {"enabled": True, "x": 1}}))

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
