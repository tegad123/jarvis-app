#!/usr/bin/env python3
"""Texts waiting for a reply, emailed at set times (app/text_followup.py and
broker.send_to_self), against the verify sandbox's databases (:8711,
docs/tasks/tasks_sandbox.sh). Gmail is faked at googleapiclient; everything
else is the code under test: the accounts database, the Postgres actions
ledger, tenant config read from a runtime.json carrying app.text_followup.

Checked, each with the ledger (actions rows for skill text-followup, counters)
before and after:
- dana (owner, Mac + own Google) at 7:05 gets ONE email, from her own Gmail
  to her own address and nobody else: the 1-on-1 and the group chat whose last
  word is someone else's, 2h-7d old; not the one she answered, not the
  30-minute-old one, not the 9-day-old one, not omar's texts.
- omar (Mac, no Google) is skipped as not_connected: no email, no approval.
- the same slot again sends nothing; at 5:05 PM what she still hasn't answered
  is listed again; once everything is answered she gets "all caught up".
- send switched off for omar (now connected): nothing; dana still gets hers.
- a slot more than 2h late is skipped, not sent.
- practice mode, a policy block, and a second recipient each send nothing and
  leave a ledger row saying why.
- everything else from her Gmail still waits for her tap (the agent's
  personal broker route files an approval for a mail to her own address).
- the Settings route sends one now; the status says where reminders go.
- the provisioner's text_followup block: defaults, and refusals.
- spam and automated texts are left off (cold pitches, short codes, an
  8-digit suspension notice, "Booked:", a valet booth saved under a place
  name). Real people stay, including an unknown number, a short "Ok" /
  "Thanks" / "Got it", and an attachment with no caption. The skip counter
  rises by exactly the number left off. An unnamed group's 32-character id
  is shown as its participants.

--rules-only: the same filter fixtures against an in-memory database, with
no sandbox. The full run exercises them on the sandbox's database too.

--canary: the 2-hour floor is set to 0, so the 30-minute-old conversation is
listed; "not the 30-minute-old one" must FAIL.
--canary-escape: the HTML stops escaping; "a text's own markup is shown as
text" must FAIL.
--canary-carry: texts drop out after about 11 hours, as if one email had
cleared them; "carried over" must FAIL.

Never :8700. Prints no message text beyond the fixture's own made-up lines.
"""
import json
import os
import pathlib
import subprocess
import sys

BASE = os.environ.get("AUTH_BASE", "http://127.0.0.1:8711")
if BASE.endswith((":8700", ":8710")):
    sys.exit("REFUSING: live or testco port")
SB = pathlib.Path(os.environ.get("TASKS_SANDBOX", "/tmp/claude-0/-root/tasks-sandbox"))
APP_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCR = pathlib.Path("/tmp/verify-text-followup")
SCR.mkdir(parents=True, exist_ok=True)

ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


