#!/usr/bin/env python3
"""Yamin answers to "Yamin" only (channels.yamin_only), and knows the team.

Runs the real routes on app.main through FastAPI's TestClient, the real
channels module and the real chat turn (app.chat.stream_chat) up to the point
it would call the gateway, inside the tasks box (docs/tasks/env.py). Only the
upstream call (_turn) is replaced, by a recorder of the payload it is handed;
nothing else is a stand-in.

Proves:
- flag absent: @yamin, @jarvis and @assistant call the assistant and
  GET /api/threads lists all three in call_names (the old behaviour holds);
- flag on: @yamin still calls, @jarvis and @assistant do not, and
  call_names is exactly ["yamin"];
- every chat turn (direct and channel) tells the model the roster: each active
  teammate by name, role and title, the first name they go by, who is asking;
  a disabled account is left out; the turn's counter moves by one;
- the web and iOS composers take the names from call_names, not a fixed list;
- the provisioner writes channels.yamin_only and refuses a non-boolean.

--canary-ignore-flag: yamin_only reads as off whatever the tenant says; the
                      "@jarvis no longer calls" check must FAIL.

Needs the skills checkout (its tenant_config takes announce=, as every tenant's
does; the box's fixture copy predates it): --skills /path or
JARVIS_SKILLS_CHECKOUT=/path.

No network, no tenant, never :8700/:8710.
"""
import asyncio
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

_args = sys.argv[1:]
SKILLS = Path(_args[_args.index("--skills") + 1] if "--skills" in _args
              else os.environ.get("JARVIS_SKILLS_CHECKOUT", "") or "/nonexistent")
if not (SKILLS / "_shared" / "tenant_config.py").is_file():
    sys.exit("give the skills checkout: --skills /path or JARVIS_SKILLS_CHECKOUT")

env.apply()
env.reset()
os.environ["JARVIS_SKILLS_ROOT"] = str(SKILLS)
os.environ["HERMES_HOME"] = str(env.BOX)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"),
                   "APP_SESSION_SECRET": "verify-yamin-names-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "JARVIS_SWITCH_SENTINEL": "off",
                   "API_SERVER_KEY": "verify-yamin-names-key"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident["people"]["owner"] = dict(_ident["people"]["dana"], name="Spencer Huck", display_name="Spencer Huck",
                                 title="Broker", email="owner@verify.example", role="owner")
_ident["people"]["alex"] = dict(_ident["people"]["omar"], name="Alex Rivera", display_name="Alex Rivera",
                                title="Showing agent", email="alex@verify.example")
(env.BOX / "yamin-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "yamin-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

from fastapi.testclient import TestClient  # noqa: E402
from app import accounts, auth, channels, chat, config, threads  # noqa: E402
import app.main as main  # noqa: E402
import tenant_config  # noqa: E402

env.assert_isolated()
if not os.environ["JARVIS_THREADS_DB"].startswith(str(env.BOX)):
    sys.exit("REFUSING: the threads store resolved outside the box")
if "--canary-ignore-flag" in sys.argv:
    channels.yamin_only = lambda: False

ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


def setting(yamin_only=None):
    c = json.loads(json.dumps(BASE_RUNTIME))
    c.setdefault("app", {}).setdefault("channels", {}).pop("yamin_only", None)
    if yamin_only is not None:
        c["app"]["channels"]["yamin_only"] = yamin_only
    RUNTIME.write_text(json.dumps(c))
    tenant_config.reset_cache()


for key, role in (("owner", "owner"), ("alex", "member"), ("omar", "member"), ("priya", "member")):
    if not accounts.get(key):
        accounts.add(key, role)
accounts.set_disabled("priya", True)


def client(person, role):
    c = TestClient(main.app, raise_server_exceptions=False)
    c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
        {"sid": f"s-{person}", "iat": int(time.time()), "person_key": person, "role": role}))
    c.headers.update({"Origin": "http://testserver"})
    return c


owner = client("owner", "owner")

print("── flag absent: the old names still call ──")
setting(None)
r = owner.get("/api/threads")
names = r.json().get("call_names") if r.status_code == 200 else None
ck("GET /api/threads 200 with yamin, jarvis, assistant in call_names",
   names is not None and {"yamin", "jarvis", "assistant"} <= set(names), [r.status_code, names])
