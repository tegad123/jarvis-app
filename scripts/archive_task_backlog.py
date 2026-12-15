#!/usr/bin/env python3
"""Archive an old task backlog. Dry run unless --apply.

Picks unfinished tasks nobody has touched for --older-than-days (created and
last changed before the cutoff). Never picks a task still waiting for review,
one due today or later, or a high-priority task unless --include-high.
Archived is not deleted: each one is back with --undo REPORT.

Run as the tenant's app user with the app's environment, like
backfill_task_privacy.py:

    python scripts/archive_task_backlog.py --older-than-days 14
    python scripts/archive_task_backlog.py --older-than-days 14 --source email --apply
    python scripts/archive_task_backlog.py --undo <report.json> --apply

--apply writes a report of every task it archived and the status it had,
before archiving the first one.
"""
import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import config, tasks_store

BY = "backlog-archive"


def pick(older_than_days: int, sources, assignee, include_high: bool):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
    today = tasks_store._today().isoformat()
    rows = tasks_store._ensure().execute(
        "SELECT * FROM tasks WHERE status IN ('open','in_progress') AND reviewed_at IS NOT NULL "
        "AND deleted_at IS NULL "
        "AND created_at < ? AND updated_at < ? ORDER BY created_at", (cutoff, cutoff)).fetchall()
    out = []
    for r in rows:
        t = dict(r)
        if sources and t["source"] not in sources:
            continue
        if assignee is not None and (t.get("assignee") or "") != assignee:
            continue
        if t["priority"] == "high" and not include_high:
            continue
        if t.get("deadline") and t["deadline"][:10] >= today:
            continue
        out.append(t)
    return out


def summary(tasks, show: int) -> None:
    print(f"tasks matched: {len(tasks)}")
    if not tasks:
        return
    print("by source:   " + ", ".join(f"{k} {v}" for k, v in Counter(t["source"] for t in tasks).most_common()))
    print("by assignee: " + ", ".join(f"{k or 'unassigned'} {v}"
                                      for k, v in Counter(t.get("assignee") for t in tasks).most_common()))
    print(f"oldest {tasks[0]['created_at'][:10]}, newest {tasks[-1]['created_at'][:10]}")
    for t in tasks[:show]:
        print(f"  {t['task_id']}  {t['created_at'][:10]}  {t['source']:<7} {t['title'][:70]}")
    if len(tasks) > show:
        print(f"  ... and {len(tasks) - show} more")


def archive(tasks, report: Path) -> int:
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({"by": BY, "at": datetime.now(timezone.utc).isoformat(),
                                  "tasks": [{"task_id": t["task_id"], "status": t["status"]} for t in tasks]},
                                 indent=2) + "\n")
    done = 0
    for t in tasks:
        tasks_store.set_archived(t["task_id"], True, by=BY)
        done += 1
    tasks_store._bump("tasks_backlog_archived", done)
    return done


def undo(report: Path, apply: bool) -> int:
    entries = json.loads(report.read_text())["tasks"]
    back = []
    for e in entries:
        t = tasks_store.get(e["task_id"])
        if t and t["status"] == "archived":
            back.append(e)
    print(f"in report: {len(entries)}; still archived and would come back: {len(back)}")
    if not apply:
        print("dry run: nothing changed. Add --apply to restore them.")
        return 0
    for e in back:
        tasks_store.set_archived(e["task_id"], False, by=BY)
        if e["status"] == "in_progress":
            tasks_store.set_status(e["task_id"], "in_progress", by=BY)
    tasks_store._bump("tasks_backlog_restored", len(back))
    print(f"restored {len(back)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--older-than-days", type=int, default=14)
    ap.add_argument("--source", action="append", choices=sorted(tasks_store.SOURCES),
                    help="only tasks from this source (repeatable); default every source")
    ap.add_argument("--assignee", help="only this person's tasks; '' for unassigned")
    ap.add_argument("--include-high", action="store_true", help="also archive high-priority tasks")
    ap.add_argument("--show", type=int, default=20, help="how many matched tasks to list")
    ap.add_argument("--report", type=Path, help="where --apply writes its undo report")
    ap.add_argument("--undo", type=Path, metavar="REPORT", help="restore the tasks an earlier --apply archived")
    ap.add_argument("--apply", action="store_true", help="make the change; without it nothing is written")
    a = ap.parse_args(argv)
    if a.undo:
        return undo(a.undo, a.apply)
    if a.older_than_days < 1:
        ap.error("--older-than-days must be at least 1")
    tasks = pick(a.older_than_days, set(a.source or ()), a.assignee, a.include_high)
    summary(tasks, a.show)
    if not a.apply:
        print("dry run: nothing changed. Add --apply to archive them.")
        return 0
    if not tasks:
        return 0
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = a.report or (config.HERMES_HOME / "state" / f"task_backlog_archive-{stamp}.json")
    n = archive(tasks, report)
    print(f"archived {n}; undo report {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