# Direct is_automated cases: (name, sender, text, chat, automated?).
# Stored rows drive waiting() and the skip counter. "older" is an earlier
# text in a group whose newest row is what the digest lists. "ignore" is
# outside the window or from me, so it is neither listed nor counted.
FILTER_RULES = [
    ("short code verification", "543210", "Your verification code is 448812. Do not share this code.", "", True),
    ("short code Ok is still a short code", "543210", "Ok.", "", True),
    ("8-digit carrier suspension", "87654321",
     "Your wireless service will be suspended unless the past due payment is received.", "", True),
    ("OpenTable from a 10-digit number", "+15555550110",
     "Booked: Harbor Grill on Friday at 7:00 PM. Party of 2.", "", True),
    ("OpenTable saved as a contact", "OpenTable (+15555550110)",
     "Booked: Harbor Grill on Friday at 7:00 PM. Party of 2.", "OpenTable (+15555550110)", True),
    ("valet booth saved under a place name", "CAR- Hanover BLVD (+15555550177)",
     "Your car will be ready at the Hanover entrance in 5 minutes.",
     "CAR- Hanover BLVD (+15555550177)", True),
    ("all-caps place, car-ready line", "HANOVER BLVD",
     "Your car will be ready in 5 minutes.", "HANOVER BLVD", True),
    ("Karla cold call from an unknown number", "+15555550181",
     "Hey Spencer, it's Karla. Do you have a minute to hop on a call?", "", True),
    ("Ava gutter pitch", "+15555550182",
     "Hi, it's Ava. We do gutter cleaning and installation across Houston.", "", True),
    ("gutter pitch mentioning a garage still drops", "+15555550182",
     "Hi it's Ava. Gutter cleaning special, and we can look at the garage too.", "", True),
    ("Tiffany off-market wholesale", "+15555550183",
     "Hey Spencer, off-market flip in Pecan Grove. Asking $232K. ARV $380K. Want pics?", "", True),
    ("blast with reply STOP", "+15555550184",
     "Inventory blowout, 40% off. Reply STOP to unsubscribe.", "", True),
    ("reply YES for info", "+15555550185", "Reply YES for info, DELETE to opt-out.", "", True),
    ("GoPuff delivery", "+15555550186", "Your order from GoPuff is outside.", "", True),
    ("saved contact, verification code", "Bank Alert (+15555550187)",
     "Your verification code is 448812.", "", True),
    ("Bryan the inspector, even with hop on a call", "+15555550191",
     "Hi Spencer, this is Bryan with Bryan Inspections. Thursday at 10 still works, "
     "and I can hop on a call from the driveway if the lockbox sticks.", "", False),
    ("neighbor about a garage door", "+15555550192",
     "Hey, it's Pete from next door. Your garage door has been open all morning.", "", False),
    ("neighbor who says hop on a call", "+15555550192",
     "Hey, it's the neighbor. Your garage door is open. Hop on a call if you want me to close it.", "", False),
    ("Rotary birthday note", "+15555550193",
     "Happy birthday from the Rotary club. Hope you have a great day.", "", False),
    ("unknown number Ok.", "+15555550194", "Ok.", "", False),
    ("unknown number Thanks", "+15555550195", "Thanks", "", False),
    ("unknown number Got it", "+15555550196", "Got it", "", False),
    ("Thanks!", "+15555550195", "Thanks!", "", False),
    ("Got it.", "+15555550196", "Got it.", "", False),
    ("Ok thanks", "+15555550194", "Ok thanks", "", False),
    ("attachment only, saved person", "Blake Dennis (+15555550197)", "\uFFFC",
     "Blake Dennis (+15555550197)", False),
    ("attachment only, unknown number", "+15555550198", "\uFFFC", "+15555550198", False),
    ("two attachments and nothing else", "+15555550198", "\uFFFC\uFFFC", "", False),
    ("attachment plus a caption stays", "Blake Dennis (+15555550197)", "\uFFFC see you there", "", False),
    ("8-digit Ok. stays", "87654321", "Ok.", "", False),
    ("8-digit human text stays", "87654321", "See you at the house.", "", False),
    ("10-digit person whose own service may be suspended", "+15555550199",
     "My wireless service will be suspended tomorrow. Any advice?", "", False),
    ("gutter fell off, not a gutter pitch", "+15555550170",
     "The gutter by the garage pulled loose in the wind.", "", False),
    ("off-market mention without a wholesale pitch", "+15555550171",
     "Did you see that off-market house on Yale? Curious what you think.", "", False),
    ("reply yes if Thursday works", "+15555550171",
     "Reply yes if Thursday still works for the inspection.", "", False),
    ("saved person, your car will be ready", "Mike Torres (+15555550150)",
     "Your car will be ready at 5, I'll pull it around.", "Mike Torres (+15555550150)", False),
    ("saved person, hop on a call", "Jane Buyer", "Hop on a call when you're free.", "Jane Buyer", False),
    ("saved teammate talking ARV", "Priya",
     "ARV on the Yale house is about $380K. Want pics?", "Land deals team", False),
    ("person in a group, car-ready words", "Lauren King (+15555550123)",
     "Your car will be ready for the showing.", "11 Tiel Way", False),
    ("valet contact, ordinary text", "CAR- Hanover BLVD (+15555550177)",
     "Come to the booth when you arrive.", "CAR- Hanover BLVD (+15555550177)", False),
    ("OpenTable contact, ordinary text", "OpenTable (+15555550110)",
     "Running late, grab the table without me.", "OpenTable (+15555550110)", False),
    ("Booked without the confirmation colon", "+15555550172",
     "Booked the inspector, not a restaurant.", "", False),
    ("Cartier is a person", "Cartier (+15555550173)", "The bracelet is ready.",
     "Cartier (+15555550173)", False),
    ("11 Tiel Way is a chat name, not a booth", "11 Tiel Way",
     "The amendment is in your email.", "11 Tiel Way", False),
    ("Thanks Henry is not only the word thanks", "Henry (+15555550141)", "Thanks Henry!", "", False),
    ("unknown number Yes", "+15555550174", "Yes", "", False),
]

