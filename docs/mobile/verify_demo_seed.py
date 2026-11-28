#!/usr/bin/env python3
"""The App Review demo tenant: docs/tenants/appreview.yaml and scripts/seed_demo_tenant.py.

Builds a throwaway tenant in a temp directory and runs the seed's --inside
half against it in child processes, then reads the SQLite files and the feed
to see what changed. Never a provisioned tenant, never a network call.

Two ways to build the tenant's shared skills modules:

    (default)        the lead-tracker stubs for identity, notify and
                     tenant_config (docs/leads/verify_lead_tracker.py), with
                     an identity file made from the manifest's people
    --skills DIR     a real skills checkout (openclaw-imports). identity.json
                     and runtime.json are then written by the provisioner's
                     own render_skill_config and provision_client.py, and the
                     seed runs against the real identity.py and notify.py.
                     Also checks the feed's demo-seeded marker and the team
                     file, which the stubs do not have. A checkout older than
                     the team file (the commit the manifest pins is one) has
                     to show the app counted what it could not export.

What it checks:

  manifest   app_origin_sha is a commit this repository has, with this seed
             and these people in it;
             the provisioner's own rules accept it (slug, models, sign-in
             lines, posture); writes are blocked; the units get Apple's
             audience only if the manifest turns Sign in with Apple on; every
             address is reserved and ends in .invalid; its ports are nobody
             else's, the front door's included
  first run  0 -> 3 channels, 8 leads, 8 tasks, a short Ask exchange; one PIN
             line; the PIN signs the reviewer in as a member; nobody else got
             a login; the reviewer's iMessage, browser and send are off; the
             reviewer sees the channels, their leads and their tasks
  the phone  the real app, asked the way the iPhone app asks: PIN is
             offered (and Apple when the manifest turns it on), the PIN signs
             in through /api/app/login, and the
             reviewer's token gets the channels, leads, tasks and activity;
             pairing a Mac, deleting the team and managing the team answer
             403; a wrong PIN is refused
  again      nothing is added twice and no PIN is shown
  --new-pin  the old PIN stops working and the new one works
  closure    after the reviewer turns their sign-in off, the next run mints
             a PIN and signs them in again
  later rows a lead the reviewer added is left alone
  refusals   another tenant's slug, a real-looking address, an extra person,
             writes on, a tenant that already has real rows, a database path
             that does not exist: each exits 2 and changes nothing
  root half  the PIN is taken out of what is printed; the paths it hands the
             app user are the ones the service templates set
  the data   reserved addresses, 555-01xx numbers, nothing copied from a
             real tenant's names, and no word the tenant's start-up check
             refuses (its own patterns, read from scripts/templates/
             preflight.sh). The check itself is run on a stamped tenant by
             docs/mobile/verify_demo_preflight.py.

Canaries, each of which must turn checks red:

    --canary-address   every address counts as a reserved one
    --canary-guard     the tenant check is skipped
    --canary-twice     the seed does not see its own earlier leads

    LT_PYTHONPATH=/path/to/site-packages python3 docs/mobile/verify_demo_seed.py [--skills DIR]
"""
import importlib.util
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
APP_ROOT = HERE.parent.parent
SEED = APP_ROOT / "scripts" / "seed_demo_tenant.py"
MANIFEST = APP_ROOT / "docs" / "tenants" / "appreview.yaml"

_extra = os.environ.get("LT_PYTHONPATH", "")
for _p in filter(None, [*_extra.split(os.pathsep), str(APP_ROOT)]):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import yaml  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vlt = _load("vlt", APP_ROOT / "docs" / "leads" / "verify_lead_tracker.py")
seed = _load("seed_demo_tenant", SEED)

PASS = FAIL = 0
PIN = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}$")
CANARY = next((a[len("--canary-"):] for a in sys.argv if a.startswith("--canary-")), "")
SKILLS = sys.argv[sys.argv.index("--skills") + 1] if "--skills" in sys.argv else ""

# The lead-tracker identity stub answers roster() with a list of rows. The
# real identity.py answers {person_key: first email} for everyone who has
# one, which is what tasks_store looks a person up in.
STUB_FIXES = {"identity.py": """
def roster():
    out = {k: (p.get("email") or [None])[0] for k, p in _people().items()}
    return {k: v for k, v in out.items() if v}
"""}

# Runs the seed with one thing broken, to prove the checks can fail.
CANARY_PATCH = {
    "address": "mod.reserved = lambda address: True",
    "guard": "mod.check_tenant = lambda manifest: None",
    "twice": "import app.leads_store as ls; ls.get_by_external = lambda ref: None",
}
RUNNER = """
import importlib.util, sys
sys.path.insert(0, {root!r})
spec = importlib.util.spec_from_file_location("seed_demo_tenant", {seed!r})
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
{patch}
sys.exit(mod.main(sys.argv[1:]))
"""


