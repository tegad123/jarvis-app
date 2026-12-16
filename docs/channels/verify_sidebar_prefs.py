#!/usr/bin/env python3
"""Sidebar and channels: folded sections kept per person (ui_prefs), Members
and Approvals at the top for owners and admins, admin-only channel creation
with an add-people-then-Done step.

Runs the real routes on app.main through FastAPI's TestClient and the real
accounts.db (ui_prefs table) and threads store, inside the tasks box
(docs/tasks/env.py). Sessions are cookies signed by the app's own serializer.
No stand-ins.

Proves:
- GET /api/ui-prefs starts empty; PUT sidebar.collapsed stores it (one row in
  the ledger) and the next GET returns it; a second PUT updates the same row;
- another person reads only their own (empty) prefs, and their write does not
  touch the first person's row;
- an unknown key is 404 and a bad value 422, and neither writes a row;
- operator access (no person) is refused;
- erasing an account removes that person's prefs rows;
- a member creating a channel is 403 and channel_create_refused moves by one;
  an admin's create is 201, the admin is the only member, and adding a person
  afterwards is admin-only (member 403, admin 201 with the member listed);
- web and iOS: sections fold through onToggleSection/collapsed, headers are
  larger, Members and Approvals lead the nav for managers, a new channel opens
  on add-people with Done, Team moved from Settings to Members.

--canary-shared: prefs are read without the person; the "other person sees
                 only their own" check must FAIL.

No network, no tenant, never :8700/:8710.
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
env.reset()
os.environ["HERMES_HOME"] = str(env.BOX)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"),
                   "APP_SESSION_SECRET": "verify-sidebar-prefs-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "JARVIS_SWITCH_SENTINEL": "off"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident["people"]["owner"] = dict(_ident["people"]["dana"], role="owner", email="owner@verify.example")
(env.BOX / "sidebar-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "sidebar-identity.json")

from fastapi.testclient import TestClient  # noqa: E402
from app import accounts, auth, config, threads, ui_prefs  # noqa: E402
import app.main as main  # noqa: E402

env.assert_isolated()
if not str(accounts.DB_PATH).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: accounts.db resolved outside the box: {accounts.DB_PATH}")
if "--canary-shared" in sys.argv:
    def _shared(person_key):
        out = dict(ui_prefs.DEFAULTS)
        for r in accounts._ensure().execute("SELECT key, value FROM ui_prefs"):
            out[r["key"]] = json.loads(r["value"])
        return out
    ui_prefs.get_all = _shared

ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


for key, role in (("owner", "owner"), ("priya", "admin"), ("omar", "member")):
    if not accounts.get(key):
        accounts.add(key, role)


def client(person, role):
    c = TestClient(main.app, raise_server_exceptions=False)
    c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
        {"sid": f"s-{person or role}", "iat": int(time.time()), "person_key": person, "role": role}))
    c.headers.update({"Origin": "http://testserver"})
    return c


def rows(person=None):
    db = sqlite3.connect(str(accounts.DB_PATH))
    q = "SELECT person_key, key, value FROM ui_prefs" + (" WHERE person_key = ?" if person else "")
    out = db.execute(q, (person,) if person else ()).fetchall()
    db.close()
    return out


owner, admin, member, operator = (client("owner", "owner"), client("priya", "admin"),
                                  client("omar", "member"), client(None, "operator"))

print("── folded sections, per person ──")
r = owner.get("/api/ui-prefs")
ck("GET starts empty", r.status_code == 200 and r.json()["prefs"] == {"sidebar.collapsed": []}, r.text)
before = len(rows())
r = owner.put("/api/ui-prefs/sidebar.collapsed", json={"value": ["cat-1", "_channels", "cat-1"]})
ck("PUT stores it, deduplicated", r.status_code == 200 and r.json()["prefs"]["sidebar.collapsed"] == ["cat-1", "_channels"],
   r.text)
ck("one row more in the ledger", len(rows()) - before == 1, rows())
ck("the next GET returns it", owner.get("/api/ui-prefs").json()["prefs"]["sidebar.collapsed"] == ["cat-1", "_channels"])
owner.put("/api/ui-prefs/sidebar.collapsed", json={"value": ["cat-2"]})
ck("a second PUT updates the same row", len(rows()) - before == 1
   and json.loads(rows("owner")[0][2]) == ["cat-2"], rows())

r = member.get("/api/ui-prefs")
ck("another person sees only their own (empty) prefs",
   r.status_code == 200 and r.json()["prefs"]["sidebar.collapsed"] == [], r.text)
member.put("/api/ui-prefs/sidebar.collapsed", json={"value": ["x"]})
ck("their write leaves the first person's row alone", json.loads(rows("owner")[0][2]) == ["cat-2"]
   and json.loads(rows("omar")[0][2]) == ["x"], rows())

n = len(rows())
r1 = owner.put("/api/ui-prefs/theme.colour", json={"value": "red"})
r2 = owner.put("/api/ui-prefs/sidebar.collapsed", json={"value": "cat-1"})
r3 = owner.put("/api/ui-prefs/sidebar.collapsed", json={"value": ["y" * 41]})
ck("unknown key 404, bad values 422", (r1.status_code, r2.status_code, r3.status_code) == (404, 422, 422),
   [r1.status_code, r2.status_code, r3.status_code])
ck("and nothing was written", len(rows()) == n and json.loads(rows("owner")[0][2]) == ["cat-2"], rows())
ck("operator access is refused", operator.get("/api/ui-prefs").status_code == 403
   and operator.put("/api/ui-prefs/sidebar.collapsed", json={"value": []}).status_code == 403)

accounts.erase_account("omar")
ck("erasing an account removes its prefs (and only its)", rows("omar") == [] and len(rows("owner")) == 1, rows())
accounts.add("omar", "member")

print("── channels: admin-only create, then add people ──")
refused = threads.bump_counter("channel_create_refused", 0)
r = member.post("/api/threads", json={"name": "Elm St"})
ck("member create is 403", r.status_code == 403, r.text)
ck("channel_create_refused moved by one", threads.bump_counter("channel_create_refused", 0) - refused == 1)
r = admin.post("/api/threads", json={"name": "Elm St"})
tid = r.json()["thread"]["thread_id"] if r.status_code == 201 else None
ck("admin create is 201", r.status_code == 201, r.text)
m = admin.get(f"/api/threads/{tid}/members").json()["members"] if tid else []
ck("the admin is the only member at first", [x["person_key"] for x in m] == ["priya"], m)
ck("a member cannot add people", member.post(f"/api/threads/{tid}/members", json={"person_key": "omar"}).status_code == 403)
r = admin.post(f"/api/threads/{tid}/members", json={"person_key": "omar"})
ck("the admin adds Omar", r.status_code == 201 and {"priya", "omar"} == {x["person_key"] for x in r.json()["members"]},
   r.text)

print("── web and iOS ──")
web = {n: (env.APP / "frontend/src" / n).read_text(encoding="utf-8")
       for n in ("App.tsx", "jm/Sidebar/Sidebar.tsx", "jm/MembersSheet/MembersSheet.tsx", "screens/Ask.tsx",
                 "screens/Settings.tsx")}
ck("web sidebar folds sections and its headers are larger",
   "onToggleSection" in web["jm/Sidebar/Sidebar.tsx"] and "aria-expanded={!collapsed}" in web["jm/Sidebar/Sidebar.tsx"]
   and "text-jm-label font-semibold text-jm-fg" in web["jm/Sidebar/Sidebar.tsx"]
   and "putUiPref('sidebar.collapsed', next)" in web["App.tsx"])
ck("web nav: Members and Approvals first for managers",
   "...(manager ? [{ id: 'members', label: 'Members', icon: 'members' as const }, approvalsItem] : [])," in web["App.tsx"])
ck("web: a new channel opens on add-people with Done; Team moved to Members",
   "setJustCreated(created.thread_id)" in web["App.tsx"] and "onDone" in web["jm/MembersSheet/MembersSheet.tsx"]
   and "defaultAdding={!!startAdding || membersAdding}" in web["screens/Ask.tsx"] and "<Team role" not in web["screens/Settings.tsx"]
   and "<Team role" in web["App.tsx"])
shell = (env.APP / "ios/JarvisApp/JarvisApp/Screens/ShellView.swift").read_text(encoding="utf-8")
chat = (env.APP / "ios/JarvisApp/JarvisApp/Screens/ChatScreen.swift").read_text(encoding="utf-8")
settings = (env.APP / "ios/JarvisApp/JarvisApp/Screens/SettingsScreen.swift").read_text(encoding="utf-8")
ck("iOS: folding sections saved to the server, Members first, add-people with Done",
   "setSidebarCollapsed(next)" in shell and "items.append(NavItem(id: .members" in shell
   and "justCreated = created.threadId" in shell and 'JMButton("Done"' in chat
   and "struct MembersScreen" in settings and "                    TeamSection()\n                    ChannelsSection()" not in settings)

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
