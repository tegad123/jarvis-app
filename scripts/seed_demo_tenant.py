#!/usr/bin/env python3
"""Fill the App Review demo tenant with invented data and set up the reviewer's sign-in.

The demo tenant is docs/tenants/appreview.yaml: an invented brokerage. A
person stamps it with scripts/provision_tenant.py; this script then gives it
something to look at (channels with a conversation, leads, tasks) and makes
sure the App Store reviewer can sign in. Nothing here is copied from any real
team.

On the host, as root, after the tenant's app has started once:

    sudo /opt/jarvis/venv/bin/python /opt/appreview/jarvis-app/scripts/seed_demo_tenant.py

That re-runs this file as the tenant's app user with the tenant's own paths.
Running it again adds nothing twice.

The reviewer signs in with Google, as the one address the manifest gives
them (REVIEWER_ADDRESS). This script holds no password and makes none: the
Google account is made by a person, and its password goes in App Store
Connect's sign-in fields and nowhere else. What it does here is give the
reviewer an account row with that address, turn their sign-in back on if a
reviewer tried "Turn off your sign-in", and switch off the features a
reviewer cannot finish.

There is no PIN. A tenant seeded before PIN sign-in was removed may still
hold PIN hashes and a PIN file; this empties the first and removes the
second, and says so. Nothing reads either any more.

It refuses to touch anything that is not the demo tenant: the tenant's slug
and people must be the manifest's, every address must be a reserved one
(RFC 2606) except the reviewer's, which must be exactly REVIEWER_ADDRESS,
writes must be off, and the lead and task lists must hold demo rows only.
--inside is the half that runs as the app user; a person does not normally
call it.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
MANIFEST = REPO / "docs" / "tenants" / "appreview.yaml"
PLATFORM_PYTHON = Path("/opt/jarvis/venv/bin/python")
ONBOARDING = Path("/root/onboarding")

REVIEWER = "reviewer"
REVIEWER_ROLE = "member"
# The one address in the demo tenant that is not a reserved one: the Google
# account App Review signs in with. A person makes that account.
REVIEWER_ADDRESS = "appreview@34dev.com"
# Each of these opens on something a reviewer cannot finish: pairing a Mac,
# saving a website password, sending mail from a mailbox nobody connected.
REVIEWER_FEATURES_OFF = ("imessage", "browser", "send")
MARK = "demo:"
# Reserved for documentation and testing (RFC 2606): mail to them goes nowhere.
# Apart from the reviewer's, the manifest and the rows below use .invalid only: a blocked tenant's
# start-up check (scripts/templates/preflight.sh) refuses .example in its
# config, and nothing here should read like the thing that check looks for.
RESERVED = (".example", ".test", ".invalid", ".localhost", "example.com", "example.net", "example.org")


class Refused(Exception):
    """This is not the demo tenant, or not in a state this script will touch."""


def say(line: str) -> None:
    print(f"seed: {line}", flush=True)


def load_manifest() -> Dict[str, Any]:
    import yaml  # noqa: PLC0415

    manifest = yaml.safe_load(MANIFEST.read_text())
    people = manifest.get("people") or {}
    if REVIEWER not in people:
        raise Refused(f"{MANIFEST.name} has no person '{REVIEWER}'")
    for key, person in people.items():
        problem = address_problem(key, person)
        if problem:
            raise Refused(f"{MANIFEST.name}: {problem}")
    return manifest


def reserved(address: str) -> bool:
    domain = str(address).strip().lower().rpartition("@")[2]
    return bool(domain) and any(domain == r or domain.endswith(r if r.startswith(".") else "." + r) for r in RESERVED)


def address_problem(key: str, person: Dict[str, Any]) -> Optional[str]:
    """Why this person's addresses are not the demo tenant's, or None. The
    reviewer has exactly REVIEWER_ADDRESS; everyone else has reserved ones."""
    addresses = [str(a).strip().lower() for a in person.get("email") or []]
    if key == REVIEWER:
        if addresses != [REVIEWER_ADDRESS]:
            return f"{key}'s address must be {REVIEWER_ADDRESS} and nothing else"
        return None
    if any(not reserved(a) for a in addresses):
        return f"{key} has an address that is not a reserved address"
    return None


# ── what a reviewer finds ────────────────────────────────────────────────────
# Phone numbers are in 555-0100..0199 (reserved for fiction), addresses are on
# streets that say what they are, and every lead's source is "Demo".

CHANNELS: List[Dict[str, Any]] = [
    {
        "name": "general", "category": "Team", "members": ["owner", "riley", "sam", REVIEWER],
        "messages": [
            (-3, "09:05", "owner", "Morning all. Reminder that everything in this workspace is sample data for the demo."),
            (-3, "09:12", "riley", "Got it. I added the two sample closings to Tasks so the list isn't empty."),
            (-2, "14:30", "sam", "Open house at 12 Sample Lane went well. Three sign-ins, all in Leads now."),
            (-1, "10:02", REVIEWER, "Thanks Sam. I'll follow up with the Placeholder family tomorrow."),
            (-1, "10:05", "owner", "Perfect. Ask the assistant if you want a summary of who is due."),
        ],
    },
    {
        "name": "listings", "category": "Team", "members": ["owner", "sam", REVIEWER],
        "messages": [
            (-2, "11:15", "sam", "New sample listing: 48 Placeholder Court, 3 bed, 2 bath, listed at $425,000."),
            (-2, "11:20", REVIEWER, "Photos are booked for Thursday at 10."),
            (-1, "16:40", "owner", "Price change on 7 Demo Ridge: now $389,000."),
        ],
    },
    {
        "name": "deal-12-sample-lane", "category": "Deals", "members": ["owner", "riley", REVIEWER],
        "messages": [
            (-4, "13:00", "riley", "Offer accepted on 12 Sample Lane. Option period ends Friday."),
            (-3, "09:45", REVIEWER, "Inspection is scheduled for Wednesday at 2."),
            (-1, "15:10", "riley", "Title commitment received. Waiting on the survey."),
        ],
    },
]

DIRECT: List[Dict[str, str]] = [
    {"role": "user", "content": "Who do I need to follow up with this week?"},
    {"role": "assistant", "content": (
        "From your sample leads: Jordan Placeholder is due today (toured 48 Placeholder Court), "
        "Casey Sample is due tomorrow, and Taylor Testcase the day after. "
        "Everything in this workspace is demo data.")},
]

# owner, temperature, status, pipeline, days until the next follow-up (None = none).
LEADS: List[Dict[str, Any]] = [
    {"ref": "jordan", "name": "Jordan Placeholder", "email": "jordan.placeholder@mail.invalid", "phone": "512-555-0101",
     "property": "48 Placeholder Court", "price_point": "$425,000", "owner_person": REVIEWER, "temperature": "Hot",
     "status": "Responded", "pipeline": "Touring", "due": 0, "notes": "Demo lead. Toured on Saturday, wants a second look."},
    {"ref": "casey", "name": "Casey Sample", "email": "casey.sample@mail.invalid", "phone": "512-555-0102",
     "property": "7 Demo Ridge", "price_point": "$389,000", "owner_person": REVIEWER, "temperature": "Warm",
     "status": "Responded", "pipeline": "Contacted", "due": 1, "notes": "Demo lead. Asked about schools nearby."},
    {"ref": "taylor", "name": "Taylor Testcase", "email": "taylor.testcase@mail.invalid", "phone": "512-555-0103",
     "property": "", "price_point": "$300,000 to $350,000", "owner_person": REVIEWER, "temperature": "Cold",
     "status": "No Response", "pipeline": "New", "due": 2, "notes": "Demo lead. Signed in at the open house."},
    {"ref": "morgan", "name": "Morgan Mockingbird", "email": "morgan.mockingbird@mail.invalid", "phone": "512-555-0104",
     "property": "12 Sample Lane", "price_point": "$512,000", "owner_person": REVIEWER, "temperature": "Hot",
     "status": "Scheduled", "pipeline": "Offer Made", "due": 3, "notes": "Demo lead. Offer accepted, option period this week."},
    {"ref": "devon", "name": "Devon Dummy", "email": "devon.dummy@mail.invalid", "phone": "512-555-0105",
     "property": "", "price_point": "Under $300,000", "owner_person": REVIEWER, "temperature": "Warm",
     "status": "No Response", "pipeline": "New", "due": -1, "notes": "Demo lead. Left a voicemail last week."},
    {"ref": "quinn", "name": "Quinn Fictional", "email": "quinn.fictional@mail.invalid", "phone": "512-555-0106",
     "property": "3 Specimen Street", "price_point": "$640,000", "owner_person": "sam", "temperature": "Warm",
     "status": "Responded", "pipeline": "Touring", "due": 1, "notes": "Demo lead. Relocating in the spring."},
    {"ref": "harper", "name": "Harper Imaginary", "email": "harper.imaginary@mail.invalid", "phone": "512-555-0107",
     "property": "", "price_point": "$450,000", "owner_person": "sam", "temperature": "Cold",
     "status": "Not Interested", "pipeline": "Lost", "due": None, "notes": "Demo lead. Decided to keep renting."},
    {"ref": "rowan", "name": "Rowan Pretend", "email": "rowan.pretend@mail.invalid", "phone": "512-555-0108",
     "property": "21 Template Trail", "price_point": "$475,000", "owner_person": "owner", "temperature": "Hot",
     "status": "Responded", "pipeline": "Contacted", "due": 0, "notes": "Demo lead. Referred by a past sample client."},
]

# deadline in days from today; then = the status it moves to after it is made.
TASKS: List[Dict[str, Any]] = [
    {"ref": "inspection", "title": "Confirm the inspection time for 12 Sample Lane", "by": "riley", "assignee": REVIEWER,
     "priority": "high", "deadline": 0, "source": "manual", "detail": "Demo task. Wednesday at 2 with the sample inspector."},
    {"ref": "jordan-call", "title": "Call Jordan Placeholder about a second showing", "by": REVIEWER, "assignee": REVIEWER,
     "priority": "high", "deadline": 0, "source": "manual", "detail": "Demo task."},
    {"ref": "photos", "title": "Book listing photos for 48 Placeholder Court", "by": "sam", "assignee": REVIEWER,
     "priority": "medium", "deadline": 2, "source": "manual", "detail": "Demo task. Thursday at 10.", "then": "in_progress"},
    {"ref": "survey", "title": "Send the survey to the title company", "by": "owner", "assignee": REVIEWER,
     "priority": "medium", "deadline": 4, "source": "meeting", "detail": "Demo task from the Monday sample meeting."},
    {"ref": "flyer", "title": "Draft the open house flyer for 7 Demo Ridge", "by": REVIEWER, "assignee": REVIEWER,
     "priority": "low", "deadline": 6, "source": "manual", "detail": "Demo task."},
    {"ref": "signs", "title": "Pick up the yard signs", "by": "riley", "assignee": REVIEWER,
     "priority": "low", "deadline": -1, "source": "manual", "detail": "Demo task.", "then": "done"},
    {"ref": "closing", "title": "Prepare closing documents for 12 Sample Lane", "by": "owner", "assignee": "riley",
     "priority": "high", "deadline": 5, "source": "meeting", "detail": "Demo task."},
    {"ref": "comps", "title": "Pull comparable sales for 3 Specimen Street", "by": "owner", "assignee": "sam",
     "priority": "medium", "deadline": 3, "source": "manual", "detail": "Demo task."},
]


# ── the half that runs as the tenant's app user ──────────────────────────────

def check_tenant(manifest: Dict[str, Any]) -> None:
    """Refuse anything that is not the demo tenant, before any import that
    could create a file."""
    slug = manifest["slug"]
    if (os.environ.get("APP_TENANT_SLUG") or "").strip() != slug:
        raise Refused(f"APP_TENANT_SLUG is not {slug}: this is not the demo tenant")
    if (os.environ.get("JARVIS_ALLOW_WRITES") or "0").strip() not in ("", "0"):
        raise Refused("JARVIS_ALLOW_WRITES is on: the demo tenant must not be able to send")
    for name in ("JARVIS_ACCOUNTS_DB", "JARVIS_THREADS_DB", "JARVIS_LEADS_DB", "JARVIS_TASKS_DB",
                 "JARVIS_ACTIVITY_FEED", "JARVIS_TEAM_FILE", "JARVIS_IDENTITY_CONFIG", "HERMES_HOME"):
        if not (os.environ.get(name) or "").strip():
            raise Refused(f"{name} is not set: run this without --inside, as root, so the tenant's paths are used")
    # A wrong path would make a new, empty database that no app reads, and the
    # seed would look like it worked. The running app made these already.
    for name in ("JARVIS_ACCOUNTS_DB", "JARVIS_THREADS_DB", "JARVIS_LEADS_DB", "JARVIS_TASKS_DB"):
        if not Path(os.environ[name]).is_file():
            raise Refused(f"{name} points at a file that does not exist; start the tenant's app once first")

    identity_file = Path(os.environ["JARVIS_IDENTITY_CONFIG"])
    try:
        ident = json.loads(identity_file.read_text())
    except (OSError, ValueError) as exc:
        raise Refused(f"cannot read the tenant's identity file ({type(exc).__name__})")
    if ident.get("client") != slug:
        raise Refused(f"the tenant's identity is for {ident.get('client')!r}, not {slug}")
    want, have = manifest["people"], ident.get("people") or {}
    if set(have) != set(want):
        raise Refused("the tenant's people are not the demo manifest's people")
    for key, person in have.items():
        if person.get("name") != want[key].get("name") and "assistant" not in (person.get("roles") or []):
            raise Refused(f"the tenant's {key} is not the demo manifest's {key}")
        problem = address_problem(key, person)
        if problem:
            raise Refused(f"the tenant's {problem}")


def at(days: int, clock: str) -> str:
    hour, minute = (int(part) for part in clock.split(":"))
    day = datetime.now(timezone.utc) + timedelta(days=days)
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat()


def seed_channels(threads) -> Dict[str, int]:
    made = {"channels": 0, "messages": 0}
    categories = {c["name"]: c["category_id"] for c in threads.categories()}
    existing = {t["name"] for t in threads.list_threads(include_archived=True, unscoped=True)}
    for spec in CHANNELS:
        if spec["name"] in existing:
            continue
        if spec["category"] not in categories:
            categories[spec["category"]] = threads.create_category(spec["category"], "owner")["category_id"]
        thread = threads.create_thread(spec["name"], created_by="user", creator=spec["members"][0],
                                       category_id=categories[spec["category"]])
        for person in spec["members"][1:]:
            threads.add_member(thread["thread_id"], person, added_by=spec["members"][0])
        rows = [{"role": "user", "author": who, "content": text, "ts": at(days, clock)}
                for days, clock, who, text in spec["messages"]]
        threads.append_messages(thread["thread_id"], *rows)
        made["channels"] += 1
        made["messages"] += len(rows)
    direct = threads.ensure_direct(REVIEWER)
    if not threads.get_history(direct["thread_id"]):
        rows = [dict(m, ts=at(-1, f"08:{30 + i}"), **({"author": REVIEWER} if m["role"] == "user" else {}))
                for i, m in enumerate(DIRECT)]
        threads.append_messages(direct["thread_id"], *rows)
        made["messages"] += len(rows)
    return made


def seed_leads(leads_store) -> int:
    today = leads_store.today_local()
    made = 0
    for spec in LEADS:
        ref = MARK + "lead:" + spec["ref"]
        if leads_store.get_by_external(ref):
            continue
        due = None if spec["due"] is None else (today + timedelta(days=spec["due"])).isoformat()
        fields = {k: spec[k] for k in ("email", "phone", "property", "price_point", "owner_person", "temperature",
                                       "status", "pipeline", "notes")}
        lead = leads_store.create(spec["name"], created_by="user", source="Demo", external_ref=ref,
                                  next_touch_at=due, **fields)
        leads_store.add_touch(lead["lead_id"], spec["owner_person"], "created", note=spec["notes"], next_touch_at=due)
        made += 1
    return made


def seed_tasks(tasks_store) -> int:
    today = tasks_store._today()  # the tenant's day, as the task list counts it
    have = {row[0] for row in tasks_store._ensure().execute(
        "SELECT external_ref FROM tasks WHERE external_ref LIKE ?", (MARK + "%",))}
    made = 0
    for spec in TASKS:
        ref = MARK + "task:" + spec["ref"]
        if ref in have:
            continue
        task = tasks_store.create(
            spec["title"], spec["by"], assignee=spec["assignee"], priority=spec["priority"], source=spec["source"],
            deadline=(today + timedelta(days=spec["deadline"])).isoformat(), detail=spec["detail"], external_ref=ref)
        if spec.get("then"):
            tasks_store.set_status(task["task_id"], spec["then"], spec["assignee"])
        made += 1
    return made


def not_demo(conn, table: str) -> int:
    return int(conn.execute(
        f"SELECT COUNT(*) FROM {table} WHERE external_ref IS NULL OR external_ref NOT LIKE ?", (MARK + "%",)).fetchone()[0])


def demo(conn, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE external_ref LIKE ?", (MARK + "%",)).fetchone()[0])


def clear_old_pins(conn) -> int:
    """Empty the PIN columns of a database made before PIN sign-in was
    removed. Nothing reads them; this is so no hash is left lying there.
    Returns how many accounts held one. A newer database has no such columns."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(accounts)")}
    if not {"pin_hash", "pin_salt"} <= columns:
        return 0
    held = conn.execute("SELECT COUNT(*) FROM accounts WHERE pin_hash IS NOT NULL OR pin_salt IS NOT NULL").fetchone()[0]
    conn.execute("UPDATE accounts SET pin_hash = NULL, pin_salt = NULL")
    conn.commit()
    return int(held)


