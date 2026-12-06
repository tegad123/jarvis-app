#!/usr/bin/env python3
"""Put the owner's pending text invites that calendar_auto_add would add today
onto their own calendar. A dry run unless --apply.

Run from the app root with the app's environment, as the app user. Reads the
Approvals queue without expiring anything, and approves each chosen row with
approvals.auto_approve_calendar, which touches no other row. Nothing is
rejected, archived or deleted: every row it does not add stays pending.

A pending invite is added only when, re-checked against the text that filed
it: it starts more than 15 minutes from now, the start is plausible, the new
text itself sets the time, imessage_watch.auto_verdict says "add" (Spencer's
own words, a stated clock time, no tentative wording, one reading of the
time, nothing matching or at that time on the calendar), and it is the one
kept of the pending invites for the same appointment (same chat or a similar
title within an hour; the newest is kept) and matches no invite approved in
the last 14 days.

Prints JSON: counts by reason, and each row added with its local time and
title. No message text, no chat names.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import approvals, imessage, imessage_watch as w, platform_store  # noqa: E402
from app.appointment_time import local_label  # noqa: E402
from app.inbox_watch import _when  # noqa: E402


def _body(row):
    a = row["action_json"] or {}
    if isinstance(a, str):
        a = json.loads(a)
    return a, ((a.get("params") or {}).get("body") or {})


def _invite(row):
    a, body = _body(row)
    if not (row["status"] == "pending" and row["origin"] == "broker" and row["skill"] == "imessage"
            and a.get("api") == "calendar" and a.get("method") == "events.insert" and a.get("person") == w.PERSON):
        return None
    start = _when(str((body.get("start") or {}).get("dateTime") or ""))
    desc = str(body.get("description") or "")
    return {"id": row["id"], "created_at": row["created_at"], "guid": str(row.get("source_id") or ""),
            "title": str(body.get("summary") or ""), "start": start,
            "chat": desc.split("chat:", 1)[1].strip() if "chat:" in desc else ""}


def _text(guid):
    found = imessage._db().execute(
        "SELECT chat, is_from_me, sent_at, text_cipher FROM imessages WHERE guid=? AND person_key=?",
        (guid, w.PERSON)).fetchone()
    if not found:
        return None
    return {"chat": str(found["chat"] or ""), "from_me": bool(found["is_from_me"]),
            "sent_at": str(found["sent_at"] or ""), "text": w._text(found["text_cipher"]).strip()}


def _same(a, b):
    when_a, when_b = datetime.fromisoformat(a["start"]), datetime.fromisoformat(b["start"])
    return abs(when_a - when_b) <= w.SAME_TIME and (
        (a["chat"] and a["chat"] == b["chat"]) or w.similar(a["title"], b["title"]) >= 0.34)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="approve the chosen rows (default: dry run)")
    args = ap.parse_args()
    now = datetime.now(timezone.utc)
    left, chosen = {}, []

    def leave(reason, item):
        left.setdefault(reason, []).append(item["id"])

    invites = [i for i in (_invite(r) for r in platform_store.list_approvals()) if i]
    approved = [{"chat": f["chat"], "title": f["title"], "start": _when(f["start"]) or ""}
                for f in _approved_recent(now)]
    candidates = []
    for item in invites:
        if not item["start"]:
            leave("no start", item)
            continue
        if datetime.fromisoformat(item["start"]) <= now + w.NOW_ISH:
            leave("starts now or has started", item)
            continue
        src = _text(item["guid"]) if item["guid"] else None
        if src is None:
            leave("text not found", item)
            continue
        why = w._sane_start(item["start"], src["text"], now)
        if why:
            leave(why, item)
            continue
        if not w._anchored(src["text"]):
            leave("the new text sets no time", item)
            continue
        item["src"] = src
        candidates.append(item)

    candidates.sort(key=lambda i: i["created_at"], reverse=True)
    kept = []
    for item in candidates:
        if any(_same(item, k) for k in kept):
            leave("same appointment as a newer pending invite", item)
            continue
        if any(f["start"] and _same(item, f) for f in approved):
            leave("already approved in the last 14 days", item)
            continue
        kept.append(item)

    for item in kept:
        src = item["src"]
        verdict, reason = w.auto_verdict(item["title"], item["start"], src["text"], src["from_me"],
                                         src["sent_at"], w._prior(src["chat"], src["sent_at"]), now)
        if verdict != "add":
            leave(reason, item)
            continue
        entry = {"id": item["id"], "start_local": local_label(datetime.fromisoformat(item["start"])),
                 "start": item["start"], "title": item["title"]}
        if args.apply:
            try:
                out = approvals.auto_approve_calendar(item["id"], via="calendar_auto_backfill")
            except (LookupError, ValueError) as exc:
                leave(f"not approved: {exc}", item)
                continue
            entry["state"] = out.get("state")
            entry["event_created"] = bool(out.get("event_id"))
            if out.get("state") != "executed":
                entry["reason"] = out.get("reason")
        chosen.append(entry)

    print(json.dumps({
        "mode": "apply" if args.apply else "dry-run", "at": now.isoformat(),
        "pending_invites": len(invites),
        "added" if args.apply else "would_add": len(chosen),
        "created": sum(1 for c in chosen if c.get("state") == "executed"),
        "left_pending": {k: len(v) for k, v in sorted(left.items())},
        "left_pending_total": sum(len(v) for v in left.values()),
        "rows": chosen,
    }, indent=2, default=str))
    return 0


def _approved_recent(now):
    out = []
    for row in platform_store.recent_skill_approvals(["imessage", "inbox"], now - w.CALENDAR_WINDOW):
        if row["status"] != "approved":
            continue
        _, body = _body(row)
        start = str((body.get("start") or {}).get("dateTime") or "")
        desc = str(body.get("description") or "")
        if start:
            out.append({"chat": desc.split("chat:", 1)[1].strip() if "chat:" in desc else "",
                        "title": str(body.get("summary") or ""), "start": start})
    return out


if __name__ == "__main__":
    sys.exit(main())
