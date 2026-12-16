#!/usr/bin/env python3
"""Add members from inside a channel, over HTTP, against a scratch tenant.

  - any admin adds, not only the channel's creator (the owner opens the
    channel here; the admin, who did not, adds to it)
  - the person added sees the channel on their very next request, and could
    not before
  - adding someone already in the channel is a 409 and leaves exactly one row
  - a member gets 403 for add and remove, whether or not they are in the
    channel, and no row changes
  - removing takes the channel away again; removing someone not in it is 404
  - every status is checked against the thread_members rows (read-only
    SQLite) and the counters, as a before/after delta

Each person is a session cookie file (name=value). This creates a channel and
changes its membership, so --base must be a scratch tenant.

Run:
  python3 docs/channels/verify_channel_add_members.py --base http://127.0.0.1:8850 \\
    --owner cookie-owner.txt --admin cookie-casey.txt --admin-key casey \\
    --member cookie-max.txt --member-key max \\
    --threads-db /opt/yp1test/app-private/jarvis_threads.db
"""
import argparse
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--base", required=True)
ap.add_argument("--owner", required=True)
ap.add_argument("--admin", required=True)
ap.add_argument("--admin-key", required=True)
ap.add_argument("--member", required=True)
ap.add_argument("--member-key", required=True)
ap.add_argument("--threads-db", required=True)
a = ap.parse_args()
if a.base.rstrip("/").endswith(":8700"):
    sys.exit("REFUSING to run against the live app on :8700")

BASE = a.base.rstrip("/")
COOKIE = {k: open(p).read().strip() for k, p in (("owner", a.owner), ("admin", a.admin), ("member", a.member))}
ADMIN, MEMBER = a.admin_key, a.member_key
ok = []


def call(who, method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Cookie": COOKIE[who], "Origin": BASE, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw.decode()[:200]


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{extra}]" if extra and not cond else ""))


def rows(tid, person=None):
    db = sqlite3.connect(f"file:{a.threads_db}?mode=ro", uri=True)
    try:
        q = "SELECT person_key, added_by FROM thread_members WHERE thread_id = ?"
        args = [tid]
        if person:
            q += " AND person_key = ?"
            args.append(person)
        return db.execute(q, args).fetchall()
    finally:
        db.close()


def counters():
    _, c = call("owner", "GET", "/api/counters")
    c = c.get("counters", c) if isinstance(c, dict) else {}
    return {k: (v.get("value", 0) if isinstance(v, dict) else v) for k, v in c.items()}


def sees(who, tid):
    _, d = call(who, "GET", "/api/threads")
    return tid in {t["thread_id"] for t in d.get("threads", [])}


NAMES = ("channel_member_added", "channel_member_duplicate", "channel_member_add_refused",
         "channel_member_remove_refused", "channel_member_removed")
before = counters()

print("── a channel the owner opens ──")
s, d = call("owner", "POST", "/api/threads", {"name": f"Add members check {int(time.time())}"})
tid = (d or {}).get("thread", {}).get("thread_id")
ck("owner creates a channel (201)", s == 201 and tid, f"{s} {d}")
if not tid:
    sys.exit(1)
ck("only the owner is in it", [r[0] for r in rows(tid)] == ["owner"], f"{rows(tid)}")
ck(f"{MEMBER} does not see it yet", not sees("member", tid))
s, _ = call("member", "GET", f"/api/chat/history?thread_id={tid}")
ck(f"{MEMBER} cannot open it yet (404)", s == 404, str(s))

print("── a member cannot add or remove ──")
s, d = call("member", "POST", f"/api/threads/{tid}/members", {"person_key": MEMBER})
ck(f"{MEMBER} adding themselves is 403", s == 403, f"{s} {d}")
ck("and no row was written", rows(tid, MEMBER) == [], f"{rows(tid, MEMBER)}")