def inside() -> int:
    manifest = load_manifest()
    check_tenant(manifest)
    # The feed marks every event this process writes as demo-seeded
    # (_shared/notify.py), so a seeded row can be told from a real one later.
    os.environ["JARVIS_DEMO_SEED"] = "1"
    sys.path.insert(0, str(REPO))
    from app import accounts, leads_store, tasks_store, threads  # noqa: PLC0415

    lead_db, task_db = leads_store._ensure(), tasks_store._ensure()
    before = {"leads": demo(lead_db, "leads"), "tasks": demo(task_db, "tasks")}
    stray = {"leads": not_demo(lead_db, "leads"), "tasks": not_demo(task_db, "tasks")}
    if (stray["leads"] or stray["tasks"]) and not (before["leads"] or before["tasks"]):
        raise Refused(f"this tenant already holds {stray['leads']} leads and {stray['tasks']} tasks that are not demo "
                      "rows: it is not a fresh demo tenant")
    if stray["leads"] or stray["tasks"]:
        say(f"{stray['leads']} leads and {stray['tasks']} tasks added since the first seed are left as they are")

    channels = seed_channels(threads)
    leads = seed_leads(leads_store)
    tasks = seed_tasks(tasks_store)
    say(f"added {channels['channels']} channels, {channels['messages']} messages, {leads} leads, {tasks} tasks")
    say(f"now {len(CHANNELS)} demo channels, {demo(lead_db, 'leads')} demo leads, {demo(task_db, 'tasks')} demo tasks")

    account = accounts.get(REVIEWER) or {}
    if not account or account.get("role") != REVIEWER_ROLE:
        accounts.add(REVIEWER, REVIEWER_ROLE)
        say(f"{REVIEWER} has an account (role {REVIEWER_ROLE})")
    if accounts.normalize_email((accounts.get(REVIEWER) or {}).get("email")) != REVIEWER_ADDRESS:
        accounts.set_email(REVIEWER, REVIEWER_ADDRESS)
        say(f"{REVIEWER}'s sign-in address is now {REVIEWER_ADDRESS}")
    if (accounts.get(REVIEWER) or {}).get("disabled"):
        accounts.set_disabled(REVIEWER, False)
        say(f"{REVIEWER}'s sign-in was off and is on again")
    account = accounts.get(REVIEWER) or {}
    if account.get("disabled") or accounts.normalize_email(account.get("email")) != REVIEWER_ADDRESS \
            or account.get("role") != REVIEWER_ROLE:
        raise Refused("the reviewer's account is not what this script set")
    say(f"{REVIEWER} signs in with Google as {REVIEWER_ADDRESS}. The password is not here: "
        "it goes in App Store Connect's sign-in fields")
    emptied = clear_old_pins(accounts._ensure())
    if emptied:
        say(f"emptied {emptied} PIN hashes left from before PIN sign-in was removed")
    for feature in REVIEWER_FEATURES_OFF:
        accounts.set_feature(REVIEWER, feature, False, by="demo-seed")
    off = sorted(f for f, on in accounts.features(REVIEWER).items() if not on)
    say(f"{REVIEWER} features off: {', '.join(off)}")
    if set(off) != set(REVIEWER_FEATURES_OFF):
        raise Refused("the reviewer's features are not what this script set")
    return 0