# The reviewer's phone, against the real app (FastAPI TestClient).
PHONE = r"""
import json, os
from fastapi.testclient import TestClient
from app import main
c = TestClient(main.app)
out = {"methods": c.get("/api/auth/methods").json()}
bad = c.post("/api/app/login", json={"person_key": "reviewer", "pin": "aaaa-bbbb-cccc", "device_name": "iPhone", "platform": "ios"})
out["wrong_pin"] = bad.status_code
r = c.post("/api/app/login", json={"person_key": "reviewer", "pin": os.environ["TRY_PIN"], "device_name": "iPhone", "platform": "ios"})
out["login"] = r.status_code
h = {"Authorization": "Bearer " + r.json().get("access_token", "")}
out["no_token"] = c.get("/api/leads").status_code
sess = c.get("/api/session", headers=h).json()
out["session"] = {k: sess.get(k) for k in ("person_key", "role", "display_name", "features")}
threads = c.get("/api/threads", headers=h).json()
threads = threads.get("threads", threads) if isinstance(threads, dict) else threads
out["threads"] = sorted((t["name"], bool(t.get("is_direct"))) for t in threads)
general = next(t["thread_id"] for t in threads if t["name"] == "general")
hist = c.get("/api/chat/history", params={"thread_id": general}, headers=h)
out["general"] = [hist.status_code, len(hist.json().get("messages") or [])]
leads = c.get("/api/leads", headers=h)
out["leads"] = [leads.status_code, sorted(l["name"] for l in leads.json().get("leads") or [])]
tasks = c.get("/api/tasks", headers=h)
out["tasks"] = [tasks.status_code, len(tasks.json().get("tasks") or [])]
feed = c.get("/api/feed", headers=h)
out["feed"] = [feed.status_code, sorted({e.get("kind") for e in feed.json().get("events") or []})]
out["apple_link"] = c.get("/api/apple/link", headers=h).json()
out["imessage"] = c.post("/api/imessage/pair", headers=h).status_code
out["mac_app"] = c.get("/api/imessage/mac-app", headers=h).status_code
out["team_delete"] = c.post("/api/account/tenant-deletion/challenge", headers=h).status_code
out["team"] = c.patch("/api/team/sam", headers=h, json={"disabled": True}).status_code
print("RESULT " + json.dumps(out))
"""