# (guid, chat, sender, from_me, hours_ago, text, role)
HENRY_GUID = "3e32f299c0ba4649ae01d5f32dd35556"
PHONE_GUID = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
FIVE_GUID = "0123456789abcdeffedcba9876543210"
FILTER_MESSAGES = [
    ("tf-filter-code", "543210", "543210", False, 5,
     "Your verification code is 448812. Do not share this code.", "drop"),
    ("tf-filter-short-ok", "654321", "654321", False, 5, "Ok.", "drop"),
    ("tf-filter-att", "87654321", "87654321", False, 5,
     "Your wireless service will be suspended unless the past due payment is received.", "drop"),
    ("tf-filter-att-ok", "12345678", "12345678", False, 5, "Ok.", "keep"),
    ("tf-filter-booked", "+15555550110", "+15555550110", False, 5,
     "Booked: Harbor Grill on Friday at 7:00 PM. Party of 2.", "drop"),
    ("tf-filter-valet", "CAR- Hanover BLVD (+15555550177)", "CAR- Hanover BLVD (+15555550177)", False, 5,
     "Your car will be ready at the Hanover entrance in 5 minutes.", "drop"),
    ("tf-filter-karla", "+15555550181", "+15555550181", False, 5,
     "Hey Spencer, it's Karla. Do you have a minute to hop on a call?", "drop"),
    ("tf-filter-ava", "+15555550182", "+15555550182", False, 5,
     "Hi, it's Ava. We do gutter cleaning and installation across Houston.", "drop"),
    ("tf-filter-tiffany", "+15555550183", "+15555550183", False, 5,
     "Hey Spencer, off-market flip in Pecan Grove. Asking $232K. ARV $380K. Want pics?", "drop"),
    ("tf-filter-bryan", "+15555550191", "+15555550191", False, 5,
     "Bryan, Bryan Inspections. I can hop on a call from the driveway if the lockbox sticks.", "keep"),
    ("tf-filter-garage", "+15555550192", "+15555550192", False, 5,
     "Hey, it's Pete from next door. Your garage door has been open all morning.", "keep"),
    ("tf-filter-rotary", "+15555550193", "+15555550193", False, 5,
     "Happy birthday from the Rotary club. Hope you have a great day.", "keep"),
    ("tf-filter-ok", "+15555550194", "+15555550194", False, 5, "Ok.", "keep"),
    ("tf-filter-thanks", "+15555550195", "+15555550195", False, 5, "Thanks", "keep"),
    ("tf-filter-gotit", "+15555550196", "+15555550196", False, 5, "Got it", "keep"),
    ("tf-filter-photo", "Blake Dennis (+15555550197)", "Blake Dennis (+15555550197)", False, 5, "\uFFFC", "keep"),
    ("tf-filter-photo-unknown", "+15555550198", "+15555550198", False, 5, "\uFFFC\uFFFC", "keep"),
    ("tf-filter-mom", HENRY_GUID, "Mom (+15555550140)", False, 8, "See you Sunday", "older"),
    ("tf-filter-henry", HENRY_GUID, "Henry (+15555550141)", False, 5, "Thanks Henry!", "keep"),
    ("tf-filter-phone", PHONE_GUID, "+15555550142", False, 5, "On my way", "keep"),
    ("tf-filter-eve", FIVE_GUID, "Eve (+15555550205)", False, 9, "Eve here", "older"),
    ("tf-filter-dee", FIVE_GUID, "Dee (+15555550204)", False, 8, "Dee here", "older"),
    ("tf-filter-cy", FIVE_GUID, "Cy (+15555550203)", False, 7, "Cy here", "older"),
    ("tf-filter-bea", FIVE_GUID, "Bea (+15555550202)", False, 6, "Bea here", "older"),
    ("tf-filter-ada", FIVE_GUID, "Ada (+15555550201)", False, 5, "Checking in", "keep"),
    ("tf-filter-old", "+15555550999", "+15555550999", False, 24 * 10,
     "Hey Spencer, off-market flip. Asking $232K. ARV $380K. Want pics?", "ignore"),
    ("tf-filter-mine", "Answered Spam", "me", True, 4,
     "ARV $380K. Want pics?", "ignore"),
]


def exercise(tf, insert, now, read_counter, tz):
    """Run the filter fixtures. insert(items) stores them for `tf-filter`."""
    from datetime import timedelta
    failed = []
    for name, sender, text, chat, want in FILTER_RULES:
        got = tf.is_automated(sender, text, chat)
        if got is not want:
            failed.append({"name": name, "got": got, "want": want})
    items = []
    for guid, chat, sender, mine, hours, text, _role in FILTER_MESSAGES:
        items.append({"guid": guid, "chat": chat, "sender": sender, "is_from_me": mine,
                      "sent_at": (now - timedelta(hours=hours)).isoformat(), "text": text})
    insert(items)
    cfg = {"enabled": True, "times_local": ["07:00", "17:00"], "older_than_hours": 2, "lookback_days": 7}
    before = read_counter("text_followup_spam_skipped")
    rows = tf.waiting("tf-filter", now, cfg)
    after = read_counter("text_followup_spam_skipped")
    lines = [row["line"] for row in rows]
    chats = [row["chat"] for row in rows]
    by_line = {row["line"]: row for row in rows}
    missing, present, ignored = [], [], []
    for _guid, chat, _sender, _mine, _hours, text, role in FILTER_MESSAGES:
        if role == "keep" and text not in lines:
            missing.append(text[:80])
        elif role == "drop" and chat in chats:
            present.append(chat)
        elif role in ("ignore", "older") and text in lines:
            ignored.append(text[:80])
    raws = (HENRY_GUID, PHONE_GUID, FIVE_GUID)
    _subject, plain, html = tf.compose(rows, "7 AM", now, tz)
    blob = plain + html
    fb_before = read_counter("text_followup_group_title_failed")
    real_db = tf.imessage._db
    sample = [{"chat": HENRY_GUID, "sender": "Mom (+15555550140)", "line": "hi"}]
    try:
        def _down():
            raise RuntimeError("db down")
        tf.imessage._db = _down
        tf._relabel_groups("tf-filter", sample)
    finally:
        tf.imessage._db = real_db
    fb_after = read_counter("text_followup_group_title_failed")
    henry = by_line.get("Thanks Henry!") or {}
    return {
        "failed": failed,
        "rules": len(FILTER_RULES),
        "delta": after - before,
        "expected_delta": sum(1 for row in FILTER_MESSAGES if row[-1] == "drop"),
        "missing_keeps": missing,
        "present_drops": present,
        "ignored_present": ignored,
        "guid_title": henry.get("chat"),
        "henry_sender": henry.get("sender"),
        "phone_title": (by_line.get("On my way") or {}).get("chat"),
        "capped_title": (by_line.get("Checking in") or {}).get("chat"),
        "guid_raw_absent": all(g not in chats for g in raws),
        "compose_has_group": "group chat" in html and "Henry, Mom" in html and "Henry, Mom" in plain,
        "compose_has_hex": any(g in blob for g in raws),
        "title_fallback": {"delta": fb_after - fb_before, "chat_unchanged": sample[0]["chat"] == HENRY_GUID},
    }