# ── the half a person runs, as root ──────────────────────────────────────────

def tenant_env(slug: str) -> Dict[str, str]:
    """The paths the tenant's app service runs with (scripts/templates/
    app.service and app.isolation.conf), and nothing secret."""
    opt = f"/opt/{slug}"
    hermes, private, skills = f"{opt}/hermes", f"{opt}/app-private", f"{opt}/skills/openclaw-imports"
    return {
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "HOME": private,
        "HERMES_HOME": hermes,
        "APP_TENANT_SLUG": slug,
        "JARVIS_SKILLS_ROOT": skills,
        "JARVIS_IDENTITY_CONFIG": f"{skills}/_shared/identity.json",
        "JARVIS_RUNTIME_CONFIG": f"{skills}/_shared/runtime.json",
        "JARVIS_TEAM_FILE": f"{hermes}/state/team.json",
        "JARVIS_ACTIVITY_FEED": f"{hermes}/state/activity_feed.jsonl",
        "JARVIS_TASKS_DB": f"{hermes}/state/jarvis_tasks.db",
        "JARVIS_LEADS_DB": f"{hermes}/state/jarvis_leads.db",
        "JARVIS_ACCOUNTS_DB": f"{private}/jarvis_accounts.db",
        "JARVIS_THREADS_DB": f"{private}/jarvis_threads.db",
        "JARVIS_LEADS_SOURCE": "store",
        "JARVIS_TASKS_SOURCE": "store",
    }