def ck(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{('  ' + str(extra)) if extra and not cond else ''}")


class Box:
    """One throwaway tenant."""

    def __init__(self, root: pathlib.Path, manifest: dict, people=None, slug=None):
        self.root, self.manifest = root, manifest
        root.mkdir(parents=True)
        (root / "hermes" / "state").mkdir(parents=True)
        slug = slug or manifest["slug"]
        self.identity = root / "identity.json"
        if SKILLS and people is None and slug == manifest["slug"]:
            self.skills = self._real_skills()
            self.identity = self.skills / "_shared" / "identity.json"
            runtime = self.skills / "_shared" / "runtime.json"
        else:
            self.skills = root / "skills"
            (self.skills / "_shared").mkdir(parents=True)
            for name, src in vlt.SHARED.items():
                (self.skills / "_shared" / name).write_text(src + STUB_FIXES.get(name, ""))
            self.identity.write_text(json.dumps({"client": slug, "people": people or manifest["people"]}))
            runtime = root / "runtime.json"
            runtime.write_text(json.dumps({"client": {"timezone": manifest["timezone"], "slug": slug},
                                           "skills": {"leads": {"source": "store"}}, "app": {}}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_", "LT_"))}
        env.update({
            "PYTHONPATH": os.pathsep.join(x for x in (_extra, str(APP_ROOT)) if x), "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(root), "HERMES_HOME": str(root / "hermes"), "JARVIS_SKILLS_ROOT": str(self.skills),
            "APP_TENANT_SLUG": slug, "JARVIS_IDENTITY_CONFIG": str(self.identity), "LT_IDENTITY": str(self.identity),
            "JARVIS_RUNTIME_CONFIG": str(runtime), "LT_RUNTIME": str(runtime),
            "JARVIS_TEAM_FILE": str(root / "hermes" / "state" / "team.json"),
            "JARVIS_ACTIVITY_FEED": str(root / "hermes" / "state" / "activity_feed.jsonl"),
            "JARVIS_TASKS_DB": str(root / "hermes" / "state" / "jarvis_tasks.db"),
            "JARVIS_LEADS_DB": str(root / "hermes" / "state" / "jarvis_leads.db"),
            "JARVIS_ACCOUNTS_DB": str(root / "jarvis_accounts.db"),
            "JARVIS_THREADS_DB": str(root / "jarvis_threads.db"),
            "JARVIS_LEADS_SOURCE": "store", "JARVIS_TASKS_SOURCE": "store",
        })
        self.env = env
        # What the tenant's app does when it starts: make its stores.
        self.py("from app import accounts, leads_store, tasks_store, threads\n"
                "for m in (accounts, leads_store, tasks_store, threads): m._ensure()")

    def _real_skills(self) -> pathlib.Path:
        from scripts import provision_tenant as pt  # noqa: PLC0415

        skills = self.root / "skills" / "openclaw-imports"
        shutil.copytree(SKILLS, skills, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        pt.venv_python = lambda manifest: pathlib.Path(sys.executable)
        pt.log = lambda *a, **k: None
        loadout = pt.load_loadout(skills, self.manifest.get("skill_loadout") or "base")
        shipped = pt.prune_to_loadout(skills, loadout, self.manifest.get("skill_loadout_optional") or [])
        self.shipped = shipped
        out, sys.stdout = sys.stdout, open(os.devnull, "w")
        try:
            # self.root stands where /opt/<slug> is on a host.
            pt.render_skill_config(self.manifest, pt.posture_rules(self.manifest), self.root, skills, shipped,
                                   loadout, self.root / "hermes")
        finally:
            sys.stdout.close()
            sys.stdout = out
        return skills

    def py(self, code: str, **env):
        p = subprocess.run([sys.executable, "-c", code], env={**self.env, **env}, cwd=str(APP_ROOT),
                           capture_output=True, text=True, timeout=300)
        if p.returncode != 0:
            raise RuntimeError(p.stderr[-3000:])
        return p.stdout

    def seed(self, *args, canary: bool = True, **env):
        patch = CANARY_PATCH.get(CANARY, "") if canary else ""
        code = RUNNER.format(root=str(APP_ROOT), seed=str(SEED), patch=patch)
        full = {**self.env, **env}
        for name in [k for k, v in env.items() if v is None]:
            full.pop(name)
        p = subprocess.run([sys.executable, "-c", code, "--inside", *args], env=full, cwd=str(APP_ROOT),
                           capture_output=True, text=True, timeout=300)
        found = seed.PIN_LINE.search(p.stdout)
        return p.returncode, p.stdout, p.stderr, (found.group(1) if found else None)

    def phone(self, pin: str) -> dict:
        from scripts import provision_tenant as pt  # noqa: PLC0415

        state = self.root / "hermes" / "state"
        # Apple's settings are the ones the manifest would put on the unit.
        apple = dict(line[len("Environment="):].split("=", 1)
                     for line in pt.signin_lines(self.manifest).splitlines() if "=APP_APPLE_" in line)
        out = self.py(PHONE, TRY_PIN=pin, APP_SESSION_SECRET="verify-demo-session-secret",
                      APP_PASSPHRASE="verify-demo-operator-pass", APP_COOKIE_SECURE="0",
                      APP_LOGIN_MAX_FAILURES="1000", **apple,
                      JARVIS_SWITCH_SENTINEL="off", JARVIS_PLATFORM_SQLITE=str(state / "platform.sqlite"),
                      JARVIS_ATTACHMENTS_DIR=str(self.root / "attachments"),
                      JARVIS_TRANSCRIBE_SPOOL=str(self.root / "spool"))
        line = [ln for ln in out.splitlines() if ln.startswith("RESULT ")]
        return json.loads(line[-1][7:]) if line else {}

    def sql(self, which: str, query: str, *args):
        path = self.env[f"JARVIS_{which}_DB"]
        if not pathlib.Path(path).is_file():
            return []
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute(query, args).fetchall()
        finally:
            conn.close()

    def one(self, which: str, query: str, *args):
        rows = self.sql(which, query, *args)
        return rows[0][0] if rows else None

    def ledger(self) -> dict:
        feed = pathlib.Path(self.env["JARVIS_ACTIVITY_FEED"])
        return {
            "leads": self.one("LEADS", "SELECT COUNT(*) FROM leads"),
            "tasks": self.one("TASKS", "SELECT COUNT(*) FROM tasks"),
            "channels": self.one("THREADS", "SELECT COUNT(*) FROM threads WHERE direct_for IS NULL"),
            "messages": self.one("THREADS", "SELECT COUNT(*) FROM messages"),
            "accounts": self.one("ACCOUNTS", "SELECT COUNT(*) FROM accounts"),
            "pins": self.one("ACCOUNTS", "SELECT COUNT(*) FROM accounts WHERE pin_hash IS NOT NULL"),
            "feed": len(feed.read_text().splitlines()) if feed.exists() else 0,
        }

    def signs_in(self, pin: str):
        out = self.py("import json, os\nfrom app import accounts\n"
                      "a = accounts.verify('reviewer', os.environ['TRY_PIN'])\n"
                      "print(json.dumps({'ok': bool(a), 'role': (a or {}).get('role')}))", TRY_PIN=pin)
        return json.loads(out.strip().splitlines()[-1])


def manifest_checks(manifest: dict) -> None:
    print("\nmanifest")
    from scripts import provision_tenant as pt  # noqa: PLC0415

    pt.log = lambda *a, **k: None
    try:
        pt.check_slug(manifest["slug"])
        pt.check_models(manifest)
        pt.switch_states(manifest)
        lines = pt.signin_lines(manifest).splitlines()
        posture = pt.posture_rules(manifest)
        ok = True
    except SystemExit as exc:
        ok, lines, posture = False, [], {"error": str(exc)}
    ck("the provisioner's rules accept the manifest", ok, posture)
    ck("its sign-in lines carry the slug", "Environment=APP_TENANT_SLUG=appreview" in lines, lines)
    block = manifest.get("apple_signin") or {}
    want = ["Environment=APP_APPLE_AUDIENCES=" + ",".join(block["bundle_ids"])] if block else []
    ck(f"the units get Apple's audience only if the manifest turns Sign in with Apple on (it is {'on' if block else 'off'})",
       [line for line in lines if "APP_APPLE_AUDIENCES" in line] == want
       and (not block or block["bundle_ids"] == ["com.34dev.jarvis"]) and ok, lines)
    ck("sign-in is by PIN (not Google-only)", "Environment=APP_SIGNIN=google" not in lines and ok)
    ck("and by PIN only: Google is off and operator access is kept to the host "
       "(docs/mobile/verify_demo_signin.py asks the stamped tenant)",
       manifest.get("google") is False and manifest.get("operator_access") == "host"
       and "Environment=APP_GOOGLE=off" in lines and "Environment=APP_OPERATOR_ACCESS=host" in lines, lines)
    ck("no Apple key or key path is in the manifest", not any("APP_APPLE_KEY" in line for line in lines) and ok)
    ck("writes are blocked and never armed",
       manifest["writes_posture"] == "blocked" and posture.get("writes_armed") is False
       and posture.get("app_writes_armed") is False and "live_writes" not in manifest, posture)
    ck("the phone can reach it: an https origin", str(manifest["public_origin"]).startswith("https://"))
    addresses = [a for p in manifest["people"].values() for a in p.get("email") or []] + [manifest["assistant_address"]]
    ck("every address in the manifest is reserved and ends in .invalid (never delivered, and not a test stamp's .example)",
       len(addresses) >= 5 and all(seed.reserved(a) and a.endswith(".invalid") for a in addresses)
       and all(d.endswith(".invalid") for d in manifest["boundary_domains"]), addresses)
    ck("a real address is not counted as reserved (the check can fail)",
       not seed.reserved("someone@gmail.com") and not seed.reserved("a@notexample.com")
       and not seed.reserved("a@example.com.evil.io") and seed.reserved("a@sub.example.com"))
    # The tenant's app tree is cloned at app_origin_sha, and the seed that
    # runs is that clone's, reading that clone's copy of this manifest.
    pin = str(manifest.get("app_origin_sha") or "")

    def pinned(path):
        got = subprocess.run(["git", "-C", str(APP_ROOT), "show", f"{pin}:{path}"], capture_output=True, text=True)
        return got.stdout if got.returncode == 0 else None

    then_seed, then = pinned("scripts/seed_demo_tenant.py"), yaml.safe_load(pinned("docs/tenants/appreview.yaml") or "{}")
    ck("app_origin_sha is a full commit id, and this repository has that commit (a shallow clone cannot tell)",
       bool(re.fullmatch(r"[0-9a-f]{40}", pin)) and then_seed is not None, pin)
    ck("the seed at that commit is the seed here", then_seed == SEED.read_text())
    ck("the manifest at that commit has this slug, these people and this address, which that seed reads",
       all(then.get(k) == manifest[k] for k in ("slug", "people", "assistant_address", "public_origin", "boundary_domains")))
    ck("that commit has the server side of Sign in with Apple", pinned("app/apple_signin.py") is not None)
    # What the units set is only as good as the code that reads it: the app
    # tree is the pinned commit's, the unit files are this checkout's.
    # (The bare name APP_GOOGLE would not do: APP_GOOGLE_TOKEN_KEY has it.)
    READS_SIGNIN = ('get("APP_GOOGLE")', 'get("APP_OPERATOR_ACCESS")')
    first = subprocess.run(["git", "-C", str(APP_ROOT), "show", "443efd549671b74985670e9297c127bd11039bae:app/config.py"],
                           capture_output=True, text=True).stdout
    ck("the app at that commit reads the two sign-in settings this manifest sets (PIN only)",
       all(name in (pinned("app/config.py") or "") for name in READS_SIGNIN)
       and then.get("google") is False and then.get("operator_access") == "host")
    ck("the app at that commit deletes a team on the two-user layout (it reads JARVIS_TENANT_HOME)",
       "JARVIS_TENANT_HOME" in (pinned("app/tenant_delete.py") or "")
       and "JARVIS_TENANT_HOME" in (APP_ROOT / "scripts" / "templates" / "app.service").read_text())
    ck("the web bundle at that commit is the one built from this checkout's sign-in screen",
       pinned("static/index.html") == (APP_ROOT / "static" / "index.html").read_text())
    ck("the first pin (443efd5) fails the same reading: it has neither setting",
       not any(name in first for name in READS_SIGNIN) and "APP_GOOGLE_TOKEN_KEY" in first)
    roles = {k: p.get("roles") for k, p in manifest["people"].items()}
    ck("one owner, and the reviewer is neither owner nor admin",
       [k for k, r in roles.items() if "owner" in r] == ["owner"]
       and not {"owner", "admin"} & set(roles["reviewer"]), roles)
    ports = [manifest["ports"][k] for k in ("app", "gateway", "hooks")]
    taken = []
    for other in MANIFEST.parent.glob("*.yaml"):
        if other != MANIFEST:
            taken += list((yaml.safe_load(other.read_text()).get("ports") or {}).values())
    # Not in any manifest: the front door every <slug>.yamin.io goes through,
    # and live's and testco's apps and gateways (AGENTS.md).
    front = re.findall(r"^Environment=FRONT_PORT=(\d+)$",
                       (APP_ROOT / "scripts" / "templates" / "jarvis-front.service").read_text(), re.M)
    taken += [int(p) for p in front] + [8700, 8710, 8642, 8652]
    ck("its ports are no other manifest's, nor the front door's, live's or testco's",
       not set(ports) & set(taken) and len(taken) > 10, sorted(set(ports) & set(taken)))
    ck("that list has the front door's port, which the first draft of this manifest took", front == ["8790"], front)
    ck("the gateway address and the webhook port follow the ports",
       manifest["gateway"]["base_url"] == f"http://127.0.0.1:{manifest['ports']['gateway']}"
       and manifest["gmail_push_trigger"]["webhook_port"] == manifest["ports"]["hooks"])


def data_checks(manifest: dict) -> None:
    print("\nthe data")
    ck("lead addresses are reserved, and end in .invalid",
       len(seed.LEADS) == 8 and all(seed.reserved(lead["email"]) and lead["email"].endswith(".invalid")
                                    for lead in seed.LEADS))
    ck("lead phone numbers are in the range reserved for fiction (555-0100 to 555-0199)",
       all(re.fullmatch(r"\d{3}-555-01\d\d", lead["phone"]) for lead in seed.LEADS))
    people = set(manifest["people"]) - {"assistant"}
    used = {lead["owner_person"] for lead in seed.LEADS} | {t["by"] for t in seed.TASKS} \
        | {t["assignee"] for t in seed.TASKS} | {m for c in seed.CHANNELS for m in c["members"]} \
        | {m[2] for c in seed.CHANNELS for m in c["messages"]}
    ck("every person the data names is in the manifest", used <= people and "reviewer" in used, used - people)
    text = SEED.read_text() + MANIFEST.read_text()
    real = [w for w in ("spencer", "dev34", "tega", "martin", "eddie", "blake", "gmail.com", "testco") if w in text.lower()]
    ck("neither file names a real tenant, person or mailbox", real == [], real)
    ck("that scan can find a word that is there", "maple" in text.lower() and "placeholder" in text.lower())

    # What a blocked tenant's start-up check greps its config for, read from
    # the template the check is stamped from.
    prior, leftover = startup_patterns()

    def hits(strings):
        return sorted({s for s in strings if prior.search(s.lower()) or leftover.search(s)})

    # apple_signin reaches a unit's environment only, never a file the check
    # reads (verify_demo_preflight.py stamps a tenant with it on to show that).
    values = strings_in({k: v for k, v in manifest.items() if k != "apple_signin"})
    rows = strings_in([seed.CHANNELS, seed.DIRECT, seed.LEADS, seed.TASKS, seed.MARK])
    ck("no key or value in the manifest is something the start-up check refuses",
       len(values) > 150 and hits(values) == [], hits(values))
    ck("no string in the seed's rows is either", len(rows) > 150 and hits(rows) == [], hits(rows))
    ck("and no row says 'example', 'fixture' or 'testco' at all",
       not [s for s in rows if re.search("example|fixture|testco", s, re.I)])
    planted = ["morgan@maplestreet.example", "copied from Testco", "FIXTURE-0001", "someone@34dev.com"]
    ck("that scan refuses the first draft's address, a test stamp's words and a prior tenant's name",
       hits(planted) == sorted(planted) and hits(["morgan@maplestreet.invalid", "an example, for instance"]) == [],
       hits(planted))


def startup_patterns():
    text = (APP_ROOT / "scripts" / "templates" / "preflight.sh").read_text()
    prior = re.search(r"^FORBIDDEN='([^']+)'$", text, re.M).group(1)
    leftover = re.search(r"^\s*PROD_FORBID='([^']+)'$", text, re.M).group(1)
    # The check lowercases a file before the first and greps -i for the second.
    return re.compile(prior), re.compile(leftover, re.I)


def strings_in(value) -> list:
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in strings_in(k) + strings_in(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in strings_in(v)]
    return [str(value)] if value is not None else []


def root_half_checks(manifest: dict) -> None:
    print("\nroot half")
    shown, pin = seed.take_pin("seed: minted\nREVIEWER_PIN=abcd-efgh-jkmn\nseed: done\n")
    ck("the PIN is taken out of what is printed", pin == "abcd-efgh-jkmn" and "abcd-efgh-jkmn" not in shown
       and "seed: done" in shown, shown)
    ck("output with no PIN is passed through", seed.take_pin("seed: nothing\n") == ("seed: nothing\n", None))
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "onboarding" / "pin.txt"
        seed.write_secret(path, "PIN: x\n")
        ck("the PIN file is readable by its owner only",
           oct(path.stat().st_mode & 0o777) == "0o600" and oct(path.parent.stat().st_mode & 0o777) == "0o700")
    slug = manifest["slug"]
    subs = {"OPT": f"/opt/{slug}", "JARVIS_APP": f"/opt/{slug}/jarvis-app", "HERMES_HOME": f"/opt/{slug}/hermes",
            "SKILLS": f"/opt/{slug}/skills/openclaw-imports", "APP_PRIVATE": f"/opt/{slug}/app-private"}
    unit = {}
    for name in ("app.service", "app.isolation.conf"):  # the drop-in wins, as systemd reads them
        for line in (APP_ROOT / "scripts" / "templates" / name).read_text().splitlines():
            if line.startswith("Environment=") and "=" in line[12:]:
                key, _, value = line[12:].partition("=")
                unit[key] = re.sub(r"\{\{(\w+)\}\}", lambda m: subs.get(m.group(1), m.group(0)), value)
    env = seed.tenant_env(slug)
    paths = [k for k in env if k.startswith(("JARVIS_", "HERMES_")) or k == "HOME"]
    wrong = {k: (env[k], unit.get(k)) for k in paths if env[k] != unit.get(k)}
    ck("the paths handed to the app user are the service templates' paths", len(paths) >= 12 and not wrong, wrong)
    ck("nothing secret is handed over", not any(re.search(r"SECRET|PASSPHRASE|KEY|TOKEN", k) for k in env))


def main() -> int:
    manifest = yaml.safe_load(MANIFEST.read_text())
    print(f"mode: {'real skills at ' + SKILLS if SKILLS else 'stub skills modules'}"
          f"{'; CANARY ' + CANARY if CANARY else ''}")
    manifest_checks(manifest)
    data_checks(manifest)
    root_half_checks(manifest)

    with tempfile.TemporaryDirectory(prefix="verify-demo-seed-") as tmp:
        tmp = pathlib.Path(tmp)
        box = Box(tmp / "demo", manifest)

        print("\nfirst run")
        before = box.ledger()
        rc, out, err, pin = box.seed()
        after = box.ledger()
        print(f"    ledger before {before}\n    ledger after  {after}")
        ck("it exits 0", rc == 0, err[-600:])
        ck("the stores were empty before", before == {**before, "leads": 0, "tasks": 0, "channels": 0, "messages": 0,
                                                     "accounts": 0, "pins": 0}, before)
        ck("leads 0 -> 8, tasks 0 -> 8, channels 0 -> 3",
           (after["leads"], after["tasks"], after["channels"]) == (8, 8, 3), after)
        ck("messages 0 -> 13 (11 in channels, 2 in the reviewer's Ask)", after["messages"] == 13, after["messages"])
        ck("the feed gained an event for every lead and task", after["feed"] - before["feed"] >= 16,
           after["feed"] - before["feed"])
        ck("one PIN line, in the shape the app issues", bool(pin and PIN.fullmatch(pin)) and out.count("REVIEWER_PIN=") == 1)
        ck("exactly one account and one PIN exist: the reviewer's",
           box.sql("ACCOUNTS", "SELECT person_key, role, disabled FROM accounts WHERE pin_hash IS NOT NULL")
           == [("reviewer", "member", 0)] and after["accounts"] == 1)
        good = box.signs_in(pin or "none")
        ck("the PIN signs the reviewer in, as a member", good == {"ok": True, "role": "member"}, good)
        ck("a wrong PIN does not", box.signs_in("aaaa-bbbb-cccc") == {"ok": False, "role": None})
        files = [p for p in box.root.rglob("*") if p.is_file()]
        leaked = [str(p) for p in files if pin and pin.encode() in p.read_bytes()]
        ck("the PIN is in no file (the database keeps a hash)", leaked == [] and len(files) > 5, leaked)
        ck("the reviewer's iMessage, browser and send are off, and nothing else",
           sorted(box.sql("ACCOUNTS", "SELECT feature, enabled FROM person_features WHERE person_key='reviewer'"))
           == [("browser", 0), ("imessage", 0), ("send", 0)])
        seen = [r[0] for r in box.sql("THREADS", "SELECT t.name FROM threads t JOIN thread_members m USING (thread_id) "
                                                 "WHERE m.person_key='reviewer' ORDER BY t.name")]
        ck("the reviewer is in all three channels", seen == ["deal-12-sample-lane", "general", "listings"], seen)
        ck("the channels sit in the Team and Deals sections",
           sorted(box.sql("THREADS", "SELECT t.name, c.name FROM threads t JOIN channel_categories c USING (category_id)"))
           == [("deal-12-sample-lane", "Deals"), ("general", "Team"), ("listings", "Team")])
        ck("channel messages are written by team members, in the past",
           box.one("THREADS", "SELECT COUNT(*) FROM messages WHERE role='user' AND author IN "
                              "('owner','riley','sam','reviewer') AND ts < strftime('%Y-%m-%dT%H:%M:%S','now')") == 12)
        ck("the reviewer owns 5 leads and is assigned 6 tasks",
           (box.one("LEADS", "SELECT COUNT(*) FROM leads WHERE owner_person='reviewer'"),
            box.one("TASKS", "SELECT COUNT(*) FROM tasks WHERE assignee='reviewer'")) == (5, 6))
        ck("tasks are open, in progress and done",
           sorted(box.sql("TASKS", "SELECT status, COUNT(*) FROM tasks GROUP BY status"))
           == [("done", 1), ("in_progress", 1), ("open", 6)])
        ck("every lead and task carries the demo mark",
           box.one("LEADS", "SELECT COUNT(*) FROM leads WHERE external_ref LIKE 'demo:lead:%' AND source='Demo'") == 8
           and box.one("TASKS", "SELECT COUNT(*) FROM tasks WHERE external_ref LIKE 'demo:task:%'") == 8)
        ck("each lead has its first timeline entry", box.one("LEADS", "SELECT COUNT(*) FROM lead_touches") == 8)
        if SKILLS:
            feed = [json.loads(line) for line in pathlib.Path(box.env["JARVIS_ACTIVITY_FEED"]).read_text().splitlines()]
            ck("real notify: every feed event is marked demo-seeded and is this tenant's",
               len(feed) >= 16 and all("demo-seeded" in (e.get("detail") or "") for e in feed)
               and {e.get("tenant") for e in feed} == {"appreview"}, feed[:1])
            team_file = pathlib.Path(box.env["JARVIS_TEAM_FILE"])
            if "JARVIS_TEAM_FILE" in (pathlib.Path(SKILLS) / "_shared" / "identity.py").read_text():
                team = json.loads(team_file.read_text())
                ck("real identity: the team file switches the reviewer's three features off",
                   sorted(team.get("features_off", {}).get("reviewer", [])) == ["browser", "imessage", "send"], team)
            else:
                stale = box.one("THREADS", "SELECT value FROM counters WHERE name = 'team_feature_file_stale'")
                ck("these skills predate the team file: none is written, and the app counted the three switches "
                   "it could not export (the app itself still enforces them, below)",
                   not team_file.exists() and stale == 3, (team_file.exists(), stale))

        print("\nthe phone")
        try:
            got = box.phone(pin or "none")
        except RuntimeError as exc:
            got = {"error": str(exc)[-1500:]}
        print("    " + json.dumps(got)[:900])
        apple_on = bool(manifest.get("apple_signin"))
        ck(f"the sign-in screen is offered PIN, no Google (no client here), and Apple as the manifest says "
           f"({'on' if apple_on else 'off'})",
           got.get("methods") == {"pin": True, "passphrase": True, "google": False, "apple": apple_on},
           got.get("methods"))
        ck("a wrong PIN is refused and the right one signs the phone in",
           got.get("wrong_pin") == 401 and got.get("login") == 200, (got.get("wrong_pin"), got.get("login")))
        ck("without a token the leads are refused", got.get("no_token") == 401, got.get("no_token"))
        sess = got.get("session") or {}
        ck("the session is the reviewer, a member, by name",
           (sess.get("person_key"), sess.get("role"), sess.get("display_name")) == ("reviewer", "member", "Alex"), sess)
        ck("the session tells the phone to hide iMessage and website logins",
           sess.get("features") == {"ask": True, "leads": True, "tasks": True, "send": False, "browser": False,
                                    "imessage": False}, sess.get("features"))
        ck("the home list has the three channels and the reviewer's own Ask line",
           sorted(n for n, direct in got.get("threads") or [] if not direct)
           == ["deal-12-sample-lane", "general", "listings"]
           and sum(1 for n, direct in got.get("threads") or [] if direct) == 1, got.get("threads"))
        ck("#general opens with its five messages", got.get("general") == [200, 5], got.get("general"))
        leads = got.get("leads") or [0, []]
        ck("Leads answers with demo leads, the reviewer's five among them",
           leads[0] == 200 and {"Jordan Placeholder", "Casey Sample", "Taylor Testcase", "Morgan Mockingbird",
                                "Devon Dummy"} <= set(leads[1]), leads)
        ck("Tasks answers with the reviewer's six and the team's two",
           got.get("tasks") == [200, 8], got.get("tasks"))
        ck("Activity answers", (got.get("feed") or [0])[0] == 200, got.get("feed"))
        if SKILLS:
            ck("real notify: Activity shows the reviewer new leads and tasks",
               {"lead.created", "task.created"} <= set((got.get("feed") or [0, []])[1]), got.get("feed"))
        link = got.get("apple_link") or {}
        ck(f"Settings is told Sign in with Apple is {'on' if apple_on else 'off'}, and nothing is linked",
           link.get("enabled") is apple_on and link.get("linked") is False, link)
        ck("what the phone hides is also refused by the server: pairing a Mac, the Mac app, deleting the team, "
           "managing the team",
           (got.get("imessage"), got.get("mac_app"), got.get("team_delete"), got.get("team")) == (403, 403, 403, 403),
           (got.get("imessage"), got.get("mac_app"), got.get("team_delete"), got.get("team")))

        print("\nagain")
        rc, out, err, again = box.seed()
        twice = box.ledger()
        print(f"    ledger after  {twice}")
        ck("it exits 0 and shows no PIN", rc == 0 and again is None and "REVIEWER_PIN" not in out + err, err[-400:])
        ck("nothing was added twice", {k: twice[k] for k in ("leads", "tasks", "channels", "messages", "accounts")}
           == {k: after[k] for k in ("leads", "tasks", "channels", "messages", "accounts")}, twice)
        ck("the first PIN still works", box.signs_in(pin or "none")["ok"])

        print("\n--new-pin")
        rc, out, err, second = box.seed("--new-pin")
        ck("a different PIN is minted", rc == 0 and bool(second) and second != pin)
        ck("the old PIN stops working and the new one works",
           not box.signs_in(pin or "none")["ok"] and box.signs_in(second or "none")["ok"])

        print("\nclosure")
        box.py("from app import accounts\naccounts.request_deletion('reviewer', 'reviewer')")
        ck("after the reviewer turns their sign-in off, the PIN is dead",
           not box.signs_in(second or "none")["ok"]
           and box.sql("ACCOUNTS", "SELECT disabled, pin_hash FROM accounts WHERE person_key='reviewer'") == [(1, None)])
        rc, out, err, third = box.seed()
        ck("the next run mints a PIN without being asked, and it signs in",
           rc == 0 and bool(third) and box.signs_in(third or "none") == {"ok": True, "role": "member"}, err[-400:])

        print("\nlater rows")
        box.py("from app import leads_store\nleads_store.create('Added By The Reviewer', created_by='user', emit=False)")
        rc, out, err, _ = box.seed()
        ck("a lead the reviewer added is left alone, and said so",
           rc == 0 and box.one("LEADS", "SELECT COUNT(*) FROM leads") == 9
           and "1 leads and 0 tasks added since the first seed are left as they are" in out, out[-400:])

        print("\nrefusals")

        def refused(name, target, *, expect="", **env):
            was = target.ledger()
            rc, out, err, pin = target.seed(**env)
            now = target.ledger()
            ck(f"{name}: exits 2, says why, changes nothing",
               rc == 2 and "REFUSED:" in err and expect in err and pin is None and now == was,
               (rc, err[-300:], was, now))

        fresh = Box(tmp / "fresh", manifest)
        refused("another tenant's slug", fresh, expect="not the demo tenant", APP_TENANT_SLUG="dev34")
        refused("no slug at all", fresh, expect="not the demo tenant", APP_TENANT_SLUG=None)
        refused("writes on", fresh, expect="must not be able to send", JARVIS_ALLOW_WRITES="1")
        missing = str(tmp / "nowhere" / "jarvis_leads.db")
        refused("a database path that does not exist", fresh, expect="does not exist", JARVIS_LEADS_DB=missing)
        ck("and that database was not created", not pathlib.Path(missing).exists())

        people = json.loads(json.dumps(manifest["people"]))
        people["owner"]["email"] = ["morgan@gmail.com"]
        refused("a person with a real-looking address", Box(tmp / "realmail", manifest, people=people),
                expect="not a reserved address")
        people = json.loads(json.dumps(manifest["people"]))
        people["spare"] = {"name": "Spare Person", "roles": ["internal"], "email": ["spare@maplestreet.invalid"]}
        refused("a tenant with a person the manifest does not have", Box(tmp / "extra", manifest, people=people),
                expect="not the demo manifest's people")
        people = json.loads(json.dumps(manifest["people"]))
        people["owner"]["name"] = "Somebody Else"
        refused("a tenant whose owner is someone else", Box(tmp / "othername", manifest, people=people),
                expect="not the demo manifest's owner")
        refused("an identity file for another client", Box(tmp / "otherclient", manifest, slug="acme"),
                expect="not the demo tenant", APP_TENANT_SLUG="acme")
        other = Box(tmp / "otherident", manifest, slug="acme")
        refused("the demo slug over another client's identity", other, expect="not appreview",
                APP_TENANT_SLUG="appreview")

        used = Box(tmp / "used", manifest)
        used.py("from app import leads_store, tasks_store\n"
                "leads_store.create('A Real Client', created_by='user', emit=False)\n"
                "tasks_store.create('A real task', 'owner')")
        refused("a tenant that already has real rows", used, expect="not a fresh demo tenant")
        ck("and its rows are as they were", (used.one("LEADS", "SELECT COUNT(*) FROM leads"),
                                            used.one("TASKS", "SELECT COUNT(*) FROM tasks"),
                                            used.one("ACCOUNTS", "SELECT COUNT(*) FROM accounts")) == (1, 1, 0))
        rc, out, err, pin = fresh.seed(canary=False)
        ck("the tenant those refusals ran against still seeds (they refused for the stated reason)",
           rc == 0 and bool(pin) and fresh.ledger()["leads"] == 8, err[-400:])

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