def filter_checks(f):
    if not f:
        ck("the spam fixtures ran", False)
        return
    failed = f.get("failed") or []
    ck(f"filter rules ({f.get('rules')} cases): pitches and machine notices drop, "
       f"real people and short replies stay",
       not failed and f.get("rules", 0) > 0,
       [(x["name"], "got", x["got"]) for x in failed])
    ck(f"skip counter +{f.get('expected_delta')} for the in-window drops only "
       f"(got {f.get('delta')}; too-old and from-me are not counted)",
       f.get("delta") == f.get("expected_delta") and (f.get("expected_delta") or 0) > 0)
    ck("kept texts are on the digest and dropped texts are not",
       not f.get("missing_keeps") and not f.get("present_drops") and not f.get("ignored_present"),
       {"missing": f.get("missing_keeps"), "dropped still listed": f.get("present_drops"),
        "ignored listed": f.get("ignored_present")})
    ck("unnamed groups show participants, not the 32-character id",
       f.get("guid_title") == "Henry, Mom" and f.get("henry_sender") == "Henry (+15555550141)"
       and f.get("phone_title") == "+15555550142" and f.get("capped_title") == "Ada, Bea, Cy, Dee +1"
       and f.get("guid_raw_absent") is True and f.get("compose_has_group") is True
       and f.get("compose_has_hex") is False,
       {k: f.get(k) for k in ("guid_title", "henry_sender", "phone_title", "capped_title",
                              "guid_raw_absent", "compose_has_group", "compose_has_hex")})
    ck("a failed participant lookup is counted and the stored id stays",
       f.get("title_fallback") == {"delta": 1, "chat_unchanged": True}, f.get("title_fallback"))


