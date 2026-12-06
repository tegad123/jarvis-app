#!/usr/bin/env python3
"""Texts become calendar holds, tasks, or nothing — and nothing twice.

Drives the real imessage_watch._handle over made-up texts inside the tasks
box (docs/tasks/env.py), with HERMES_HOME moved into the box so the watcher's
own ledger is a box file. The model and Google are the only stand-ins: the
model returns what parse_plan would return from its JSON, and gate_google
returns the real held answer (403, approval_required). The Approvals read
returns rows with the real columns (status, skill, created_at, action_json).

Proves:
- a timed appointment the new text confirms becomes one calendar hold, and
  the matching task is folded into it rather than filed as well;
- the same appointment confirmed again in the thread is not filed again
  (presence twin: a different appointment at the same hour in another chat is);
- an appointment already waiting in Approvals is not filed again; when
  Approvals cannot be read, the fallback is counted;
- "Thank you sir" after a thread that named Thursday at 3 makes no hold
  (presence twin: the old resolver on the same thread does find a start);
- a hold in the past is dropped and counted;
- "call you back in 5" files nothing (presence twin: a later-dated promise
  in Spencer's words is a task);
- the same promise again a day later is not a second task;
- a request addressed to Spencer with no clock word is now read and filed;
  "lol ok" from someone else is not read at all;
- codes are dropped before the model, even one Spencer forwarded himself.

--canary-dedupe turns the duplicate windows off: the repeat checks must FAIL.
--canary-now turns the right-now filter off: that check must FAIL.

No network, no tenant, never :8700/:8710. Prints only the fixtures' own words.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
BOX_HOME = env.BOX / "msg-extract-hermes"
os.environ["HERMES_HOME"] = str(BOX_HOME)
(BOX_HOME / "state").mkdir(parents=True, exist_ok=True)
for stale in (env.BOX / "tasks.db", env.BOX / "threads.db", BOX_HOME / "state" / "jarvis_imessage_log.db"):
    stale.unlink(missing_ok=True)
# The watcher files for the person keyed "owner", as on a tenant; the fixture
# team has no such key, so the box gets a copy of it with one.
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "msg-extract-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "msg-extract-identity.json")

from app import broker, imessage_watch as w, tasks_store, threads  # noqa: E402
from app.appointment_time import resolve_appointment  # noqa: E402

env.assert_isolated()
CHI = ZoneInfo("America/Chicago")
ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


def counter(name):
    return threads.bump_counter(name, 0)


ledger_file = w._ledger().execute("PRAGMA database_list").fetchone()["file"]
if not str(ledger_file).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: the watcher ledger resolved outside the box: {ledger_file}")

if "--canary-dedupe" in sys.argv:
    w.TASK_WINDOW = timedelta(0)
    w.CALENDAR_WINDOW = timedelta(0)
    w.SAME_TIME = timedelta(0)
if "--canary-now" in sys.argv:
    w._RIGHT_NOW = re.compile(r"(?!x)x")

now = datetime.now(CHI)
thursday = (now + timedelta(days=((3 - now.weekday()) % 7) or 7)).replace(
    hour=15, minute=0, second=0, microsecond=0)
sent = now - timedelta(minutes=1)
yesterday = (now - timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)

model_calls = []
gate_calls = []
plans = {}
approvals_rows = []
approvals_down = {"on": False}


def fake_extract(chat, new_text, prior, from_me, sent_at="", already=""):
    model_calls.append({"text": new_text, "already": already})
    return w.parse_plan(json.dumps(plans.get(new_text, {"tasks": [], "calendar": None})))


def fake_gate(api, version, method, params, ctx, person=None):
    gate_calls.append({"method": method, "summary": params["body"]["summary"],
                       "start": params["body"]["start"]["dateTime"]})
    return 403, {"error": "approval_required"}


def fake_recent(skills, since):
    if approvals_down["on"]:
        raise RuntimeError("database unavailable")
    return [r for r in approvals_rows if r["skill"] in skills and r["created_at"] >= since]


w._extract = fake_extract
w._text = lambda cipher: cipher.decode()
broker.gate_google = fake_gate
import app.platform_store as platform_store  # noqa: E402
platform_store.recent_skill_approvals = fake_recent
thread = {}
w._prior = lambda chat, sent_at: thread.get(chat, [])
w._context = lambda chat, sent_at: "\n".join(t for t, _ in thread.get(chat, []))

n = {"i": 0}


def handle(text, chat="Alex Rivera (+15555550101)", from_me=True, sender="me", at=None):
    n["i"] += 1
    guid = f"verify-msg-{n['i']}"
    w._handle({"guid": guid, "chat": chat, "sender": sender, "is_from_me": 1 if from_me else 0,
               "sent_at": (at or sent).isoformat(), "text_cipher": text.encode()})
    row = w._ledger().execute("SELECT status, note, task_ids FROM seen WHERE guid=?", (guid,)).fetchone()
    return dict(row) if row else {}


def open_tasks():
    return [t for t in tasks_store.created_since("2000-01-01") if t.get("assignee") == "owner"]


def cal(title, start):
    return {"title": title, "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(),
            "attendees": []}


print("── a confirmed appointment is one hold, and its task folds in ──")
c1 = "Lauren King (+15555550102)"
thread[c1] = [("Lauren: Can we do the inspection Thursday at 3pm?", sent - timedelta(hours=1))]
t1 = "Confirmed, see you Thursday at 3 pm for the inspection"
plans[t1] = {"tasks": [{"title": "Attend the inspection Thursday at 3 PM", "deadline": ""}],
             "calendar": cal("Inspection with Lauren", thursday)}
before_tasks, before_fold = len(open_tasks()), counter("imessage_task_folded_into_calendar")
r = handle(t1, chat=c1)
ck("one calendar hold filed for Thursday 3 PM",
   len(gate_calls) == 1 and gate_calls[0]["start"].startswith(thursday.isoformat()[:16]), gate_calls)
ck("the matching task was folded into the hold, not filed",
   len(open_tasks()) == before_tasks and counter("imessage_task_folded_into_calendar") == before_fold + 1,
   r)

print("── the same appointment confirmed again is not filed again ──")
t2 = "Yes 3pm Thursday works"
plans[t2] = {"tasks": [], "calendar": cal("Inspection", thursday)}
dup_before = counter("imessage_calendar_duplicate_skipped")
r = handle(t2, chat=c1)
ck("no second hold for the same chat and time",
   len(gate_calls) == 1 and counter("imessage_calendar_duplicate_skipped") == dup_before + 1
   and "already filed" in (r.get("note") or ""), [gate_calls, r])
t3 = "See you Thursday at 3 for the CPA review"
plans[t3] = {"tasks": [], "calendar": cal("CPA review", thursday + timedelta(minutes=30))}
handle(t3, chat="Dana Wu (+15555550103)")
ck("a different appointment in another chat at the same hour is filed (presence twin)",
   len(gate_calls) == 2, gate_calls)

print("── an appointment already in Approvals is not filed again ──")
c4 = "Sam Ortiz (+15555550104)"
fri = thursday + timedelta(days=1, hours=-5)
approvals_rows.append({
    "status": "pending", "skill": "imessage", "created_at": datetime.now(timezone.utc) - timedelta(days=2),
    "action_json": {"api": "calendar", "method": "events.insert", "params": {"calendarId": "primary", "body": {
        "summary": "Walk-through at 5324 Elm", "description": f"From Spencer's texts, chat: {c4}",
        "start": {"dateTime": fri.isoformat(), "timeZone": "America/Chicago"},
        "end": {"dateTime": (fri + timedelta(hours=1)).isoformat(), "timeZone": "America/Chicago"}}}}})
t4 = "Perfect, Friday at 10 it is"
plans[t4] = {"tasks": [], "calendar": cal("Walk-through", fri)}
dup_before = counter("imessage_calendar_duplicate_skipped")
handle(t4, chat=c4)
ck("held because Approvals already has it",
   len(gate_calls) == 2 and counter("imessage_calendar_duplicate_skipped") == dup_before + 1, gate_calls)
approvals_down["on"] = True
down_before = counter("imessage_calendar_dedupe_unavailable")
t5 = "Booked for Friday at 10, see you"
plans[t5] = {"tasks": [], "calendar": cal("Walk-through", fri)}
handle(t5, chat=c4)
approvals_down["on"] = False
ck("Approvals unreadable: the fallback is counted and the hold still goes through",
   counter("imessage_calendar_dedupe_unavailable") == down_before + 1 and len(gate_calls) == 3, gate_calls)

print("── no hold is invented from an old time in the thread ──")
c6 = "Hunter Lee (+15555550105)"
thread[c6] = [("Hunter: inspection is Thursday at 3pm", sent - timedelta(hours=2))]
t6 = "Thank you sir"
plans[t6] = {"tasks": [], "calendar": None}
handle(t6, chat=c6)
ck("'Thank you sir' files no hold", len(gate_calls) == 3, gate_calls)
old = resolve_appointment(t6, sent, thread[c6], [])
ck("presence twin: the old resolver on the same thread does find a start", old is not None, old)
t6b = "Ok thanks"
plans[t6b] = {"tasks": [], "calendar": cal("Inspection", thursday)}
un_before = counter("imessage_calendar_unanchored_dropped")
handle(t6b, chat=c6)
ck("a hold the new text does not set is dropped and counted",
   len(gate_calls) == 3 and counter("imessage_calendar_unanchored_dropped") == un_before + 1, gate_calls)

print("── a hold in the past is dropped ──")
t7 = "We met yesterday at 3pm, thanks"
plans[t7] = {"tasks": [], "calendar": cal("Meeting", yesterday)}
imp_before = counter("imessage_calendar_implausible_dropped")
handle(t7, chat="Pat Lee (+15555550106)")
ck("past start is not filed, and counted",
   len(gate_calls) == 3 and counter("imessage_calendar_implausible_dropped") == imp_before + 1, gate_calls)

print("── right-now items are not tasks; later promises are ──")
t8 = "Call you back in 5"
plans[t8] = {"tasks": [{"title": "Call Alex back", "deadline": ""}], "calendar": None}
before = len(open_tasks())
r = handle(t8)
ck("'call you back in 5' files nothing", len(open_tasks()) == before, r)
t9 = "I'll send the executed contract to the title company tomorrow"
plans[t9] = {"tasks": [{"title": "Send the executed contract to the title company",
                        "deadline": (now + timedelta(days=1)).date().isoformat()}], "calendar": None}
r = handle(t9)
titles = [t["title"] for t in open_tasks()]
ck("presence twin: a later promise is a task", "Send the executed contract to the title company" in titles, r)

print("── the same promise again is not a second task ──")
t10 = "Will send over the executed contract to title"
plans[t10] = {"tasks": [{"title": "Send executed contract to the title company", "deadline": ""}],
              "calendar": None}
before, dup_before = len(open_tasks()), counter("imessage_task_duplicate_skipped")
handle(t10, at=sent + timedelta(hours=20))
ck("not filed twice, and counted",
   len(open_tasks()) == before and counter("imessage_task_duplicate_skipped") == dup_before + 1,
   [t["title"] for t in open_tasks()])
ck("the model was shown what is already filed for this chat",
   "executed contract" in (model_calls[-1]["already"] or ""), model_calls[-1]["already"])

print("── other people: requests are read, chatter is not ──")
t11 = "Spencer, can you send me the punch list when you get a chance?"
plans[t11] = {"tasks": [{"title": "Send Trey the punch list", "deadline": ""}], "calendar": None}
calls = len(model_calls)
handle(t11, chat="Trey B (+15555550107)", from_me=False, sender="Trey B (+15555550107)")
ck("a request to Spencer with no clock word reaches the model and is filed",
   len(model_calls) == calls + 1 and "Send Trey the punch list" in [t["title"] for t in open_tasks()])
calls = len(model_calls)
r = handle("lol ok", chat="Trey B (+15555550107)", from_me=False, sender="Trey B (+15555550107)")
ck("'lol ok' from someone else is not read", len(model_calls) == calls and r.get("note") == "not from Spencer", r)

print("── codes are dropped before the model ──")
calls = len(model_calls)
r1 = handle("Bank: DON'T share. Use code 45604724 to confirm you're signing in.", chat="Mom (+15555550108)")
r2 = handle("634876 is your Amazon OTP. Do not share it with anyone.", chat="98626", from_me=False, sender="98626")
ck("a forwarded sign-in code and an OTP are skipped as automated",
   len(model_calls) == calls and r1.get("note") == r2.get("note") == "automated text", [r1, r2])

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
