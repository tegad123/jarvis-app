#!/usr/bin/env python3
"""What is in the App Review demo tenant, for a before/after comparison.

Read-only. Run on the host before and after re-applying the manifest
(`provision_tenant.py --upgrade`) and compare the two outputs:

    sudo /opt/jarvis/venv/bin/python docs/mobile/demo_tenant_ledger.py > /root/appreview-before.json
    ... the upgrade ...
    sudo /opt/jarvis/venv/bin/python docs/mobile/demo_tenant_ledger.py > /root/appreview-after.json
    diff /root/appreview-before.json /root/appreview-after.json && echo "nothing lost"

It prints, as sorted JSON:

  rows       rows per table in the tenant's four SQLite databases. The app's
             own counters are left out: they grow with every request.
  reviewer   whether the reviewer has an account, its role, whether it is
             disabled, whether a PIN is set, and a fingerprint of the stored
             PIN hash. The fingerprint changes if and only if the PIN does.
             It is a hash of a salted hash, not the PIN and not its hash.
  pin_file   whether the root-only file with the reviewer's PIN is there, its
             mode, size and time of last change. Never its content.

Every database is opened read-only, no file is created beside it, and no
request is made to the running tenant. Rows a person adds between the two
runs (a sign-in on a phone adds one to app_devices) show up as a difference;
that is the point.

docs/mobile/verify_demo_signin.py uses read() for its own before/after check,
so what this prints is what that test compares.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import stat
import sys
import time
from pathlib import Path

SLUG = "appreview"
REVIEWER = "reviewer"
DATABASES = {
    "accounts": "app-private/jarvis_accounts.db",
    "threads": "app-private/jarvis_threads.db",
    "leads": "hermes/state/jarvis_leads.db",
    "tasks": "hermes/state/jarvis_tasks.db",
}
# The app's own bookkeeping, written on every request.
GROWS = ("counters", "counter_days")


def _open(path: Path) -> sqlite3.Connection:
    """Read-only, and without leaving a file behind. The databases are in WAL
    mode: while the app has one open its -shm file is there and is used as it
    is. With no -wal and no -shm (the app is stopped) a plain read-only open
    would create a -shm owned by whoever runs this, root, which the app's
    user could not then write. immutable=1 reads the file and creates nothing."""
    live = any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm"))
    return sqlite3.connect(f"file:{path}?{'mode=ro' if live else 'immutable=1'}", uri=True)


def rows(path: Path) -> dict:
    """{table: rows} for every table that has any; {} when the file is not there."""
    if not path.is_file():
        return {}
    con = _open(path)
    try:
        names = [n for (n,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        counted = {n: con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        con.close()
    return {n: c for n, c in sorted(counted.items()) if c and n not in GROWS}


def reviewer(path: Path) -> dict:
    if not path.is_file():
        return {"account": False}
    con = _open(path)
    try:
        row = con.execute("SELECT role, disabled, pin_hash, pin_salt FROM accounts WHERE person_key=?",
                          (REVIEWER,)).fetchone()
    finally:
        con.close()
    if row is None:
        return {"account": False}
    role, disabled, pin_hash, pin_salt = row
    mark = hashlib.sha256(f"{pin_hash}:{pin_salt}".encode()).hexdigest()[:16] if pin_hash else None
    return {"account": True, "role": role, "disabled": bool(disabled), "pin_set": bool(pin_hash),
            "pin_fingerprint": mark}


def pin_file(path: Path) -> dict:
    try:
        st = path.stat()
    except FileNotFoundError:
        return {"exists": False}
    except PermissionError:
        return {"exists": True, "readable_here": False}
    return {"exists": True, "mode": stat.filemode(st.st_mode), "owner_uid": st.st_uid, "bytes": st.st_size,
            "changed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))}


def read(root: Path, pin_path: Path = None) -> dict:
    out = {"rows": {name: rows(root / rel) for name, rel in DATABASES.items()},
           "reviewer": reviewer(root / DATABASES["accounts"])}
    if pin_path is not None:
        out["pin_file"] = pin_file(pin_path)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(f"/opt/{SLUG}"), help="the tenant's directory")
    ap.add_argument("--pin-file", type=Path, default=Path(f"/root/onboarding/{SLUG}-reviewer-pin.txt"))
    args = ap.parse_args(argv)
    missing = [rel for rel in DATABASES.values() if not (args.root / rel).is_file()]
    if missing:
        print(f"REFUSED: {args.root} is not a two-user tenant's directory; missing {missing}", file=sys.stderr)
        return 2
    if not os.access(args.root / DATABASES["accounts"], os.R_OK):
        print(f"REFUSED: cannot read {args.root / DATABASES['accounts']}; run as root", file=sys.stderr)
        return 2
    print(json.dumps(read(args.root, args.pin_file), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
