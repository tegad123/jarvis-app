#!/usr/bin/env python3
"""Drop accounts.pin_hash and accounts.pin_salt from one tenant's accounts database.

PIN sign-in was removed. The app no longer reads or writes these two columns
and works the same with them present or gone, so this migration is cleanup:
it removes PIN hashes that nothing uses. There were never PIN tables; the two
columns are all of it.

NOT RUN BY ANYTHING. A person runs it, on one tenant, after a human yes for
that tenant. docs/accounts/PIN_COLUMNS_MIGRATION.md has the commands.

    status    --db PATH
              What is there: the columns, how many rows hold a PIN hash, the
              SQLite version. Reads only. Prints no hash.

    apply     --db PATH --app-root DIR --backup-dir DIR
              1. Refuses unless the app at --app-root is the code without
                 PIN sign-in (the old code reads these columns and would
                 fail on every sign-in without them).
              2. Copies the whole database to --backup-dir (mode 600).
              3. Writes the two columns' values to a rollback file beside it
                 (mode 600). It holds PIN hashes: treat it like the database.
              4. Drops the two columns in one transaction, and commits only
                 if every other column of every row is byte-for-byte what it
                 was. Otherwise nothing is changed.
              Columns already gone: says so, exits 0, changes nothing.

    rollback  --db PATH --rollback-file FILE
              Adds the two columns back and puts back each person's values
              from the rollback file, in one transaction, committed only if
              every other column is what it was. Rows written since the
              apply are kept. A person removed since then is reported and
              skipped. Run this BEFORE going back to code that has PIN
              sign-in.

Exit codes: 0 done or nothing to do, 1 refused or failed (nothing changed),
2 bad arguments.

SQLite 3.35 or newer is needed for DROP COLUMN; an older one is refused.
The app may stay up: the change takes the write lock for a moment, and the
app's open connections go on working (proved in
docs/accounts/verify_pin_columns_migration.py).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

COLUMNS = ("pin_hash", "pin_salt")
TABLE = "accounts"
MIN_SQLITE = (3, 35, 0)
FORMAT = "jarvis-pin-columns-rollback-1"
BUSY_MS = 30000
# What the code with PIN sign-in has in app/accounts.py, and the code without it does not.
OLD_CODE_MARKS = ("def set_pin(", "def verify(")


class Refused(Exception):
    """Nothing was changed."""


def say(message: str) -> None:
    print(f"pin-columns: {message}", flush=True)


def connect(db: Path) -> sqlite3.Connection:
    if not db.is_file():
        raise Refused(f"no database at {db}")
    # isolation_level=None: this script says BEGIN and COMMIT itself.
    conn = sqlite3.connect(str(db), timeout=BUSY_MS / 1000, isolation_level=None)
    conn.execute(f"PRAGMA busy_timeout={BUSY_MS}")
    return conn


def read_only(db: Path) -> sqlite3.Connection:
    if not db.is_file():
        raise Refused(f"no database at {db}")
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=BUSY_MS / 1000)


def columns(conn: sqlite3.Connection) -> List[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})")]


def has_table(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone())


def other_columns(conn: sqlite3.Connection) -> List[str]:
    return [c for c in columns(conn) if c not in COLUMNS]


def digest_others(conn: sqlite3.Connection, names: List[str]) -> Tuple[int, str]:
    """(rows, a digest of the named columns of every row, in person_key order)."""
    listed = ", ".join(f'"{c}"' for c in names)
    h = hashlib.sha256()
    n = 0
    for row in conn.execute(f'SELECT {listed} FROM {TABLE} ORDER BY person_key'):
        h.update(repr(tuple(row)).encode())
        n += 1
    return n, h.hexdigest()


def pin_values(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    present = [c for c in COLUMNS if c in columns(conn)]
    if not present:
        return []
    listed = ", ".join(present)
    out = []
    for row in conn.execute(f"SELECT person_key, {listed} FROM {TABLE} ORDER BY person_key"):
        values = dict(zip(present, row[1:]))
        if any(v is not None for v in values.values()):
            out.append({"person_key": row[0], **values})
    return out


def status(db: Path) -> Dict[str, Any]:
    conn = read_only(db)
    try:
        if not has_table(conn):
            raise Refused(f"{db} has no {TABLE} table; this is not an accounts database")
        present = [c for c in COLUMNS if c in columns(conn)]
        return {
            "db": str(db),
            "sqlite": sqlite3.sqlite_version,
            "can_drop_columns": sqlite3.sqlite_version_info >= MIN_SQLITE,
            "pin_columns": present,
            "rows": conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0],
            "rows_holding_a_pin": len(pin_values(conn)),
        }
    finally:
        conn.close()


def app_is_without_pin(app_root: Path) -> None:
    source = app_root / "app" / "accounts.py"
    if not source.is_file():
        raise Refused(f"no app/accounts.py under {app_root}; --app-root is the tenant's app checkout")
    text = source.read_text()
    found = [mark for mark in OLD_CODE_MARKS if mark in text]
    if found:
        raise Refused(f"the app at {app_root} still has PIN sign-in ({', '.join(found)} in app/accounts.py). "
                      "It reads these columns. Upgrade the tenant's app first.")


def keep_owner(db: Path, before: os.stat_result) -> List[str]:
    """Run as root, SQLite can leave the database's -wal and -shm files owned
    by root, and the tenant's app could then not write. Give them the owner
    the database has. Returns what was changed, for the report."""
    changed = []
    for path in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm")):
        if not path.exists():
            continue
        now = path.stat()
        if (now.st_uid, now.st_gid) != (before.st_uid, before.st_gid):
            try:
                os.chown(path, before.st_uid, before.st_gid)
                changed.append(path.name)
            except PermissionError as exc:
                raise Refused(f"{path} is owned by uid {now.st_uid}, not the database's owner {before.st_uid}, "
                              f"and it could not be given back ({exc}). Fix its owner before the app writes.")
    return changed


def write_private(path: Path, data: bytes) -> None:
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def backup_database(db: Path, to: Path) -> None:
    """A consistent copy, WAL included, through SQLite's own backup."""
    fd = os.open(str(to), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    src = read_only(db)
    dst = sqlite3.connect(str(to))
    try:
        src.backup(dst)
        # One file, not three: the copy carries the source's WAL setting.
        dst.execute("PRAGMA journal_mode=DELETE")
    finally:
        dst.close()
        src.close()
    check = sqlite3.connect(f"file:{to}?mode=ro", uri=True)
    try:
        ok = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if ok != "ok":
        raise Refused(f"the backup at {to} failed its integrity check ({ok})")


def apply(db: Path, app_root: Path, backup_dir: Path, stamp: Optional[str] = None) -> Dict[str, Any]:
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        raise Refused(f"this Python's SQLite is {sqlite3.sqlite_version}; DROP COLUMN needs 3.35 or newer. "
                      "Nothing was changed. Run this with a Python built on a newer SQLite.")
    app_is_without_pin(app_root)
    before_stat = db.stat() if db.is_file() else None
    conn = connect(db)
    try:
        if not has_table(conn):
            raise Refused(f"{db} has no {TABLE} table; this is not an accounts database")
        present = [c for c in COLUMNS if c in columns(conn)]
        if not present:
            say(f"{db}: the PIN columns are already gone. Nothing to do.")
            return {"changed": False, "dropped": [], "backup": None, "rollback_file": None}
        if not backup_dir.is_dir():
            raise Refused(f"no backup directory at {backup_dir}; make it first (root only, mode 700)")
        stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = backup_dir / f"jarvis_accounts.db.before-pin-drop.{stamp}"
        rollback_file = backup_dir / f"pin-columns.{stamp}.json"
        for path in (backup, rollback_file):
            if path.exists():
                raise Refused(f"{path} already exists; nothing was changed")
        backup_database(db, backup)
        say(f"backup written: {backup}")

        conn.execute("BEGIN IMMEDIATE")
        try:
            others = other_columns(conn)
            was = digest_others(conn, others)
            held = pin_values(conn)
            write_private(rollback_file, json.dumps({
                "format": FORMAT, "db": str(db.resolve()), "taken_at": stamp, "columns": present,
                "rows": was[0], "values": held,
            }, indent=1).encode())
            for column in present:
                conn.execute(f"ALTER TABLE {TABLE} DROP COLUMN {column}")
            left = [c for c in COLUMNS if c in columns(conn)]
            now = digest_others(conn, others)
            if left or columns(conn) != others or now != was:
                raise Refused(f"after the drop the table was not what it should be (columns left: {left}; "
                              f"rows {was[0]} -> {now[0]}; other columns {'same' if now[1] == was[1] else 'CHANGED'})")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            if rollback_file.exists():
                rollback_file.unlink()
            say("the drop was undone inside its transaction; the database is as it was "
                f"(the backup stays at {backup})")
            raise
    finally:
        conn.close()
    given_back = keep_owner(db, before_stat)
    say(f"dropped {', '.join(present)} from {TABLE} in {db}: {was[0]} rows, {len(held)} held a PIN hash, "
        "every other column unchanged")
    if given_back:
        say(f"gave these back to the database's owner: {', '.join(given_back)}")
    say(f"rollback file (holds the PIN hashes, mode 600): {rollback_file}")
    return {"changed": True, "dropped": present, "backup": str(backup), "rollback_file": str(rollback_file),
            "rows": was[0], "rows_that_held_a_pin": len(held)}


def rollback(db: Path, rollback_file: Path, allow_other_path: bool = False) -> Dict[str, Any]:
    if not rollback_file.is_file():
        raise Refused(f"no rollback file at {rollback_file}")
    try:
        saved = json.loads(rollback_file.read_text())
    except ValueError as exc:
        raise Refused(f"{rollback_file} is not readable JSON ({exc})")
    if saved.get("format") != FORMAT or not isinstance(saved.get("values"), list):
        raise Refused(f"{rollback_file} is not a rollback file this script wrote")
    wanted = [c for c in saved.get("columns") or [] if c in COLUMNS]
    if not wanted:
        raise Refused(f"{rollback_file} names no PIN column")
    if saved.get("db") != str(db.resolve()) and not allow_other_path:
        raise Refused(f"{rollback_file} was taken from {saved.get('db')}, not {db.resolve()}. "
                      "Pass --allow-other-path only if this is that same database, moved.")
    for row in saved["values"]:
        if not isinstance(row, dict) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(row.get("person_key") or "")):
            raise Refused(f"{rollback_file} has a row that is not a person")
    before_stat = db.stat() if db.is_file() else None
    conn = connect(db)
    try:
        if not has_table(conn):
            raise Refused(f"{db} has no {TABLE} table; this is not an accounts database")
        conn.execute("BEGIN IMMEDIATE")
        try:
            there = [c for c in wanted if c in columns(conn)]
            if there and pin_values(conn):
                raise Refused(f"{db} already has {', '.join(there)} with values in them; "
                              "this rollback would overwrite them. Nothing was changed.")
            others = other_columns(conn)
            was = digest_others(conn, others)
            for column in wanted:
                if column not in there:
                    conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN {column} TEXT")
            restored, missing = [], []
            for row in saved["values"]:
                sets = ", ".join(f"{c} = ?" for c in wanted)
                cur = conn.execute(f"UPDATE {TABLE} SET {sets} WHERE person_key = ?",
                                   (*[row.get(c) for c in wanted], row["person_key"]))
                (restored if cur.rowcount == 1 else missing).append(row["person_key"])
            now = digest_others(conn, others)
            back = {r["person_key"]: {c: r.get(c) for c in wanted} for r in pin_values(conn)}
            want = {r["person_key"]: {c: r.get(c) for c in wanted} for r in saved["values"]
                    if r["person_key"] in restored}
            if now != was or back != want or any(c not in columns(conn) for c in wanted):
                raise Refused("after the restore the table was not what it should be "
                              f"(other columns {'same' if now == was else 'CHANGED'}; "
                              f"PIN values {'same as saved' if back == want else 'DIFFER from saved'})")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            say("the restore was undone inside its transaction; the database is as it was")
            raise
    finally:
        conn.close()
    given_back = keep_owner(db, before_stat)
    say(f"put back {', '.join(wanted)} on {TABLE} in {db}: {len(restored)} of {len(saved['values'])} "
        "saved PIN hashes restored, every other column unchanged")
    if missing:
        say(f"NOT restored, no such person now: {', '.join(missing)}")
    if given_back:
        say(f"gave these back to the database's owner: {', '.join(given_back)}")
    return {"changed": True, "restored": restored, "missing": missing}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("status")
    s.add_argument("--db", required=True)
    a = sub.add_parser("apply")
    a.add_argument("--db", required=True)
    a.add_argument("--app-root", required=True, help="the tenant's app checkout, e.g. /opt/<slug>/jarvis-app")
    a.add_argument("--backup-dir", required=True, help="an existing root-only directory")
    r = sub.add_parser("rollback")
    r.add_argument("--db", required=True)
    r.add_argument("--rollback-file", required=True)
    r.add_argument("--allow-other-path", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.command == "status":
            print(json.dumps(status(Path(args.db)), indent=1))
        elif args.command == "apply":
            apply(Path(args.db), Path(args.app_root), Path(args.backup_dir))
        else:
            rollback(Path(args.db), Path(args.rollback_file), args.allow_other_path)
    except Refused as exc:
        say(f"REFUSED: {exc}")
        return 1
    except sqlite3.Error as exc:
        say(f"FAILED, nothing committed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