CHILD = r'''
import base64, json, os, sys
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
sys.path.insert(0, os.environ["APP_ROOT"])
import googleapiclient.discovery as disc
from app import accounts, broker, google_connection, imessage, platform_db, text_followup
from app import threads as threads_mod

sent = []
class _Svc:
    def __init__(self, path=(), kw=None): self.path, self.kw = path, kw or {}
    def __getattr__(self, name): return lambda *a, **k: _Svc(self.path + (name,), k or self.kw)
    def execute(self):
        if self.path[-1] == "send":
            sent.append(message_from_bytes(base64.urlsafe_b64decode(self.kw["body"]["raw"] + "==")))
        return {"id": f"fake-{len(sent)}"}
disc.build = lambda *a, **k: _Svc()
google_connection.person_credentials = lambda person_key: object()
if os.environ.get("CANARY") == "1":
    real_settings = text_followup.settings
    text_followup.settings = lambda: {**real_settings(), "older_than_hours": 0}
if os.environ.get("CANARY") == "carry":
    real_settings = text_followup.settings
    text_followup.settings = lambda: {**real_settings(), "lookback_days": 0.45}

PEOPLE = ("dana", "omar")
OWN = os.environ["OWN"]
conn = imessage._db()
def clean():
    for p in PEOPLE:
        conn.execute("DELETE FROM imessages WHERE person_key=? AND guid LIKE 'tf-%'", (p,))
        conn.execute("DELETE FROM mac_devices WHERE device_id LIKE 'tf-%'")
        conn.execute("DELETE FROM person_google WHERE person_key=? AND (google_email = ? OR google_email = 'omar.own@example.com')", (p, OWN))
    conn.execute("DELETE FROM imessages WHERE person_key='tf-filter'")
    conn.commit()
    text_followup.STATE_PATH.unlink(missing_ok=True)
clean()
out = {"pre_person_google": [r[0] for r in conn.execute("SELECT person_key FROM person_google")],
       "pre_macs": [r[0] for r in conn.execute("SELECT person_key FROM mac_devices WHERE revoked_at IS NULL")]}

tz, tz_name = text_followup._zone()
out["tz"] = tz_name
day = datetime.now(tz).date() - timedelta(days=1)
def at(h, m, d=0):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz).astimezone(timezone.utc) + timedelta(days=d)
now = at(7, 5)
for p in PEOPLE:
    conn.execute("INSERT INTO mac_devices (device_id, person_key, name, token_hash, created_at) VALUES (?,?,?,?,?)",
                 (f"tf-{p}", p, "Fixture Mac", f"tf-hash-{p}", (now - timedelta(days=20)).isoformat()))
conn.commit()
def msg(guid, chat, sender, mine, ago, text):
    return {"guid": f"tf-{guid}", "chat": chat, "sender": sender, "is_from_me": mine,
            "sent_at": (now - ago).isoformat(), "text": text}
H, M, D = (lambda n: timedelta(hours=n)), (lambda n: timedelta(minutes=n)), (lambda n: timedelta(days=n))
real_now = imessage._now
imessage._now = lambda: now
imessage.store_batch("dana", "tf-dana", [
    msg("a1", "Jane Buyer", "Jane Buyer", False, H(5), "earlier line from Jane"),
    msg("a2", "Jane Buyer", "Jane Buyer", False, H(3), "Can we see the Elm St house Thursday?\nsecond line"),
    msg("b1", "Bob Seller", "Bob Seller", False, H(6), "Offer is in"),
    msg("b2", "Bob Seller", "me", True, H(4), "ANSWERED-BOB great, thanks"),
    msg("c1", "Cara New", "Cara New", False, M(30), "TOO-NEW just texted"),
    msg("d1", "Dan Old", "Dan Old", False, D(9), "TOO-OLD from last week"),
    msg("e1", "Land deals team", "Priya", False, H(5), "Group: who is walking the lot Friday?"),
])
imessage.store_batch("omar", "tf-omar", [msg("o1", "Omar Client", "Omar Client", False, H(4), "OMAR-ONLY text")])
imessage._now = real_now

google_connection.put_person("dana", google_email=OWN,
                             scopes=" ".join(google_connection.PERSON_SCOPES), token_cipher=b"fixture")
cfg = {**text_followup.settings()}
out["settings"] = cfg

def ledger():
    with platform_db.connect() as c:
        rows = c.execute("SELECT outcome, destinations FROM actions WHERE skill = 'text-followup' ORDER BY id").fetchall()
    return [[r["outcome"], list(r["destinations"] or [])] for r in rows]
def counter(name):
    return threads_mod.bump_counter(name, 0)
def pending():
    from app import approvals
    return approvals.query(status="pending")["count"]

L0, P0 = ledger(), pending()
C0 = {k: counter(k) for k in ("text_followup_sent", "text_followup_not_connected", "text_followup_feature_off",
                              "text_followup_slot_missed", "broker_self_send_executed", "broker_self_send_refused")}
out["waiting"] = [w["chat"] for w in text_followup.waiting("dana", now)]
out["tick1"] = text_followup.tick(now)
m = sent[0] if sent else None
body = (m.get_payload(decode=True) or b"").decode() if m is not None and not m.is_multipart() else \
    (next((p.get_payload(decode=True) for p in m.walk() if p.get_content_type() == "text/plain"), b"").decode() if m else "")
page = (next((p.get_payload(decode=True) for p in m.walk() if p.get_content_type() == "text/html"), b"") or b"").decode() if m else ""
out["mail1"] = {"n": len(sent), "to": m and m.get_all("To"), "from": m and m.get("From"), "cc": m and m.get_all("Cc"),
                "bcc": m and m.get_all("Bcc"), "subject": m and m.get("Subject"), "body": body,
                "type": m and m.get_content_type(), "html": page}
if os.environ.get("CANARY") == "escape":
    text_followup._esc = lambda s: s
_, _, hostile = text_followup.compose([{"chat": "Eve <b>Bold</b>", "sender": "Eve <b>Bold</b>", "sent_at": now.isoformat(),
                                        "line": "hi <script>alert(1)</script> & bye"}], "7 AM", now, tz)
out["hostile_html"] = {"raw_tags": "<script>" in hostile or "<b>Bold" in hostile,
                       "escaped": "&lt;script&gt;" in hostile and "&lt;b&gt;Bold" in hostile and "&amp; bye" in hostile}
L1, P1 = ledger(), pending()
out["ledger1"] = L1[len(L0):]
out["pending1"] = P1 - P0
out["counters1"] = {k: counter(k) - v for k, v in C0.items()}

out["tick_again"] = [text_followup.tick(at(7, 10)), len(sent)]

carry = text_followup.send_now("dana", at(17, 5), kind="carry", slot=at(17, 0))
cm = sent[-1] if len(sent) == 2 else None
def part(mm, kind):
    return (next((p.get_payload(decode=True) for p in mm.walk() if p.get_content_type() == kind), b"") or b"").decode() if mm else ""
out["carry"] = {"result": carry["result"], "n": len(sent), "subject": cm and cm.get("Subject"),
                "text": part(cm, "text/plain"), "html": part(cm, "text/html")}

imessage._now = lambda: at(16, 0)
imessage.store_batch("dana", "tf-dana", [
    {"guid": "tf-a3", "chat": "Jane Buyer", "sender": "me", "is_from_me": True, "sent_at": at(16, 0).isoformat(), "text": "Yes, 2pm"},
    {"guid": "tf-e2", "chat": "Land deals team", "sender": "me", "is_from_me": True, "sent_at": at(16, 0).isoformat(), "text": "I will"},
    {"guid": "tf-c2", "chat": "Cara New", "sender": "me", "is_from_me": True, "sent_at": at(16, 0).isoformat(), "text": "Hi Cara"},
])
imessage._now = real_now
out["tick_pm"] = text_followup.tick(at(17, 5))
pm = sent[-1] if len(sent) == 3 else None
out["mail_pm"] = {"n": len(sent), "subject": pm and pm.get("Subject"), "to": pm and pm.get_all("To")}

google_connection.put_person("omar", google_email="omar.own@example.com",
                             scopes=" ".join(google_connection.PERSON_SCOPES), token_cipher=b"fixture")
accounts.set_feature("omar", "send", False, by="dana")
before = len(sent)
out["tick_off"] = text_followup.tick(at(7, 5, d=1))
out["off_sends"] = [len(sent) - before, [x.get("To") for x in sent[before:]]]
accounts.set_feature("omar", "send", True, by="dana")

text_followup.STATE_PATH.unlink(missing_ok=True)
before = len(sent)
out["tick_late"] = [text_followup.tick(at(10, 30, d=1)), len(sent) - before]

before, L2 = len(sent), ledger()
real_mode = broker.sentinel_mode
broker.sentinel_mode = lambda: broker.SHADOW
out["shadow"] = [text_followup.send_now("dana", at(11, 0, d=1))["result"], len(sent) - before]
broker.sentinel_mode = real_mode
real_policy = broker.store.policy_modes
broker.store.policy_modes = lambda *a, **k: ("block", None)
out["blocked"] = [text_followup.send_now("dana", at(11, 0, d=1))["result"], len(sent) - before]
broker.store.policy_modes = real_policy
real_rcpt = broker._recipients
broker._recipients = lambda params: (real_rcpt(params)[0] + ["someone@else.example"], None)
out["second_rcpt"] = [text_followup.send_now("dana", at(11, 0, d=1))["result"], len(sent) - before]
broker._recipients = real_rcpt
out["refusal_rows"] = [r[0] for r in ledger()[len(L2):]]

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app import actor_refs, auth
broker._authorize = lambda request: None
api = FastAPI(); api.include_router(broker.router); api.include_router(imessage.settings_router)
api.dependency_overrides[auth.current_session] = lambda: {"person_key": "dana", "role": "owner", "kind": "person"}
c = TestClient(api)
ref = actor_refs.mint("dana", "t-dana", "owner")
from email.message import EmailMessage
em = EmailMessage(); em["To"], em["Subject"] = OWN, "note to self"; em.set_content("x")
before, p0 = len(sent), pending()
r = c.post("/api/broker/google/person", json={"ref": ref, "api": "gmail", "version": "v1", "method": "users.messages.send",
           "params": {"userId": "me", "body": {"raw": base64.urlsafe_b64encode(em.as_bytes()).decode()}}})
out["agent_self_mail"] = [r.status_code, (r.json() or {}).get("error"), len(sent) - before, pending() - p0]
out["agent_self_mail_detail"] = (r.json() or {}).get("detail")
from app import approvals, platform_store
out["rate_reminders"] = platform_store.rates(datetime.now(timezone.utc)).per_recipient_today.get(OWN, 0)
aid = (r.json() or {}).get("approval_id")
if aid:
    approvals.decide(aid, "approved", "dana")
out["rate_after_agent"] = [len(sent) - before, platform_store.rates(datetime.now(timezone.utc)).per_recipient_today.get(OWN, 0)]
actor_refs.end(ref)
out["routes"] = sorted(getattr(x, "path", "") for x in broker.router.routes)
st = c.get("/api/imessage/status").json().get("reminder") or {}
out["status"] = {k: st.get(k) for k in ("enabled", "times_local", "to", "google_status", "send_on")}
before = len(sent)
r = c.post("/api/imessage/reminder/email")
out["send_route"] = [r.status_code, r.json(), len(sent) - before, sent[-1].get_all("To") if len(sent) > before else None]
api.dependency_overrides[auth.current_session] = lambda: {"person_key": "priya", "role": "admin", "kind": "person"}
r = c.post("/api/imessage/reminder/email")
out["send_route_unconnected"] = [r.status_code, len(sent) - before - 1]

import importlib.util
_spec = importlib.util.spec_from_file_location("tf_verify_mod", os.environ["VERIFY_FILE"])
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
def _insert(items):
    imessage.store_batch("tf-filter", "tf-filter", items)
def _read(name):
    return threads_mod.bump_counter(name, 0)
out["filter"] = _mod.exercise(text_followup, _insert, now, _read, tz)
clean()
out["post_person_google"] = [r[0] for r in conn.execute("SELECT person_key FROM person_google")]
print("RESULT " + json.dumps(out, default=str))
'''


