#!/usr/bin/env python3
"""Settings → Team → "Members can use email and calendar", one switch per tenant.

Runs the real routes in a child process against temp SQLite files and a copy
of a REAL skills `_shared` (identity.py and authz.py decide, not a stub), so
the gate every gateway tool passes is the one under test. Nothing leaves this
machine: no Google, no mail, no calendar.

Checked, with row, file and counter deltas:
- off by default: a member and an admin are denied calendar.read,
  calendar.add, email.read and email.send; the owner is allowed; the status
  block bars the four tools for the member and the broker refuses the
  member's own-Google writes
- who may read and change it: a member gets 403 on GET and PUT and nothing
  moves; an operator gets 403; an admin and the owner may
- an admin turns it on: the stored row, the team file and a counter move;
  the member is now allowed all four, the tools move from barred to "once
  Google is connected", the broker lets their writes through to the approval
  queue, and nothing else opens (task.list stays owner-only)
- the per-person "Sending email" switch still refuses email.send when it's on
- the owner's tools are the same with it off and on
- a live member is told the owner approves each email and event
- the owner turns it off: the member is denied again
- a tenant whose skills can't read the switch refuses to turn it on (409)

Canaries (each rewrites one line in the child and must make its named check
FAIL; --canaries runs them all):
  --canary-member-can-set    the PUT stops checking for owner or admin
  --canary-team-file-ignores the team file stops carrying the switch

Usage: python3 docs/team/verify_member_access.py --skills /path/to/skills/checkout [--canary-… | --canaries]
       (or JARVIS_SKILLS_CHECKOUT=/path); LT_PYTHONPATH when the interpreter lacks fastapi.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

APP_ROOT = pathlib.Path(__file__).resolve().parents[2]

CANARIES = {
    "member-can-set": ("app/team.py",
                       "def put_member_access(body: MemberAccessBody, sess: dict = Depends(auth.current_session)):\n"
                       "    _manager(sess)",
                       "def put_member_access(body: MemberAccessBody, sess: dict = Depends(auth.current_session)):\n"
                       "    auth.require_person(sess)",
                       "a member cannot change it: PUT is 403 and nothing moves"),
    "team-file-ignores": ("app/accounts.py",
                          "member_access.KEY: member_access.on()}",
                          "member_access.KEY: False}",
                          "on: the member is allowed calendar.read, calendar.add, email.read and email.send"),
}

CHILD = r'''
import json, os, sys, types
CANARY = os.environ.get("MA_CANARY", "")
if CANARY:
    rel, old, new = json.loads(os.environ["MA_PATCH"])
    path = os.path.join(os.environ["APP_ROOT"], rel)
    src = open(path).read()
    if src.count(old) != 1:
        print("RESULT " + json.dumps({"canary_missing": old}))
        sys.exit(0)
    import app
    name = "app." + os.path.basename(rel)[:-3]
    mod = types.ModuleType(name)
    mod.__file__, mod.__package__ = path, "app"
    sys.modules[name] = mod
    exec(compile(src.replace(old, new), path, "exec"), mod.__dict__)
    setattr(app, name.split(".")[1], mod)

from fastapi.testclient import TestClient
from app import accounts, agent_status, auth, broker, config, member_access, threads
import app.main as main
import authz, identity

for key, role in (("dana", "owner"), ("omar", "member"), ("maya", "admin"), ("quinn", "member")):
    accounts.add(key, role)
    accounts.set_email(key, f"{key}@example.com")

ORIGIN = "http://testserver"
def client(sess):
    c = TestClient(main.app, raise_server_exceptions=False)
    c.headers.update({"Origin": ORIGIN})
    if sess is not None:
        c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps({"sid": "s-" + str(sess.get("person_key")),
                                                                    "iat": 2_000_000_000, **sess}))
    return c
OWNER = client({"person_key": "dana", "role": "owner"})
ADMIN = client({"person_key": "maya", "role": "admin"})
MEMBER = client({"person_key": "omar", "role": "member"})
OPER = client({"person_key": None, "role": "operator", "operator": "operator"})

checks = []
def ck(name, cond, extra=None):
    checks.append([name, bool(cond), None if cond else extra])

def ctr(name):
    return int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)

TEAM = os.environ["JARVIS_TEAM_FILE"]
def team_file():
    return json.load(open(TEAM)) if os.path.exists(TEAM) else {}
def row():
    r = threads._ensure().execute(
        "SELECT value, updated_by FROM channel_settings WHERE key = ?", (member_access.KEY,)).fetchone()
    return dict(r) if r else None
from app import actor_refs
LOOP = TestClient(main.app, raise_server_exceptions=False, client=("127.0.0.1", 50000))
LOOP.headers.update({"Authorization": "Bearer " + os.environ["API_SERVER_KEY"]})
OMAR_REF = actor_refs.mint("omar", "dm_omar", "member")
DANA_REF = actor_refs.mint("dana", "dm_dana", "owner")
def broker_send(ref):
    """A personal Gmail send through the broker. Sentinel is switched off here,
    so a write that passes the role gate stops at 503 sentinel_off: nothing is
    sent and no Google call is made either way."""
    r = LOOP.post("/api/broker/google/person", json={"ref": ref, "api": "gmail", "version": "v1",
                                                     "method": "users.messages.send", "params": {"userId": "me"}})
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    return r.status_code, body.get("error") or str(body.get("detail") or "")[:12]
ACTIONS = ("calendar.read", "calendar.add", "email.read", "email.send")
GTOOLS = {"calendar_upcoming", "add_calendar_event", "search_email", "draft_email"}
def allowed(who):
    identity.load(force=True)
    return {a: authz.check(f"{who}@example.com", a)[0] for a in ACTIONS}
ALL = {a: True for a in ACTIONS}
NONE = {a: False for a in ACTIONS}

# --- off by default
st_m = agent_status.status("member", "omar")
st_o_off = agent_status.status("owner", "dana")
ck("off by default: no stored row, the team file says false",
   row() is None and team_file().get(member_access.KEY) is False, [row(), team_file()])
ck("off: a member is denied calendar.read, calendar.add, email.read and email.send",
   allowed("omar") == NONE, allowed("omar"))
ck("off: an admin is denied them too", allowed("maya") == NONE, allowed("maya"))
ck("off: the owner is allowed all four (presence)", allowed("dana") == ALL, allowed("dana"))
ck("off: the member's status bars the four tools and offers none of them",
   GTOOLS <= set(st_m["owner_only"]) and not GTOOLS & set(st_m["available"] + st_m["needs_google"]),
   {k: st_m[k] for k in ("owner_only", "available", "needs_google")})
ck("off: the broker refuses a member's and an admin's own-Google writes, takes the owner's",
   [broker.person_may_write(r) for r in ("member", "admin", "owner", "operator", None)]
   == [False, False, True, False, False])
oo0 = ctr("broker_google_person_write_owner_only")
ck("off: the broker route refuses omar's Gmail send as owner_only (403, counted), the owner's passes the gate",
   broker_send(OMAR_REF) == (403, "owner_only") and ctr("broker_google_person_write_owner_only") == oo0 + 1
   and broker_send(DANA_REF) == (503, "sentinel_off"), [broker_send(OMAR_REF), broker_send(DANA_REF)])

# --- who may read and change it
before_row, before_file, set0 = row(), team_file(), ctr("member_access_set_on")
g_m = MEMBER.get("/api/team/member-access")
p_m = MEMBER.put("/api/team/member-access", json={"members_can_use_email_calendar": True})
ck("a member cannot change it: PUT is 403 and nothing moves",
   p_m.status_code == 403 and row() == before_row and team_file() == before_file
   and ctr("member_access_set_on") == set0 and allowed("omar") == NONE,
   [p_m.status_code, row(), team_file().get(member_access.KEY)])
ck("a member cannot read it either (403)", g_m.status_code == 403, g_m.status_code)
g_op = OPER.get("/api/team/member-access")
p_op = OPER.put("/api/team/member-access", json={"members_can_use_email_calendar": True})
ck("the operator can neither read nor change it", g_op.status_code == 403 and p_op.status_code == 403
   and row() == before_row, [g_op.status_code, p_op.status_code])
nobody = client(None).put("/api/team/member-access", json={"members_can_use_email_calendar": True})
ck("no session: 401 and nothing moves", nobody.status_code == 401 and row() == before_row, nobody.status_code)
g_a = ADMIN.get("/api/team/member-access")
ck("an admin reads it: off, supported", g_a.status_code == 200 and g_a.json().get(member_access.KEY) is False
   and g_a.json().get("supported") is True, [g_a.status_code, g_a.text[:200]])
t_a = ADMIN.get("/api/team")
ck("Settings → Team carries it for the screen", t_a.status_code == 200
   and (t_a.json().get("member_access") or {}).get(member_access.KEY) is False, t_a.text[:200])
bad = ADMIN.put("/api/team/member-access", json={"members_can_use_email_calendar": "yes please"})
ck("a value that isn't true or false is refused (422) and nothing moves",
   bad.status_code == 422 and row() == before_row, [bad.status_code, row()])

# --- an admin turns it on
p_a = ADMIN.put("/api/team/member-access", json={"members_can_use_email_calendar": True})
r = row()
ck("an admin turns it on: 200, the row says on by maya, the team file says true, counted (+1)",
   p_a.status_code == 200 and p_a.json().get(member_access.KEY) is True and r is not None
   and r["value"] == "on" and r["updated_by"] == "maya" and team_file().get(member_access.KEY) is True
   and ctr("member_access_set_on") == set0 + 1,
   [p_a.status_code, p_a.text[:200], r, team_file().get(member_access.KEY)])
ck("on: the member is allowed calendar.read, calendar.add, email.read and email.send",
   allowed("omar") == ALL, allowed("omar"))
ck("on: so is the admin", allowed("maya") == ALL, allowed("maya"))
st_m_on = agent_status.status("member", "omar")
ck("on: the member's four tools leave the barred list and wait for their own Google",
   not GTOOLS & set(st_m_on["owner_only"]) and GTOOLS <= set(st_m_on["needs_google"])
   and st_m_on["google"] != "connected",
   {k: st_m_on[k] for k in ("owner_only", "available", "needs_google", "google")})
ck("on: the member can connect their own Google from the chat", st_m_on["can_connect"] is True,
   st_m_on["can_connect"])
ck("on: nothing else opens: task.list and reassigning others stay owner-only",
   not authz.check("omar@example.com", "task.list")[0]
   and not authz.check("omar@example.com", "task.reassign_other")[0]
   and "list_tasks" in st_m_on["owner_only"], st_m_on["owner_only"])
ck("on: the broker lets a member's and an admin's own-Google writes through to the approval queue",
   [broker.person_may_write(r) for r in ("member", "admin", "owner", "operator", None)]
   == [True, True, True, False, False])
oo1 = ctr("broker_google_person_write_owner_only")
ck("on: the broker route takes omar's Gmail send past the role gate (stops at the switched-off Sentinel)",
   broker_send(OMAR_REF) == (503, "sentinel_off") and ctr("broker_google_person_write_owner_only") == oo1,
   broker_send(OMAR_REF))
member_text = agent_status.render(dict(st_m_on, mode="live"), "Omar")
ck("on: the status block no longer says the four are barred, and offers them once Google is connected",
   "Not available to this person" not in member_text or not any(
       w in member_text.split("Not available to this person", 1)[1]
       for w in ("calendar", "email")), member_text[-600:])
ck("on: the block says Google unlocks them for this member (presence)",
   "Once Google is connected you could also" in member_text and "look through email" in member_text,
   member_text[-600:])
connected_text = agent_status.render(dict(st_m_on, mode="live", google="connected",
                                          available=st_m_on["available"] + st_m_on["needs_google"],
                                          needs_google=[]), "Omar")
ck("live, connected: a member is told the account owner approves each email and event",
   "send emails from their own Gmail, each one only after the account owner approves it" in connected_text
   and "only after they tap Approve" not in connected_text, connected_text[-700:])
ck("no wording says someone with more access must turn things on",
   "more access" not in member_text and "more access" not in connected_text, None)

# --- the per-person send switch still applies
accounts.set_feature("omar", "send", False, by="dana")
a_send_off = allowed("omar")
ck("on, with omar's Sending email switched off: email.send refused, email.read still allowed",
   a_send_off == {**ALL, "email.send": False}, a_send_off)
accounts.set_feature("omar", "send", True, by="dana")
ck("the team file kept the switch through a feature change", team_file().get(member_access.KEY) is True,
   team_file())

# --- the owner is untouched
st_o_on = agent_status.status("owner", "dana")
ck("the owner's tools are the same with it off and on",
   {k: st_o_off[k] for k in ("available", "needs_google", "owner_only")}
   == {k: st_o_on[k] for k in ("available", "needs_google", "owner_only")},
   [st_o_off, st_o_on])
owner_text = agent_status.render(dict(st_o_on, mode="live", google="connected",
                                      available=st_o_on["available"] + st_o_on["needs_google"], needs_google=[]),
                                 "Dana")
ck("the owner is still told they tap Approve themselves", "only after they tap Approve" in owner_text,
   owner_text[-600:])

# --- the owner turns it off
p_o = OWNER.put("/api/team/member-access", json={"members_can_use_email_calendar": False})
ck("the owner turns it off: 200, team file false, the member is denied again",
   p_o.status_code == 200 and p_o.json().get(member_access.KEY) is False
   and team_file().get(member_access.KEY) is False and allowed("omar") == NONE
   and not broker.person_may_write("member") and broker_send(OMAR_REF) == (403, "owner_only"),
   [p_o.status_code, team_file().get(member_access.KEY), allowed("omar"), broker_send(OMAR_REF)])

# --- skills that can't read it
saved = getattr(identity, "members_email_calendar", None)
if saved is not None:
    del identity.members_email_calendar
off0 = ctr("member_access_on_refused_unsupported")
p_u = OWNER.put("/api/team/member-access", json={"members_can_use_email_calendar": True})
g_u = OWNER.get("/api/team/member-access")
if saved is not None:
    identity.members_email_calendar = saved
ck("skills that can't read the switch: turning it on is refused (409), stays off, counted",
   p_u.status_code == 409 and row()["value"] == "off" and team_file().get(member_access.KEY) is False
   and ctr("member_access_on_refused_unsupported") == off0 + 1 and g_u.json().get("supported") is False,
   [p_u.status_code, row()["value"], g_u.text[:200]])

print("RESULT " + json.dumps({"checks": checks}))
'''


def skills_checkout() -> pathlib.Path:
    args = sys.argv[1:]
    raw = args[args.index("--skills") + 1] if "--skills" in args else os.environ.get("JARVIS_SKILLS_CHECKOUT", "")
    if not raw:
        sys.exit("give the skills checkout: --skills /path or JARVIS_SKILLS_CHECKOUT")
    path = pathlib.Path(raw)
    if not (path / "_shared" / "authz.py").is_file():
        sys.exit(f"{path} has no _shared/authz.py")
    return path


def run(canary: str = ""):
    skills = skills_checkout()
    with tempfile.TemporaryDirectory(prefix="verify-member-access-") as tmp:
        box = pathlib.Path(tmp)
        # The real _shared code, none of the checkout's own config.
        shutil.copytree(skills / "_shared", box / "skills" / "_shared",
                        ignore=shutil.ignore_patterns("tests", "__pycache__", "identity.json*", "channels.json*",
                                                      "runtime.json*", "*.pre-*"))
        (box / "skills" / "task-manager" / "data").mkdir(parents=True)
        (box / "hermes" / "state").mkdir(parents=True)
        (box / "identity.json").write_text(json.dumps({
            "client": "verify", "enforcement": "strict", "internal_domains": ["example.com"],
            "assistant_address": "assistant@example.com",
            "people": {
                "dana": {"name": "Dana Owner", "display_name": "Dana", "email": ["dana@example.com"],
                         "roles": ["owner", "internal"]},
                "omar": {"name": "Omar Agent", "display_name": "Omar", "email": ["omar@example.com"],
                         "roles": ["internal"]},
                "maya": {"name": "Maya Admin", "display_name": "Maya", "email": ["maya@example.com"],
                         "roles": ["internal", "admin"]},
                "quinn": {"name": "Quinn Agent", "display_name": "Quinn", "email": ["quinn@example.com"],
                          "roles": ["internal"]},
                "assistant": {"name": "Assistant", "email": ["assistant@example.com"], "roles": ["assistant"]},
            }}))
        (box / "runtime.json").write_text(json.dumps({"client": {"timezone": "America/Chicago", "slug": "verify"}}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_", "MA_", "YAMIN_", "GOOGLE_"))}
        extra = os.environ.get("LT_PYTHONPATH", "")
        env.update({
            "APP_ROOT": str(APP_ROOT),
            "PYTHONPATH": os.pathsep.join(x for x in (extra, str(APP_ROOT), str(box / "skills" / "_shared")) if x),
            "HERMES_HOME": str(box / "hermes"),
            "JARVIS_SKILLS_ROOT": str(box / "skills"),
            "JARVIS_IDENTITY_CONFIG": str(box / "identity.json"),
            "JARVIS_RUNTIME_CONFIG": str(box / "runtime.json"),
            "JARVIS_ACCOUNTS_DB": str(box / "accounts.db"),
            "JARVIS_THREADS_DB": str(box / "threads.db"),
            "JARVIS_TASKS_DB": str(box / "tasks.db"),
            "JARVIS_LEADS_DB": str(box / "leads.db"),
            "JARVIS_ACTIVITY_FEED": str(box / "feed.jsonl"),
            "JARVIS_TEAM_FILE": str(box / "hermes" / "state" / "team.json"),
            "JARVIS_SWITCH_SENTINEL": "off",
            "APP_SESSION_SECRET": "verify-member-access-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_TENANT_SLUG": "verify",
            "API_SERVER_KEY": "verify-member-access-broker-key",
        })
        if canary:
            env.update({"MA_CANARY": canary, "MA_PATCH": json.dumps(list(CANARIES[canary][:3]))})
        proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                              capture_output=True, text=True, timeout=300)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    if not line:
        print(proc.stdout[-1500:], proc.stderr[-3000:])
        return None
    return json.loads(line[-1][7:])


def report(result) -> int:
    checks = result["checks"]
    for name, passed, extra in checks:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}" + (f" ({extra})" if extra is not None else ""))
    good = sum(1 for _, passed, _ in checks if passed)
    print(f"\n{good}/{len(checks)} passed")
    return 0 if checks and good == len(checks) else 1


def canary(name: str) -> bool:
    result = run(name)
    target = CANARIES[name][3]
    if not result or "canary_missing" in result:
        print(f"  CANARY {name}: DID NOT RUN (the line it rewrites is not in {CANARIES[name][0]})")
        return False
    failed = [n for n, passed, _ in result["checks"] if not passed]
    fired = target in failed
    print(f"  CANARY {name}: {'fired' if fired else 'DID NOT FIRE'} -> \"{target}\" "
          f"{'FAIL' if fired else 'PASS'} ({len(failed)} of {len(result['checks'])} checks failed)")
    return fired


def main() -> int:
    args = [a for a in sys.argv[1:] if a.startswith("--canar")]
    if args == ["--canaries"]:
        fired = [canary(name) for name in CANARIES]
        print(f"\n{sum(fired)}/{len(fired)} canaries fired")
        return 0 if all(fired) else 1
    one = [a[len("--canary-"):] for a in args if a.startswith("--canary-")]
    if one:
        if one[0] not in CANARIES:
            sys.exit(f"unknown canary {one[0]}; one of {', '.join(CANARIES)}")
        print(f"[CANARY {one[0]}: this run must FAIL \"{CANARIES[one[0]][3]}\"]")
        result = run(one[0])
        if not result or "canary_missing" in result:
            return 2
        return report(result)
    result = run()
    return report(result) if result else 1


if __name__ == "__main__":
    sys.exit(main())