for text in ("@yamin who has the Elm St showing?", "@jarvis sum up", "@assistant"):
    ck(f"calls: {text!r}", channels.calls_jarvis(text))

print("── flag on: Yamin only ──")
setting(True)
r = owner.get("/api/threads")
names = r.json().get("call_names") if r.status_code == 200 else None
ck("call_names is exactly ['yamin']", names == ["yamin"], names)
ck("@yamin still calls", channels.calls_jarvis("@yamin who has the Elm St showing?")
   and channels.calls_jarvis("@Yamin please"))
ck("@jarvis and @assistant no longer call",
   not channels.calls_jarvis("@jarvis sum up") and not channels.calls_jarvis("@assistant help"))
ck("a teammate @ is still a mention", channels.mentioned("@yamin ask @Alex", channels.directory()) == {"alex"})
setting("yes")
ck("a non-boolean value is off (the old names call)", channels.calls_jarvis("@jarvis sum up"))
setting(True)

print("── the roster in every turn ──")
seen = []


async def recorder(thread_id, message, attachment_ids, person_key, role, channel,
                   payload, headers, actor_ref, turn_started, skipped):
    seen.append(payload["messages"][0])
    yield b'{"type":"done"}\n'


chat._turn = recorder


def turn(person, role, channel=None):
    t = threads.create_thread("roster check", creator=person) if channel is None else channel["thread"]

    async def run():
        return [x async for x in chat.stream_chat(t["thread_id"], "give the Elm St showing to Alex",
                                                  person_key=person, role=role, channel=channel)]
    seen.clear()
    asyncio.run(run())
    return seen[0]["content"] if seen and seen[0]["role"] == "system" else ""


before = threads.bump_counter("chat_turn_team_roster", 0)
direct = turn("owner", "owner")
after = threads.bump_counter("chat_turn_team_roster", 0)
ck("a direct turn's system block names the team",
   "Your team, from the app's roster" in direct and "Alex Rivera (member, Showing agent, called Alex)" in direct,
   direct[-600:])
ck("the owner is marked as the person asking", "Spencer Huck (owner, Broker, called Spencer, the person talking "
   "to you)" in direct, direct[-600:])
ck("the disabled teammate is left out (and an active one is in)",
   "Priya" not in direct.split("Your team")[-1] and "Omar" in direct.split("Your team")[-1])
ck("the status block itself was available", "unavailable this turn" not in direct)
ck("chat_turn_team_roster moved by one", after - before == 1, [before, after])

room = threads.create_thread("Showings", creator="owner")
in_channel = turn("alex", "member", {"thread": room, "how": "mention", "members": ["owner", "alex"]})
ck("a channel turn names the team too, with Alex as the one asking",
   "Your team, from the app's roster" in in_channel and "called Alex, the person talking to you" in in_channel,
   in_channel[-600:])

print("── clients take the names from the server ──")
ask = (env.APP / "frontend/src/screens/Ask.tsx").read_text(encoding="utf-8")
app_tsx = (env.APP / "frontend/src/App.tsx").read_text(encoding="utf-8")
chat_swift = (env.APP / "ios/JarvisApp/JarvisApp/Screens/ChatScreen.swift").read_text(encoding="utf-8")
models = (env.APP / "ios/JarvisKit/Sources/JarvisKit/Models.swift").read_text(encoding="utf-8")
ck("web: no fixed ['yamin','jarvis','assistant'] list in the composer; call_names flows from App",
   "'yamin', 'jarvis', 'assistant', ..." not in ask and "callNames ?? ['yamin']" in ask
   and "setCallNames(r.call_names)" in app_tsx)
ck("web: the channel says Yamin", "Ask Yamin" in ask and "Yamin is answering" in ask and "'Ask Jarvis'" not in ask)
ck("iOS: MentionNames uses callNames and ThreadsResponse decodes call_names",
   "MentionNames(names: callNames + inChannel" in chat_swift and 'case callNames = "call_names"' in models)

print("── provisioner ──")
spec = importlib.util.spec_from_file_location("prov", env.APP / "scripts" / "provision_tenant.py")
prov = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prov)
try:
    prov.channel_yamin_only({"channels": {"yamin_only": "yes"}})
    refused = False
except SystemExit:
    refused = True
ck("absent is off, true is on, 'yes' is refused",
   prov.channel_yamin_only({}) is False and prov.channel_yamin_only({"channels": {"yamin_only": True}}) is True
   and refused)

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