OWN = f"dana.tf{os.getpid()}x{int(__import__('time').time())}@example.com"


def child() -> dict:
    skills = os.environ.get("VERIFY_SKILLS_ROOT", "/opt/jarvis-verify-fixture/skills/openclaw-imports")
    rt = json.loads((SB / "runtime.json").read_text())
    rt.setdefault("app", {})["text_followup"] = {"enabled": True, "times_local": ["07:00", "17:00"],
                                                 "older_than_hours": 2, "lookback_days": 7}
    rt_path = SCR / "runtime.json"
    rt_path.write_text(json.dumps(rt))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC"))}
    env.update({
        "APP_ROOT": str(APP_ROOT), "APP_GOOGLE_OAUTH_MOCK": "1",
        "APP_GOOGLE_TOKEN_KEY": (SB / "token_key").read_text().strip(),
        "HERMES_HOME": str(SB / "hermes"), "JARVIS_SKILLS_ROOT": skills, "JARVIS_APP_ROOT": str(APP_ROOT),
        "JARVIS_RUNTIME_CONFIG": str(rt_path),
        "JARVIS_IDENTITY_CONFIG": "/opt/jarvis-verify-fixture/skills/openclaw-imports/_shared/identity.json",
        "JARVIS_ACCOUNTS_DB": str(SB / "accounts.db"), "JARVIS_THREADS_DB": str(SB / "threads.db"),
        "JARVIS_TASKS_DB": str(SB / "tasks.db"), "JARVIS_LEADS_DB": str(SB / "leads.db"),
        "JARVIS_ACTIVITY_FEED": str(SB / "feed.jsonl"), "JARVIS_PG_DSN": (SB / "pg_dsn").read_text().strip(),
        "JARVIS_SWITCH_BROKER": "on", "JARVIS_SWITCH_SENTINEL": "on",
        "JARVIS_SENTINEL_MODE": "enforce", "JARVIS_ALLOW_WRITES": "1",
        "JARVIS_TEAM_FILE": str(SB / "hermes" / "state" / "team.json"), "OWN": OWN,
        "VERIFY_FILE": str(pathlib.Path(__file__).resolve()),
    })
    if "--canary" in sys.argv:
        env["CANARY"] = "1"
    if "--canary-escape" in sys.argv:
        env["CANARY"] = "escape"
    if "--canary-carry" in sys.argv:
        env["CANARY"] = "carry"
    p = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                       capture_output=True, text=True, timeout=180)
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")]
    if not line:
        print(p.stdout[-1500:], p.stderr[-3000:])
        return {}
    return json.loads(line[-1][7:])


