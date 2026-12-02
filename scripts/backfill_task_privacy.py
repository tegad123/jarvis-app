#!/usr/bin/env python3
"""Mark existing text and personal-mail tasks private. Idempotent.

The same UPDATE runs from tasks_store.init() when the app starts, so an
upgrade is the backfill. This script is the one-shot for a tenant that
should be marked without waiting for the next process start.

It does not delete rows. A second run changes nothing.

The daily digest is not in this repo. It must call tasks_store.open_for(person,
role) (or POST /api/broker/tasks/open) instead of the unfiltered skill list.
Until that clone does, a mailed digest can still name private titles.
"""
import sys

from app import tasks_store


def main() -> int:
    marked = tasks_store.backfill_private()
    print(f"tasks_private_backfill {marked}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