print("── an admin who did not open the channel adds to it ──")
s, d = call("admin", "POST", f"/api/threads/{tid}/members", {"person_key": ADMIN})
ck(f"{ADMIN} (admin, not the creator) adds themselves (201)", s == 201 and d.get("added") is True, f"{s} {d}")
s, d = call("admin", "POST", f"/api/threads/{tid}/members", {"person_key": MEMBER})
ck(f"{ADMIN} adds {MEMBER} (201, added)", s == 201 and d.get("added") is True, f"{s} {d}")
ck(f"exactly one row for {MEMBER}, added by {ADMIN}", rows(tid, MEMBER) == [(MEMBER, ADMIN)], f"{rows(tid, MEMBER)}")
ck(f"{MEMBER} sees the channel on the next request", sees("member", tid))
s, _ = call("member", "GET", f"/api/chat/history?thread_id={tid}")
ck(f"{MEMBER} can open it (200)", s == 200, str(s))

print("── duplicates are refused ──")
s, d = call("admin", "POST", f"/api/threads/{tid}/members", {"person_key": MEMBER})
ck(f"adding {MEMBER} again is 409", s == 409 and "already" in str(d).lower(), f"{s} {d}")
s, d = call("owner", "POST", f"/api/threads/{tid}/members", {"person_key": MEMBER})
ck("the owner adding them again is 409 too", s == 409, f"{s} {d}")
ck(f"still exactly one row for {MEMBER}", len(rows(tid, MEMBER)) == 1, f"{rows(tid, MEMBER)}")
s, d = call("owner", "GET", f"/api/threads/{tid}/members")
listed = [m["person_key"] for m in d.get("members", [])]
ck("the member list names each person once", sorted(listed) == sorted({"owner", ADMIN, MEMBER}) and len(listed) == 3,
   f"{listed}")

print("── a member inside the channel still cannot change it ──")
s, d = call("member", "DELETE", f"/api/threads/{tid}/members/{ADMIN}")
ck(f"{MEMBER} removing {ADMIN} is 403", s == 403, f"{s} {d}")
ck(f"{ADMIN} is still in it", len(rows(tid, ADMIN)) == 1)
s, d = call("member", "POST", f"/api/threads/{tid}/members", {"person_key": "owner"})
ck(f"{MEMBER} adding anyone is 403 (before the duplicate check)", s == 403, f"{s} {d}")

print("── other refusals ──")
s, _ = call("admin", "POST", f"/api/threads/{tid}/members", {"person_key": "nobody-by-this-key"})
ck("an unknown person is 422", s == 422, str(s))

print("── remove ──")
s, d = call("admin", "DELETE", f"/api/threads/{tid}/members/{MEMBER}")
ck(f"{ADMIN} removes {MEMBER} (200, removed)", s == 200 and d.get("removed") is True, f"{s} {d}")
ck(f"no row for {MEMBER}", rows(tid, MEMBER) == [])
ck(f"{MEMBER} no longer sees it", not sees("member", tid))
s, d = call("admin", "DELETE", f"/api/threads/{tid}/members/{MEMBER}")
ck("removing them again is 404", s == 404, f"{s} {d}")
s, d = call("admin", "POST", f"/api/threads/{tid}/members", {"person_key": MEMBER})
ck(f"{MEMBER} can be added back (201)", s == 201 and len(rows(tid, MEMBER)) == 1, f"{s} {d}")

after = counters()
delta = {k: after.get(k, 0) - before.get(k, 0) for k in NAMES}
print("── ledger ──")
print("  counter delta:", delta)
want = {"channel_member_added": 3, "channel_member_duplicate": 2, "channel_member_add_refused": 2,
        "channel_member_remove_refused": 1, "channel_member_removed": 1}
ck("each add, duplicate, refusal and removal was counted exactly", delta == want, f"want {want}")
print("  rows now:", sorted(rows(tid)))
print(f"\n{sum(ok)}/{len(ok)} passed  (channel {tid})")
sys.exit(0 if all(ok) else 1)
