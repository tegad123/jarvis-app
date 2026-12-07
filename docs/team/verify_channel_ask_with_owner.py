#!/usr/bin/env python3
"""channel_ask_with_owner: Ask switched off for a person, yet the assistant
still answers them in a group chat the owner is in, and only there.

Runs the real routes in a child process against temp SQLite files and a copy
of a REAL skills `_shared`. The per-person switches are set through the Team
screen's own route (PATCH /api/team/<key>). The only stand-in is the
assistant's turn itself (chat.stream_chat): it records the call and yields one
line, so "answered" means the request reached the turn. Nothing leaves this
machine: no model, no Google, no mail.

Checked, with row and counter deltas:
- off (the default): an Ask-off member's @yamin in the owner's channel gets the
  old "switched off" notice and no turn
- on: the same call in a channel the owner is in reaches the turn, once, as
  that member; in a channel without the owner it is refused with the short
  notice naming the owner, the message is still posted, and no turn runs;
  a plain message there is posted with no notice
- presence twin: an Ask-on member's @yamin in the no-owner channel is answered
- the owner leaving the channel closes it; the owner joining opens it
- a private ask stays refused (POST and GET 403) and the private line is not
  listed
- leads work (create 201, list 200); tasks list 200; the channel history reads
- a personal Gmail send through the broker is refused (403 feature_off)
- an unreadable setting reads as off, counted
- the provisioner block defaults off and refuses bad values

Canary (--canary-any-channel): the owner check is skipped, so the
"refused in a channel without the owner" check must FAIL.

Usage: python3 docs/team/verify_channel_ask_with_owner.py --skills /path/to/skills/checkout [--canary-any-channel]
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
    "any-channel": ("app/channels.py",
                    "    owners = [k for k in _owners() if threads_mod.is_member(thread_id, k)]\n",
                    "    owners = _owners()\n",
                    "on: refused in a channel without the owner, with the short notice; still posted; no turn"),
}

CHILD = r'''
import asyncio, importlib.util, json, os, sys, types
CANARY = os.environ.get("CA_CANARY", "")
if CANARY:
    rel, old, new = json.loads(os.environ["CA_PATCH"])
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
from app import accounts, actor_refs, chat, config, threads
import app.main as main
import tenant_config

for key, role in (("dana", "owner"), ("omar", "member"), ("quinn", "member")):
    accounts.add(key, role)
    accounts.set_email(key, f"{key}@example.com")

ORIGIN = "http://testserver"
def client(sess):
    c = TestClient(main.app, raise_server_exceptions=False)
    c.headers.update({"Origin": ORIGIN})
    c.cookies.set(config.COOKIE_NAME, auth_cookie(sess))
    return c
from app import auth
def auth_cookie(sess):
    return auth._serializer().dumps({"sid": "s-" + str(sess.get("person_key")), "iat": 2_000_000_000, **sess})
OWNER = client({"person_key": "dana", "role": "owner"})
OMAR = client({"person_key": "omar", "role": "member"})
QUINN = client({"person_key": "quinn", "role": "member"})
LOOP = TestClient(main.app, raise_server_exceptions=False, client=("127.0.0.1", 50000))
LOOP.headers.update({"Authorization": "Bearer " + os.environ["API_SERVER_KEY"]})

checks = []
def ck(name, cond, extra=None):
    checks.append([name, bool(cond), None if cond else extra])
def ctr(name):
    return int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)

RUNTIME = os.environ["JARVIS_RUNTIME_CONFIG"]
BASE = json.load(open(RUNTIME))
def setting(value):
    cfg = json.loads(json.dumps(BASE))
    cfg.setdefault("app", {}).pop("channel_ask_with_owner", None)
    if value is not None:
        cfg["app"]["channel_ask_with_owner"] = value
    json.dump(cfg, open(RUNTIME, "w"))
    os.environ["JARVIS_RUNTIME_CONFIG"] = RUNTIME
    tenant_config.reset_cache()

turns = []
async def fake_turn(thread_id, message, attachment_ids, person_key=None, role=None, channel=None):
    turns.append({"thread": thread_id, "person": person_key, "how": (channel or {}).get("how")})
    yield (json.dumps({"type": "turn"}) + "\n").encode()
chat.stream_chat = fake_turn

ch_owner = threads.create_thread("Deals with Dana", creator="dana")["thread_id"]
for k in ("dana", "omar"):
    threads.add_member(ch_owner, k, "dana")
ch_team = threads.create_thread("Agents only", creator="quinn")["thread_id"]
threads.add_member(ch_team, "omar", "quinn")
ck("setup: the owner is in one channel and not the other",
   threads.is_member(ch_owner, "dana") and not threads.is_member(ch_team, "dana")
   and all(threads.is_member(t, "omar") for t in (ch_owner, ch_team)),
   [[m["person_key"] for m in threads.members(t)] for t in (ch_owner, ch_team)])
dm = threads.ensure_direct("omar")["thread_id"]

r = OWNER.patch("/api/team/omar", json={"features": {"ask": False, "send": False, "leads": True, "tasks": True,
                                                     "browser": False, "imessage": False}})
ck("the Team screen route sets omar's switches", r.status_code == 200
   and accounts.features("omar") == {"ask": False, "send": False, "leads": True, "tasks": True,
                                     "browser": False, "imessage": False}, [r.status_code, accounts.features("omar")])

def post(c, thread_id, text):
    resp = c.post("/api/chat", json={"thread_id": thread_id, "message": text, "attachments": []})
    lines = [json.loads(l) for l in resp.text.splitlines() if l.strip().startswith("{")]
    return resp.status_code, lines

# --- off (the default)
setting(None)
t0 = len(turns)
code, lines = post(OMAR, ch_owner, "@yamin what's on for the Elm deal?")
ck("off: an Ask-off member's @yamin in the owner's channel gets the old notice and no turn",
   code == 200 and lines and lines[0].get("jarvis") is False and len(turns) == t0
   and any(l.get("type") == "notice" and "switched off" in l.get("message", "") for l in lines), [code, lines])

# --- on
setting({"enabled": True})
a0, t0 = ctr("channel_ask_with_owner_allowed"), len(turns)
code, lines = post(OMAR, ch_owner, "@yamin what's on for the Elm deal?")
ck("on: answered in a channel the owner is in, once, as omar, counted",
   code == 200 and lines and lines[0].get("jarvis") is True and len(turns) == t0 + 1
   and turns[-1]["person"] == "omar" and turns[-1]["thread"] == ch_owner
   and ctr("channel_ask_with_owner_allowed") == a0 + 1, [code, lines, turns[-1:]])

f0, t0, n0 = ctr("channel_ask_with_owner_refused"), len(turns), len(chat.get_history(ch_team))
code, lines = post(OMAR, ch_team, "@yamin can you pull the comps?")
notice = next((l.get("message", "") for l in lines if l.get("type") == "notice"), "")
ck("on: refused in a channel without the owner, with the short notice; still posted; no turn",
   code == 200 and lines and lines[0].get("jarvis") is False and len(turns) == t0
   and "group chats Dana is in" in notice and len(chat.get_history(ch_team)) == n0 + 1
   and ctr("channel_ask_with_owner_refused") == f0 + 1, [code, lines])
code, lines = post(OMAR, ch_team, "running 5 min late")
ck("on: a plain message there is posted with no notice",
   code == 200 and lines[0].get("jarvis") is False and not any(l.get("type") == "notice" for l in lines), lines)

t0 = len(turns)
code, lines = post(QUINN, ch_team, "@yamin can you pull the comps?")
ck("presence twin: an Ask-on member's @yamin in the no-owner channel is answered",
   code == 200 and lines[0].get("jarvis") is True and len(turns) == t0 + 1 and turns[-1]["person"] == "quinn",
   [code, lines])

threads.add_member(ch_team, "dana", "dana")
t0 = len(turns)
post(OMAR, ch_team, "@yamin now?")
opened = len(turns) == t0 + 1
threads.remove_member(ch_team, "dana")
t0 = len(turns)
post(OMAR, ch_team, "@yamin and now?")
closed = len(turns) == t0
ck("the owner joining opens the channel; leaving closes it", opened and closed, [opened, closed])

# --- private ask, leads, tasks, history, send
p = OMAR.post("/api/chat", json={"thread_id": dm, "message": "hi", "attachments": []})
g = OMAR.get("/api/chat/history", params={"thread_id": dm})
lst = OMAR.get("/api/threads")
ck("a private ask is refused (POST and GET 403) and the private line is not listed",
   p.status_code == 403 and g.status_code == 403 and lst.status_code == 200
   and not any(t["is_direct"] for t in lst.json()["threads"]),
   [p.status_code, g.status_code, lst.text[:200]])
c = OMAR.post("/api/leads", json={"name": "Pat Buyer"})
l = OMAR.get("/api/leads")
ck("leads work: create 201, list 200", c.status_code == 201 and l.status_code == 200, [c.status_code, l.status_code])
ck("tasks list 200", OMAR.get("/api/tasks").status_code == 200)
h = OMAR.get("/api/chat/history", params={"thread_id": ch_owner})
ck("omar reads the owner's channel history (200)", h.status_code == 200, h.status_code)
ref = actor_refs.mint("omar", ch_owner, "member")
s = LOOP.post("/api/broker/google/person", json={"ref": ref, "api": "gmail", "version": "v1",
                                                 "method": "users.messages.send", "params": {"userId": "me"}})
ck("a personal Gmail send is refused (403 feature_off)",
   s.status_code == 403 and (s.json() or {}).get("error") == "feature_off", [s.status_code, s.text[:120]])

# --- unreadable setting
os.environ["JARVIS_RUNTIME_CONFIG"] = RUNTIME + ".missing"
tenant_config.reset_cache()
from app import channels
u0 = ctr("channel_ask_with_owner_unreadable")
ck("an unreadable setting reads as off, counted",
   channels.ask_with_owner_on() is False and ctr("channel_ask_with_owner_unreadable") == u0 + 1)
setting({"enabled": "yes"})
ck("a non-boolean enabled is off", channels.ask_with_owner_on() is False)

spec = importlib.util.spec_from_file_location("provision_tenant", os.path.join(os.environ["APP_ROOT"],
                                              "scripts", "provision_tenant.py"))
prov = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prov)
def dies(m):
    try:
        prov.channel_ask_with_owner(m)
        return False
    except SystemExit:
        return True
ck("provisioner: absent is off, true is on, bad values refused",
   prov.channel_ask_with_owner({}) == {"enabled": False}
   and prov.channel_ask_with_owner({"channel_ask_with_owner": {"enabled": True}}) == {"enabled": True}
   and dies({"channel_ask_with_owner": {"enabled": "true"}}) and dies({"channel_ask_with_owner": {"x": 1}}))

print("RESULT " + json.dumps({"checks": checks}))
'''


def skills_checkout() -> pathlib.Path:
    args = sys.argv[1:]
    raw = args[args.index("--skills") + 1] if "--skills" in args else os.environ.get("JARVIS_SKILLS_CHECKOUT", "")
    if not raw:
        sys.exit("give the skills checkout: --skills /path or JARVIS_SKILLS_CHECKOUT")
    path = pathlib.Path(raw)
    if not (path / "_shared" / "identity.py").is_file():
        sys.exit(f"{path} has no _shared/identity.py")
    return path


def run(canary: str = ""):
    skills = skills_checkout()
    with tempfile.TemporaryDirectory(prefix="verify-channel-ask-") as tmp:
        box = pathlib.Path(tmp)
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
                "quinn": {"name": "Quinn Agent", "display_name": "Quinn", "email": ["quinn@example.com"],
                          "roles": ["internal"]},
                "assistant": {"name": "Assistant", "email": ["assistant@example.com"], "roles": ["assistant"]},
            }}))
        (box / "runtime.json").write_text(json.dumps({"client": {"timezone": "America/Chicago", "slug": "verify"}}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_", "CA_", "YAMIN_", "GOOGLE_"))}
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
            "APP_SESSION_SECRET": "verify-channel-ask-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_TENANT_SLUG": "verify",
            "API_SERVER_KEY": "verify-channel-ask-broker-key",
        })
        if canary:
            env.update({"CA_CANARY": canary, "CA_PATCH": json.dumps(list(CANARIES[canary][:3]))})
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


def main() -> int:
    one = [a[len("--canary-"):] for a in sys.argv[1:] if a.startswith("--canary-")]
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