def outside(args) -> int:
    manifest = load_manifest()
    slug = manifest["slug"]
    if os.geteuid() != 0:
        raise Refused("run this as root (sudo): it switches to the tenant's app user")
    script = Path(f"/opt/{slug}/jarvis-app/scripts/{Path(__file__).name}")
    if not script.is_file():
        raise Refused(f"{script} is missing: stamp the tenant from a commit that has this script (app_origin_sha)")
    python = Path(args.python)
    if not python.is_file():
        raise Refused(f"{python} is missing")
    cmd = ["/usr/sbin/runuser", "-u", f"jarvis-{slug}", "--", "env", "-i",
           *[f"{k}={v}" for k, v in tenant_env(slug).items()],
           # The service's umask: what this makes stays readable by the tenant's group.
           "sh", "-c", 'umask 0007 && exec "$@"', "seed", str(python), str(script), "--inside"]
    done = subprocess.run(cmd, cwd=f"/opt/{slug}/jarvis-app", capture_output=True, text=True)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    if done.returncode != 0:
        print(f"seed: FAILED (exit {done.returncode})", file=sys.stderr)
        return done.returncode
    drop_old_pin_file(Path(args.old_pin_file or ONBOARDING / f"{slug}-reviewer-pin.txt"))
    return 0


def drop_old_pin_file(path: Path) -> bool:
    """Remove the PIN file an earlier seed wrote for a person to read. True
    when there was one."""
    if not path.is_file():
        return False
    path.unlink()
    say(f"removed {path}: it held a PIN from before PIN sign-in was removed")
    return True


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--inside", action="store_true", help="run as the tenant's app user (the root half does this)")
    ap.add_argument("--old-pin-file", help="the PIN file an earlier seed wrote, removed if it is still there "
                                           f"(default {ONBOARDING}/<slug>-reviewer-pin.txt)")
    ap.add_argument("--python", default=str(PLATFORM_PYTHON), help="the interpreter the tenant's app runs on")
    args = ap.parse_args(argv)
    try:
        return inside() if args.inside else outside(args)
    except Refused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