def provisioner() -> dict:
    code = r'''
import json, sys
sys.path.insert(0, "scripts")
import provision_tenant as pt
def die(msg): raise SystemExit("DIE " + msg)
pt.die = die
out = {"absent": pt.text_followup({}),
       "on": pt.text_followup({"text_followup": {"enabled": True, "times_local": ["17:00", "07:00"]}})}
for name, bad in (("time", {"times_local": ["7am"]}), ("key", {"emailed": True}), ("days", {"lookback_days": 0}),
                  ("yes_string", {"enabled": "yes"})):
    try:
        out[name] = pt.text_followup({"text_followup": bad})
    except SystemExit as exc:
        out[name] = str(exc)
print(json.dumps(out))
'''
    p = subprocess.run([sys.executable, "-c", code], cwd=str(APP_ROOT), capture_output=True, text=True)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        print(p.stderr[-1500:])
        return {}


def main() -> int:
    if "--rules-only" in sys.argv:
        return rules_only()
    r = child()
    if not r:
        ck("the child ran", False)
        return 1
    print(f"  (timezone {r.get('tz')}; settings {r.get('settings')})")
    ck("the reminder reads app.text_followup from tenant config (enabled, 7:00 and 17:00)",
       r["settings"].get("enabled") is True and r["settings"].get("times_local") == ["07:00", "17:00"])

    print("\n── 7:05 AM ──")
    w = r["waiting"]
    ck("waiting: the 1-on-1 and the group chat whose last word is someone else's",
       sorted(w) == ["Jane Buyer", "Land deals team"], w)
    m = r["mail1"]
    ck("ONE email, at the 7 AM slot", m["n"] == 1 and (m["subject"] or "").startswith("7 AM: 2 texts"), m["subject"])
    ck("   to her own address only, from her own Gmail, no Cc or Bcc",
       m["to"] == [OWN] and m["from"] == OWN and not m["cc"] and not m["bcc"],
       f"to={m['to']} from={m['from']} cc={m['cc']} bcc={m['bcc']}")
    b = m["body"]
    ck("   lists Jane's newest message, first line only", "Can we see the Elm St house Thursday?" in b
       and "second line" not in b and "earlier line" not in b)
    ck("   lists the group chat as who-in-which", "Priya in Land deals team" in b and "walking the lot" in b)
    ck("   not the conversation she answered", "Bob Seller" not in b and "ANSWERED-BOB" not in b)
    ck("   not the 30-minute-old one", "Cara New" not in b and "TOO-NEW" not in b)
    ck("   not the 9-day-old one", "Dan Old" not in b and "TOO-OLD" not in b)
    ck("   not another person's texts", "OMAR" not in b and "Omar Client" not in b)
    h = m.get("html") or ""
    ck(f"   sent as text + HTML, like the task digest ({m.get('type')})",
       m.get("type") == "multipart/alternative" and "Texts Waiting for Your Reply" in h)
    ck("   HTML lists Jane's line and the group chat with who wrote it",
       "Can we see the Elm St house Thursday?" in h and "Land deals team" in h and "Priya &middot; group chat" in h
       and "Waiting less than a day (2)" in h)
    ck("   HTML leaves out the answered, too-new, too-old and other person's conversations",
       all(x not in h for x in ("Bob Seller", "ANSWERED-BOB", "Cara New", "TOO-NEW", "Dan Old", "TOO-OLD", "OMAR")))
    hh = r.get("hostile_html") or {}
    ck(f"   a text's own markup is shown as text, never as HTML ({hh})",
       hh.get("escaped") is True and hh.get("raw_tags") is False)
    ck(f"ledger: 2 rows for her (allowed, executed), to her address only ({r['ledger1']})",
       r["ledger1"] == [["allowed", [OWN]], ["executed", [OWN]]])
    ck(f"   no approval was filed ({r['pending1']})", r["pending1"] == 0)
    c1 = r["counters1"]
    ck(f"counters: sent +1, self-send executed +1, omar not_connected +1 ({c1})",
       c1["text_followup_sent"] == 1 and c1["broker_self_send_executed"] == 1 and c1["text_followup_not_connected"] == 1)
    ck(f"omar (Mac, no Google) is skipped as not_connected ({r['tick1']})",
       r["tick1"] == {"dana": "sent", "omar": "not_connected"})

    print("\n── the same slot, then 5 PM ──")
    ck(f"the same slot again sends nothing ({r['tick_again']})", r["tick_again"] == [{}, 1])
    cy = r["carry"]
    ct, chh = cy["text"], cy["html"]
    ck(f"5:05 PM, still unanswered: the next email lists them again ({cy['result']}, {cy['subject']})",
       cy["result"] == "sent" and cy["n"] == 2 and (cy["subject"] or "").startswith("5 PM: 3 texts"))
    ck("   Jane's and the group chat's texts carried over, in text and HTML",
       all("Can we see the Elm St house Thursday?" in x and "walking the lot" in x for x in (ct, chh)))
    ck("   Cara's, now over 2 hours old, joins them; Bob's (answered) still doesn't",
       "TOO-NEW" in ct and "Bob Seller" not in ct and "Bob Seller" not in chh)
    pm = r["mail_pm"]
    ck(f"5:05 PM with everything answered: one 'all caught up' email ({pm['subject']})",
       pm["n"] == 3 and pm["subject"] == "5 PM: you're all caught up on texts" and pm["to"] == [OWN])

    print("\n── switches, late slots, refusals ──")
    ck(f"send switched off for omar: nothing for him, dana still gets hers ({r['tick_off']}, {r['off_sends']})",
       r["tick_off"] == {"dana": "sent", "omar": "feature_off"} and r["off_sends"] == [1, [OWN]])
    ck(f"a slot more than 2 hours late is skipped, not sent ({r['tick_late']})",
       r["tick_late"][1] == 0 and set(r["tick_late"][0].values()) == {"missed"})
    ck(f"practice mode sends nothing ({r['shadow']})", r["shadow"] == ["shadowed", 0])
    ck(f"a policy block sends nothing ({r['blocked']})", r["blocked"] == ["sentinel_denied", 0])
    ck(f"a second recipient is refused ({r['second_rcpt']})", r["second_rcpt"] == ["not_self", 0])
    ck(f"   each refusal left a ledger row saying why ({r['refusal_rows']})", r["refusal_rows"] == ["shadowed", "denied"])

    print("\n── nothing else changed ──")
    print(f"  (agent route said: {r.get('agent_self_mail_detail')})")
    ck(f"the agent's own route, mailing her own address, still waits for her tap ({r['agent_self_mail']})",
       r["agent_self_mail"][:3] == [403, "approval_required", 0] and r["agent_self_mail"][3] == 1)
    ck(f"   reminders don't use up the 3-a-day per-recipient limit ({r.get('rate_reminders')} counted after "
       f"{r['mail_pm']['n'] + 1} reminders)", r.get("rate_reminders") == 0)
    ck(f"   presence twin: once she approves the agent's mail it is sent and counts ({r.get('rate_after_agent')})",
       r.get("rate_after_agent") == [1, 1])
    ck("   no broker route reaches the reminder", not any("remind" in p or "self" in p for p in r["routes"]), r["routes"])
    st = r["status"]
    ck(f"Settings status: on, 7 AM and 5 PM, to her own Gmail ({st})",
       st == {"enabled": True, "times_local": ["07:00", "17:00"], "to": OWN,
              "google_status": "connected", "send_on": True})
    sr = r["send_route"]
    ck(f"'Email me now' sends one, to her ({sr})", sr[0] == 200 and sr[2] == 1 and sr[3] == [OWN])
    ck(f"   someone without Google is told to connect it, nothing sent ({r['send_route_unconnected']})",
       r["send_route_unconnected"] == [409, 0])
    ck("fixture cleaned up (no person_google rows it added)",
       sorted(r["post_person_google"]) == sorted(r["pre_person_google"]))

    print("\n── the provisioner ──")
    p = provisioner()
    ck("absent: off, 7:00 and 17:00, 2h, 7 days",
       p.get("absent") == {"enabled": False, "times_local": ["07:00", "17:00"], "older_than_hours": 2, "lookback_days": 7})
    ck("enabled: true turns it on, times sorted", (p.get("on") or {}).get("enabled") is True
       and p["on"]["times_local"] == ["07:00", "17:00"])
    ck("refuses a bad time, an unknown key, 0 days", all(str(p.get(k, "")).startswith("DIE ") for k in ("time", "key", "days")),
       {k: p.get(k) for k in ("time", "key", "days")})
    ck("enabled: 'yes' (not true) stays off", (p.get("yes_string") or {}).get("enabled") is False)

    print("\n── spam, automated, and group titles ──")
    filter_checks(r.get("filter"))

    print(f"\n{sum(ok)}/{len(ok)} passed")
    return 0 if ok and all(ok) else 1


