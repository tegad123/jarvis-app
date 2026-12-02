#!/usr/bin/env python3
"""scripts/migrations/drop_account_pin_columns.py: apply, rollback, and what each refuses.

Temp SQLite files only. Never a tenant's database, no network. The migration
is run the way a person runs it (its command line), on an accounts database
made the way the old code made one: the old CREATE TABLE, PIN hashes from
the old PBKDF2, then the app's own start-up on top (its indexes and tables).

  status      what is there, with no hash printed
  refusals    an app that still has PIN sign-in, no backup directory, a file
              that is not an accounts database, a SQLite too old: exit 1 and
              the database is byte-for-byte what it was
  apply       the two columns go; every other column of every row, every
              other table and every index is what it was; the backup is the
              database as it was (mode 600); the rollback file holds the
              hashes (mode 600); a second apply does nothing
  a failure   a drop that fails half-way leaves both columns and every hash
              (one transaction), and removes the rollback file it wrote
  rollback    after people were added, changed, switched off and removed:
              the columns come back, each remaining person's hash is the one
              they had (the old PIN check accepts their PIN and refuses a
              wrong one), rows written since the apply are kept, the removed
              person is named. A rollback file from another database, a
              broken one, and a second rollback are refused.
  ownership   run as root on a database owned by another user, the database
              and its -wal and -shm stay that user's (needs sudo that asks
              no password; said out loud when it cannot run)
  the app     the real app, signed in with Google (its own mock), with its
              connections open across apply and across rollback: the session
              goes on working, a new sign-in works, a person is added, and
              the old PIN routes answer 410 throughout

Canaries (each patches one line of the migration; --canaries runs them all):
  --canary-keep        the columns are not dropped
  --canary-damage      another column is changed and the migration's own
                       check is off
  --canary-lossy       the rollback restores nothing and its own check is off
  --canary-no-guard    the "app still has PIN sign-in" refusal is off
  --canary-not-atomic  a failed apply commits what it had done

    LT_PYTHONPATH=/path/to/site-packages python3 docs/accounts/verify_pin_columns_migration.py
"""
import hashlib
import importlib.util
import json
import os
import pathlib
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

APP_ROOT = pathlib.Path(__file__).resolve().parents[2]
MIGRATION = APP_ROOT / "scripts" / "migrations" / "drop_account_pin_columns.py"

spec = importlib.util.spec_from_file_location(
    "verify_lead_tracker", APP_ROOT / "docs" / "leads" / "verify_lead_tracker.py")
vlt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vlt)

# What the code with PIN sign-in created (app/accounts.py before the removal).
OLD_TABLE = """
CREATE TABLE IF NOT EXISTS accounts (
    person_key  TEXT PRIMARY KEY,
    role        TEXT NOT NULL CHECK (role IN ('owner','admin','member')),
    pin_hash    TEXT,
    pin_salt    TEXT,
    disabled    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    last_login  TEXT
);
"""
OLD_ROUNDS = 240_000
PEOPLE = (("dana", "owner", True), ("priya", "admin", True), ("omar", "member", True),
          ("maya", "member", False), ("lena", "member", False))

# canary -> (the text it replaces, what it becomes, which occurrence, checks that must fail)
CANARIES = {
    "keep": ('conn.execute(f"ALTER TABLE {TABLE} DROP COLUMN {column}")', "pass", 0,
             ["apply answers 0"]),
    "damage": ("if left or columns(conn) != others or now != was:",
               "conn.execute(\"UPDATE accounts SET role = 'member', disabled = 1\")\n            if False:", 0,
               ["every other column of every row is what it was"]),
    "lossy": ("(*[row.get(c) for c in wanted], row[\"person_key\"]))\n",
              "(*[None for c in wanted], row[\"person_key\"]))\n"
              "                cur = conn.execute('SELECT 1')\n"
              "                cur = type('C', (), {'rowcount': 1})()\n"
              "            saved['values'] = []; restored = []\n"
              "            if True:\n", 0,
              ["each remaining person's hash and salt are the ones they had"]),
    "no-guard": ("    if found:\n", "    if False:\n", 0,
                 ["an app that still has PIN sign-in: refused (1)"]),
    "not-atomic": ('            conn.execute("ROLLBACK")\n            if rollback_file.exists():',
                   '            conn.execute("COMMIT")\n            if rollback_file.exists():', 0,
                   ["a drop that fails half-way leaves the database as it was"]),
}