def _load_text_followup():
    """The real filter, with the rest of the app stubbed, so --rules-only
    needs no sandbox and no installed server packages."""
    import importlib
    import sqlite3
    import types
    root = pathlib.Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    if "app.text_followup" in sys.modules:
        return sys.modules["app.text_followup"]
    app = types.ModuleType("app")
    app.__path__ = [str(root / "app")]
    app.__package__ = "app"
    sys.modules["app"] = app
    for name in ("accounts", "broker", "config", "imessage", "threads"):
        mod = types.ModuleType(f"app.{name}")
        mod.__package__ = "app"
        sys.modules[f"app.{name}"] = mod
    sys.modules["app.accounts"].DB_PATH = pathlib.Path("/tmp/text-followup-rules/accounts.db")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE imessages (person_key TEXT NOT NULL, guid TEXT NOT NULL, chat TEXT, "
        "sender TEXT, is_from_me INTEGER NOT NULL, sent_at TEXT NOT NULL, text_cipher BLOB NOT NULL, "
        "PRIMARY KEY (person_key, guid))")
    im = sys.modules["app.imessage"]
    im._db = lambda: conn

    class _Fernet:
        def encrypt(self, raw):
            return raw

        def decrypt(self, raw):
            return raw

    im._fernet = lambda: _Fernet()
    counters = {}

    def bump(name, by=1):
        counters[name] = counters.get(name, 0) + by
        return counters[name]

    sys.modules["app.threads"].bump_counter = bump
    return importlib.import_module("app.text_followup")


def rules_only() -> int:
    from datetime import datetime, timezone
    tf = _load_text_followup()
    conn = tf.imessage._db()

    def insert(items):
        for m in items:
            conn.execute(
                "INSERT INTO imessages (person_key, guid, chat, sender, is_from_me, sent_at, text_cipher) "
                "VALUES (?,?,?,?,?,?,?)",
                ("tf-filter", m["guid"], m["chat"], m["sender"], 1 if m["is_from_me"] else 0,
                 m["sent_at"], m["text"].encode()))
        conn.commit()

    threads = sys.modules["app.threads"]

    def read_counter(name):
        return threads.bump_counter(name, 0)

    print("── rules only (in memory, no sandbox) ──")
    filter_checks(exercise(tf, insert, datetime.now(timezone.utc), read_counter, timezone.utc))
    print(f"\n{sum(ok)}/{len(ok)} passed")
    return 0 if ok and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