P = F = 0
NOT_RUN = []
FAILED = []


def ck(name, cond, extra=None):
    global P, F
    P, F = P + bool(cond), F + (not cond)
    if not cond:
        FAILED.append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond or extra is None else f"  {extra}"))
    return bool(cond)


def old_hash(pin: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt_hex), OLD_ROUNDS).hex()


def old_verify(db: pathlib.Path, person: str, pin: str) -> bool:
    """The old code's PIN check, on the columns as they are now."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT pin_hash, pin_salt, disabled FROM accounts WHERE person_key = ?", (person,)).fetchone()
    except sqlite3.OperationalError:
        return False
    finally:
        con.close()
    return bool(row and row[0] and not row[2] and old_hash(pin, row[1]) == row[0])


def make_old(db: pathlib.Path) -> dict:
    """An accounts table as the old code left it. Returns {person: pin}."""
    pins = {}
    con = sqlite3.connect(str(db))
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(OLD_TABLE)
    for key, role, has_pin in PEOPLE:
        salt = secrets.token_bytes(16).hex() if has_pin else None
        pin = "-".join(secrets.token_hex(2) for _ in range(3)) if has_pin else None
        con.execute("INSERT INTO accounts (person_key, role, pin_hash, pin_salt, disabled, created_at, updated_at, "
                    "last_login) VALUES (?,?,?,?,0,?,?,?)",
                    (key, role, old_hash(pin, salt) if has_pin else None, salt, "2026-10-01T00:00:00Z",
                     "2026-10-02T00:00:00Z", "2026-10-03T00:00:00Z" if has_pin else None))
        if has_pin:
            pins[key] = pin
    con.commit()
    con.close()
    return pins


def snapshot(db: pathlib.Path) -> dict:
    """Everything in the database, read from the file."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM accounts ORDER BY person_key")]
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('accounts', 'sqlite_sequence') "
            "ORDER BY name")]
        return {
            "columns": [r[1] for r in con.execute("PRAGMA table_info(accounts)")],
            "pins": {r["person_key"]: (r.get("pin_hash"), r.get("pin_salt")) for r in rows
                     if r.get("pin_hash") is not None or r.get("pin_salt") is not None},
            "others": [{k: v for k, v in r.items() if k not in ("pin_hash", "pin_salt")} for r in rows],
            "tables": {t: [tuple(r) for r in con.execute(f'SELECT * FROM "{t}" ORDER BY 1')] for t in tables},
            "indexes": sorted((r[0], r[1]) for r in con.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")),
            "integrity": con.execute("PRAGMA integrity_check").fetchone()[0],
        }
    finally:
        con.close()


def mode(path) -> str:
    return oct(stat.S_IMODE(os.stat(path).st_mode))


class Migration:
    """The migration's command line, as it is or with one canary's line changed."""

    def __init__(self, tmp: pathlib.Path, canary: str = ""):
        self.script = MIGRATION
        self.missing = None
        if canary:
            old, new, nth, _ = CANARIES[canary]
            src = MIGRATION.read_text()
            if old not in src:
                self.missing = old
                return
            at = -1
            for _ in range(nth + 1):
                at = src.index(old, at + 1)
            self.script = tmp / "migration_canary.py"
            self.script.write_text(src[:at] + new + src[at + len(old):])

    def run(self, *args, sudo: bool = False):
        cmd = (["sudo", "-n"] if sudo else []) + [sys.executable, str(self.script), *map(str, args)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return p.returncode, p.stdout + p.stderr


def app_root(tmp: pathlib.Path, name: str, old: bool) -> pathlib.Path:
    root = tmp / name
    (root / "app").mkdir(parents=True)
    src = (APP_ROOT / "app" / "accounts.py").read_text()
    (root / "app" / "accounts.py").write_text(
        src + ("\n\ndef set_pin(person_key, role=None):\n    return 'old'\n" if old else ""))
    return root


def files_in(d: pathlib.Path) -> list:
    return sorted(p.name for p in d.iterdir())


def script_level(tmp: pathlib.Path, mig: Migration) -> None:
    db = tmp / "state" / "jarvis_accounts.db"
    db.parent.mkdir()
    backups = tmp / "backups"
    backups.mkdir(mode=0o700)
    pins = make_old(db)
    # A second table and the email index the app adds, so "nothing else changed" has something to look at.
    con = sqlite3.connect(str(db))
    con.execute("ALTER TABLE accounts ADD COLUMN email TEXT")
    con.execute("CREATE UNIQUE INDEX idx_accounts_email_lower ON accounts(lower(email)) WHERE email IS NOT NULL")
    con.execute("CREATE TABLE person_features (person_key TEXT NOT NULL, feature TEXT NOT NULL, enabled INTEGER NOT NULL, "
                "PRIMARY KEY (person_key, feature))")
    con.executemany("UPDATE accounts SET email = ? WHERE person_key = ?",
                    [(f"{k}@example.com", k) for k, _, _ in PEOPLE])
    con.execute("INSERT INTO person_features VALUES ('omar', 'leads', 0)")
    con.commit()
    con.close()
    new_app, old_app = app_root(tmp, "app-new", False), app_root(tmp, "app-old", True)
    start = snapshot(db)

    print("\nstatus")
    rc, out = mig.run("status", "--db", db)
    said = json.loads(out) if rc == 0 else {}
    ck("status reads the two columns, five rows, three holding a PIN",
       (said.get("pin_columns"), said.get("rows"), said.get("rows_holding_a_pin")) == (["pin_hash", "pin_salt"], 5, 3), out)
    ck("and prints no hash or salt", not any(h and h in out for pair in start["pins"].values() for h in pair))
    ck("the old PIN check accepts dana's PIN before anything is dropped (the hashes here are real)",
       old_verify(db, "dana", pins["dana"]) and not old_verify(db, "dana", "aaaa-bbbb-cccc"))

    print("\nrefusals")
    rc, out = mig.run("apply", "--db", db, "--app-root", old_app, "--backup-dir", backups)
    ck("an app that still has PIN sign-in: refused (1)", rc == 1 and "still has PIN sign-in" in out, (rc, out[-300:]))
    ck("and the database is what it was, with no backup written", snapshot(db) == start and files_in(backups) == [],
       files_in(backups))
    rc, out = mig.run("apply", "--db", db, "--app-root", new_app, "--backup-dir", tmp / "nowhere")
    ck("no backup directory: refused (1), database as it was", rc == 1 and "no backup directory" in out
       and snapshot(db) == start, (rc, out[-300:]))
    other = tmp / "other.db"
    con = sqlite3.connect(str(other))
    con.execute("CREATE TABLE threads (id TEXT)")
    con.commit()
    con.close()
    rc, out = mig.run("apply", "--db", other, "--app-root", new_app, "--backup-dir", backups)
    ck("a database with no accounts table: refused (1)", rc == 1 and "not an accounts database" in out, (rc, out[-300:]))
    rc, out = mig.run("apply", "--db", tmp / "missing.db", "--app-root", new_app, "--backup-dir", backups)
    ck("no database at that path: refused (1), and none is created", rc == 1 and not (tmp / "missing.db").exists(),
       (rc, out[-300:]))
    spec_m = importlib.util.spec_from_file_location("pin_migration", mig.script)
    module = importlib.util.module_from_spec(spec_m)
    spec_m.loader.exec_module(module)
    module.MIN_SQLITE = (99, 0, 0)
    try:
        module.apply(db, new_app, backups)
        refused = ""
    except module.Refused as exc:
        refused = str(exc)
    ck("a SQLite too old for DROP COLUMN: refused in words, database as it was",
       "DROP COLUMN needs 3.35" in refused and snapshot(db) == start and files_in(backups) == [], refused)

    print("\na failure half-way")
    con = sqlite3.connect(str(db))
    con.execute("CREATE INDEX idx_test_blocks_second_drop ON accounts(pin_salt)")
    con.commit()
    con.close()
    blocked = snapshot(db)
    rc, out = mig.run("apply", "--db", db, "--app-root", new_app, "--backup-dir", backups)
    ck("the second drop fails: the migration answers 1 and says nothing was committed",
       rc == 1 and ("nothing committed" in out or "as it was" in out), (rc, out[-400:]))
    ck("a drop that fails half-way leaves the database as it was", snapshot(db) == blocked,
       (snapshot(db)["columns"], len(snapshot(db)["pins"])))
    ck("and the rollback file it had written is removed (only the backup stays)",
       [n for n in files_in(backups) if n.startswith("pin-columns.")] == [], files_in(backups))
    con = sqlite3.connect(str(db))
    con.execute("DROP INDEX idx_test_blocks_second_drop")
    con.commit()
    con.close()
    for name in files_in(backups):
        (backups / name).unlink()
    ck("companion: with the blocking index gone the database is the one this started with", snapshot(db) == start)
    time.sleep(1.1)

    print("\napply")
    held_open = sqlite3.connect(str(db))
    held_open.execute("SELECT COUNT(*) FROM accounts").fetchone()
    rc, out = mig.run("apply", "--db", db, "--app-root", new_app, "--backup-dir", backups)
    ck("apply answers 0", rc == 0, (rc, out[-400:]))
    after = snapshot(db)
    ck("the two columns are gone and no PIN hash is left in the table",
       "pin_hash" not in after["columns"] and "pin_salt" not in after["columns"] and after["pins"] == {},
       after["columns"])
    ck("the columns that are left are the ones that were there, in the same order",
       after["columns"] == [c for c in start["columns"] if c not in ("pin_hash", "pin_salt")], after["columns"])
    ck("every other column of every row is what it was", after["others"] == start["others"] and len(after["others"]) == 5,
       [r for r in after["others"] if r not in start["others"]][:2])
    ck("every other table and every index is what it was, and the file passes SQLite's integrity check",
       after["tables"] == start["tables"] and after["indexes"] == start["indexes"] and after["integrity"] == "ok",
       (after["indexes"], after["integrity"]))
    ck("the old PIN check now refuses dana's right PIN: there is nothing to check it against",
       not old_verify(db, "dana", pins["dana"]))
    ck("a connection that was open across the drop still reads and writes",
       held_open.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 5
       and held_open.execute("UPDATE accounts SET updated_at = updated_at WHERE person_key = 'dana'").rowcount == 1)
    held_open.commit()
    held_open.close()
    names = files_in(backups)
    backup = next((backups / n for n in names if n.startswith("jarvis_accounts.db.before-pin-drop.")), None)
    rb = next((backups / n for n in names if n.startswith("pin-columns.")), None)
    ck("one backup and one rollback file were written, both mode 600",
       len(names) == 2 and backup and rb and mode(backup) == "0o600" and mode(rb) == "0o600",
       [(n, mode(backups / n)) for n in names])
    ck("the backup is the database as it was, PIN hashes included", bool(backup) and snapshot(backup) == start)
    saved = json.loads(rb.read_text()) if rb else {}
    ck("the rollback file holds exactly the three people's hash and salt",
       {r["person_key"]: (r["pin_hash"], r["pin_salt"]) for r in saved.get("values", [])} == start["pins"]
       and len(start["pins"]) == 3)
    ck("the migration's output names both files and prints no hash",
       str(backup) in out and str(rb) in out and not any(h in out for pair in start["pins"].values() for h in pair))
    rc, out = mig.run("status", "--db", db)
    said = json.loads(out) if rc == 0 else {}
    ck("status now reads no PIN column and no row holding a PIN",
       (said.get("pin_columns"), said.get("rows_holding_a_pin"), said.get("rows")) == ([], 0, 5), out)
    rc, out = mig.run("apply", "--db", db, "--app-root", new_app, "--backup-dir", backups)
    ck("a second apply answers 0, says the columns are already gone, and writes nothing",
       rc == 0 and "already gone" in out and files_in(backups) == names and snapshot(db) == after, (rc, out[-300:]))

    print("\nrollback")
    con = sqlite3.connect(str(db))
    con.execute("INSERT INTO accounts (person_key, role, disabled, created_at, updated_at, email) "
                "VALUES ('zoe', 'member', 0, '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z', 'zoe@example.com')")
    con.execute("UPDATE accounts SET role = 'member', last_login = '2026-11-02T00:00:00Z' WHERE person_key = 'priya'")
    con.execute("UPDATE accounts SET disabled = 1 WHERE person_key = 'dana'")
    con.execute("DELETE FROM accounts WHERE person_key = 'omar'")
    con.execute("INSERT INTO person_features VALUES ('zoe', 'tasks', 0)")
    con.commit()
    con.close()
    later = snapshot(db)

    copy = tmp / "copy.db"
    shutil.copy(db, copy)
    rc, out = mig.run("rollback", "--db", copy, "--rollback-file", rb)
    ck("a rollback file taken from another database: refused (1), that database unchanged",
       rc == 1 and "was taken from" in out and snapshot(copy)["columns"] == later["columns"], (rc, out[-300:]))
    broken = tmp / "broken.json"
    broken.write_text('{"format": "something-else", "values": []}')
    rc, out = mig.run("rollback", "--db", db, "--rollback-file", broken)
    ck("a file this script did not write: refused (1), database unchanged", rc == 1 and snapshot(db) == later,
       (rc, out[-300:]))
    rc, out = mig.run("rollback", "--db", db, "--rollback-file", tmp / "none.json")
    ck("no rollback file at that path: refused (1)", rc == 1 and snapshot(db) == later, (rc, out[-300:]))

    rc, out = mig.run("rollback", "--db", db, "--rollback-file", rb)
    ck("rollback answers 0", rc == 0, (rc, out[-400:]))
    back = snapshot(db)
    ck("both columns are back", "pin_hash" in back["columns"] and "pin_salt" in back["columns"], back["columns"])
    ck("each remaining person's hash and salt are the ones they had",
       back["pins"] == {k: v for k, v in start["pins"].items() if k != "omar"} and len(back["pins"]) == 2,
       sorted(back["pins"]))
    ck("the old PIN check accepts priya's PIN again and refuses a wrong one",
       old_verify(db, "priya", pins["priya"]) and not old_verify(db, "priya", "aaaa-bbbb-cccc"))
    ck("dana, switched off since the apply, has her hash back and stays switched off",
       "dana" in back["pins"] and not old_verify(db, "dana", pins["dana"])
       and next(r for r in back["others"] if r["person_key"] == "dana")["disabled"] == 1)
    ck("rows written since the apply are kept: the new person, the changed role, the removed person stays removed",
       back["others"] == later["others"] and back["tables"] == later["tables"] and back["integrity"] == "ok",
       [r["person_key"] for r in back["others"]])
    ck("the person removed since the apply is named as not restored, and no hash is printed",
       "NOT restored" in out and "omar" in out
       and not any(h in out for pair in start["pins"].values() for h in pair), out[-300:])
    ck("someone who never had a PIN still has none",
       all(k not in back["pins"] for k in ("maya", "lena", "zoe")))
    rc, out = mig.run("rollback", "--db", db, "--rollback-file", rb)
    ck("a second rollback is refused (1): it would overwrite what is there", rc == 1 and snapshot(db) == back,
       (rc, out[-300:]))
    time.sleep(1.1)
    rc, out = mig.run("apply", "--db", db, "--app-root", new_app, "--backup-dir", backups)
    again = snapshot(db)
    ck("and the migration applies again after a rollback: columns gone, other columns the same, two more files",
       rc == 0 and again["pins"] == {} and again["others"] == back["others"] and len(files_in(backups)) == 4,
       (rc, files_in(backups)))


def ownership(tmp: pathlib.Path, mig: Migration) -> None:
    print("\nownership")
    if os.geteuid() != 0 and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode != 0:
        NOT_RUN.append("ownership (needs root, or sudo that asks no password)")
        print("  NOT RUN  this needs root or sudo that asks no password; the three ownership checks did not run")
        return
    sudo = os.geteuid() != 0
    me = os.getuid()
    box = tmp / "owned"
    box.mkdir()
    os.chmod(tmp, 0o755)
    db = box / "jarvis_accounts.db"
    make_old(db)
    backups = tmp / "root-backups"
    new_app = app_root(tmp, "app-new-owned", False)
    pre = (["sudo", "-n"] if sudo else [])
    subprocess.run(pre + ["mkdir", "-m", "700", str(backups)], check=True)
    owner = lambda p: os.stat(p).st_uid  # noqa: E731
    # Root runs it, as on a host. The tenant's user (here: the one running this) owns the database.
    rc, out = mig.run("apply", "--db", db, "--app-root", new_app, "--backup-dir", backups, sudo=sudo)
    family = [p for p in (db, pathlib.Path(str(db) + "-wal"), pathlib.Path(str(db) + "-shm")) if p.exists()]
    ck("root applies it on a database another user owns", rc == 0 and "pin_hash" not in snapshot(db)["columns"],
       (rc, out[-300:]))
    ck("the database and its -wal and -shm are still that user's", all(owner(p) == me for p in family),
       [(p.name, owner(p)) for p in family])
    con = sqlite3.connect(str(db))
    try:
        con.execute("UPDATE accounts SET updated_at = 'x' WHERE person_key = 'dana'")
        con.commit()
        wrote = True
    except sqlite3.OperationalError as exc:
        wrote = str(exc)
    finally:
        con.close()
    ck("and that user can still write to it", wrote is True, wrote)
    listing = subprocess.run(pre + ["stat", "-c", "%U %a %n", *[
        str(backups / n) for n in subprocess.run(pre + ["ls", str(backups)], capture_output=True, text=True).stdout.split()
    ]], capture_output=True, text=True).stdout.split("\n")
    ck("the backup and the rollback file are root's, mode 600",
       [ln.split(" ")[:2] for ln in listing if ln] == [["root", "600"]] * 2, listing)
    subprocess.run(pre + ["rm", "-rf", str(backups)], check=False)


CHILD = r'''
import importlib.util, json, os, sqlite3, sys
from pathlib import Path
from fastapi.testclient import TestClient
from app import accounts, threads
import app.main as main
import signin_mock as sm

spec = importlib.util.spec_from_file_location("pin_migration", os.environ["MIG_SCRIPT"])
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)
db, backups, app_root = Path(os.environ["JARVIS_ACCOUNTS_DB"]), Path(os.environ["MIG_BACKUPS"]), Path(os.environ["APP_ROOT"])
out = {}

def cols():
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [r[1] for r in con.execute("PRAGMA table_info(accounts)")]
    finally:
        con.close()

def pins():
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        if "pin_hash" not in cols():
            return None
        return sorted(r[0] for r in con.execute("SELECT person_key FROM accounts WHERE pin_hash IS NOT NULL"))
    finally:
        con.close()

def works(c, tag):
    """What a signed-in person and a new arrival can do right now."""
    got = {"session": c.get("/api/session").status_code}
    fresh = TestClient(main.app)
    sm.google_signin(fresh, "priya@example.com")
    got["new_signin"] = sm.signed_in(fresh)
    phone = sm.phone_signin(TestClient(main.app), "omar@example.com")
    got["phone"] = phone.get("person_key")
    key = "new_" + tag
    try:
        accounts.add(key, "member")
        accounts.set_email(key, key + "@example.com")
        got["added"] = (accounts.get(key) or {}).get("email")
    except Exception as exc:
        got["added"] = repr(exc)
    got["accounts"] = accounts._ensure().execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    got["pin_web"] = c.post("/api/login", json={"person_key": "dana", "pin": os.environ["DANA_PIN"]}).status_code
    got["pin_phone"] = c.post("/api/app/login", json={"person_key": "dana", "pin": os.environ["DANA_PIN"]}).status_code
    return got

with TestClient(main.app) as c:
    for key in ("dana", "priya", "omar"):
        accounts.set_email(key, key + "@example.com")
    sm.google_signin(c, "dana@example.com")
    out["start"] = {"cols": cols(), "pins": pins(), "who": sm.signed_in(c), "works": works(c, "a")}
    try:
        res = mig.apply(db, app_root, backups)
        out["apply"] = {"changed": res["changed"], "dropped": res["dropped"]}
        rollback_file = res["rollback_file"]
    except Exception as exc:
        out["apply"] = repr(exc)
        rollback_file = None
    out["after_apply"] = {"cols": cols(), "pins": pins(), "who": sm.signed_in(c), "works": works(c, "b")}
    if rollback_file:
        try:
            res = mig.rollback(db, Path(rollback_file))
            out["rollback"] = {"restored": sorted(res["restored"]), "missing": res["missing"]}
        except Exception as exc:
            out["rollback"] = repr(exc)
    out["after_rollback"] = {"cols": cols(), "pins": pins(), "who": sm.signed_in(c), "works": works(c, "c")}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out["integrity"] = con.execute("PRAGMA integrity_check").fetchone()[0]
    con.close()
print("RESULT " + json.dumps(out))
'''


def with_the_app(tmp: pathlib.Path, mig: Migration) -> None:
    print("\nthe app, open across apply and rollback")
    box = tmp / "app-box"
    shared = box / "skills" / "_shared"
    shared.mkdir(parents=True)
    for name, src in vlt.SHARED.items():
        (shared / name).write_text(src)
    (box / "hermes" / "state").mkdir(parents=True)
    (box / "backups").mkdir(mode=0o700)
    (box / "identity.json").write_text(json.dumps({"people": {
        key: {"name": key.title(), "display_name": key.title(), "roles": [role]}
        for key, role in [(k, r) for k, r, _ in PEOPLE] + [(f"new_{t}", "member") for t in "abc"]}}))
    (box / "runtime.json").write_text(json.dumps(
        {"client": {"timezone": "America/Chicago", "slug": "lt"}, "skills": {"leads": {"source": "store"}}}))
    pins = make_old(box / "accounts.db")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_"))}
    extra = os.environ.get("LT_PYTHONPATH", "")
    env.update({
        "APP_ROOT": str(APP_ROOT), "MIG_SCRIPT": str(mig.script), "MIG_BACKUPS": str(box / "backups"),
        "DANA_PIN": pins["dana"],
        "PYTHONPATH": os.pathsep.join(x for x in (extra, str(APP_ROOT), str(APP_ROOT / "docs")) if x),
        "HERMES_HOME": str(box / "hermes"), "JARVIS_SKILLS_ROOT": str(box / "skills"),
        "LT_RUNTIME": str(box / "runtime.json"), "LT_IDENTITY": str(box / "identity.json"),
        "JARVIS_LEADS_DB": str(box / "leads.db"), "JARVIS_ACCOUNTS_DB": str(box / "accounts.db"),
        "JARVIS_THREADS_DB": str(box / "threads.db"), "JARVIS_TASKS_DB": str(box / "tasks.db"),
        "JARVIS_ACTIVITY_FEED": str(box / "feed.jsonl"),
        "JARVIS_TEAM_FILE": str(box / "hermes" / "state" / "team.json"), "JARVIS_SWITCH_SENTINEL": "off",
        "APP_SESSION_SECRET": "verify-pin-migration-secret", "APP_COOKIE_SECURE": "0",
        "APP_PUBLIC_ORIGIN": "http://testserver", "APP_GOOGLE_OAUTH_MOCK": "1", "APP_TENANT_SLUG": "lt",
        "APP_LOGIN_MAX_FAILURES": "1000",
    })
    proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                          capture_output=True, text=True, timeout=300)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    if not ck("the app ran through apply and rollback and reported back", bool(line), proc.stderr[-1500:]):
        return
    got = json.loads(line[-1][7:])

    def fine(step: dict, roster: int, tag: str) -> bool:
        w = step["works"]
        return (step["who"] == "dana" and w["session"] == 200 and w["new_signin"] == "priya" and w["phone"] == "omar"
                and w["added"] == f"new_{tag}@example.com" and w["accounts"] == roster
                and w["pin_web"] == 410 and w["pin_phone"] == 410)

    ck("with the old columns there and full: Google signs people in, a person is added, and a right PIN gets 410",
       got["start"]["pins"] == ["dana", "omar", "priya"] and fine(got["start"], 6, "a"), got["start"])
    ck("apply, with the app's connections open, drops both columns", got["apply"] == {
        "changed": True, "dropped": ["pin_hash", "pin_salt"]} and got["after_apply"]["pins"] is None, got["apply"])
    ck("after it dana's session still works, a new sign-in and a phone sign-in work, and a person is added",
       fine(got["after_apply"], 7, "b"), got["after_apply"])
    ck("rollback, with the app's connections open, puts both columns and the three hashes back",
       got.get("rollback") == {"restored": ["dana", "omar", "priya"], "missing": []}
       and got["after_rollback"]["pins"] == ["dana", "omar", "priya"], got.get("rollback"))
    ck("after it the app works the same, and a right PIN still gets 410: the app does not read the columns",
       fine(got["after_rollback"], 8, "c") and got["integrity"] == "ok", got["after_rollback"])


def run(canary: str = "") -> bool:
    global P, F
    P = F = 0
    NOT_RUN.clear()
    FAILED.clear()
    with tempfile.TemporaryDirectory(prefix="verify-pin-migration-") as raw:
        tmp = pathlib.Path(raw)
        mig = Migration(tmp, canary)
        if mig.missing:
            print(f"  CANARY {canary}: DID NOT RUN (the line it rewrites is not in the migration)")
            return False
        for section in (script_level, ownership, with_the_app):
            try:
                section(tmp, mig)
            except Exception as exc:  # a canary can leave a database no later step expects
                ck(f"{section.__name__} ran to its end", False, repr(exc))
    return True


def main() -> int:
    names = [n for n in CANARIES if f"--canary-{n}" in sys.argv]
    if "--canaries" in sys.argv:
        names = list(CANARIES)
    if not names:
        run()
        print(f"\n{P} passed, {F} failed" + (f"; NOT RUN: {'; '.join(NOT_RUN)}" if NOT_RUN else ""))
        return 0 if P and not F else 1
    fired_all = True
    summary = []
    for name in names:
        print(f"\n[CANARY: {name}] checks below are expected to go red")
        ran = run(name)
        must = CANARIES[name][3]
        fired = ran and all(m in FAILED for m in must)
        fired_all = fired_all and fired
        summary.append(f"  CANARY {name}: {'fired' if fired else 'DID NOT FIRE'} "
                       f"({F} checks failed; must include: {must[0]})")
    print("\n" + "\n".join(summary))
    return 0 if fired_all else 1


if __name__ == "__main__":
    sys.exit(main())
