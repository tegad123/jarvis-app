#!/usr/bin/env python3
"""Approvals is the owner's and admins' page, server side as well as in the
sidebar. A member never has it, even when something of theirs is waiting;
the browser window still shows a person their own sign-in asks.

Runs the real routes on app.main through FastAPI's TestClient, the real
approvals store on a scratch Postgres ledger and the real tasks store, inside
the tasks box (docs/tasks/env.py). Sessions are cookies signed by the app's
own serializer. No stand-ins.

Proves:
- owner and admin GET /api/approvals: 200 (the owner sees the tenant's
  item); a member: 403, approvals_member_refused moves, even with a browser
  ask of their own pending (the presence half: that ask exists and the owner
  can see it);
- GET /api/approvals?kind=browser: the member gets their own browser ask and
  nothing else (not the tenant's item, not the admin's ask);
- a member deciding the tenant's item: 403 and the row stays pending; the
  member declining their own browser ask: 200, rejected;
- GET/POST /api/tasks/review: member 403, owner 200;
- web and iOS: no Approvals nav for members, routing to it refused, the
  pending count asked for by managers only, the browser window asks
  kind=browser.

--canary-member-queue: the member check is skipped server side; the
                       "member 403" check must FAIL.

No network, no tenant, never :8700/:8710.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
env.reset()
os.environ["HERMES_HOME"] = str(env.BOX)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"),
                   "APP_SESSION_SECRET": "verify-approvals-admin-only-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "JARVIS_SWITCH_SENTINEL": "on",
                   "JARVIS_SENTINEL_MODE": "enforce"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident["people"]["owner"] = dict(_ident["people"]["dana"], role="owner", email="owner@verify.example")
(env.BOX / "admin-only-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "admin-only-identity.json")

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="admin-only-pg-"))
shutil.chown(PG_DIR, "postgres", "postgres")
os.chmod(PG_DIR, 0o700)


def as_postgres(*cmd):
    subprocess.run(["runuser", "-u", "postgres", "--", *map(str, cmd)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


as_postgres(PG_BIN / "initdb", "-D", PG_DIR / "data", "-A", "trust", "-U", "postgres")
as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-w", "-l", PG_DIR / "log",
            "-o", f"-k {PG_DIR} -c listen_addresses=''", "start")

code = 1
try:
    from alembic import command
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", str(env.APP / "app" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"postgresql+psycopg://postgres@/postgres?host={PG_DIR}")
    command.upgrade(cfg, "head")
    os.environ["JARVIS_PG_DSN"] = f"host={PG_DIR} dbname=postgres user=postgres"

    from fastapi.testclient import TestClient  # noqa: E402
    from app import accounts, auth, config, platform_db, threads  # noqa: E402
    from app import platform_store as store  # noqa: E402
    import app.main as main  # noqa: E402

    env.assert_isolated()
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")
    if not str(accounts.DB_PATH).startswith(str(env.BOX)):
        sys.exit(f"REFUSING: accounts.db resolved outside the box: {accounts.DB_PATH}")
    if "--canary-member-queue" in sys.argv:
        main._approvals_manager = lambda sess: None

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

    owner, admin, member = client("owner", "owner"), client("priya", "admin"), client("omar", "member")

    tenant = store.create_approval(origin="producer", user_id="owner", kind="action", skill="owner-email",
                                   summary="Email to the lender", action={"type": "email", "to": "lou@lender.example"},
                                   action_class="external_send", reason="outbound")
    mine = store.create_approval(origin="broker", user_id="omar", kind="action", skill="browser",
                                 summary="Sign in to zillow.com", action={"type": "browser_read", "site": "zillow.com"})
    theirs = store.create_approval(origin="broker", user_id="priya", kind="action", skill="browser",
                                   summary="Sign in to redfin.com", action={"type": "browser_read", "site": "redfin.com"})

    print("── the queue ──")
    r = owner.get("/api/approvals")
    ids = {a["id"] for a in r.json().get("approvals", [])} if r.status_code == 200 else set()
    ck("owner: 200, sees the tenant's item and the member's pending browser ask", r.status_code == 200
       and tenant in ids and mine in ids, [r.status_code, ids])
    ck("admin: 200", admin.get("/api/approvals").status_code == 200)
    c0 = threads.bump_counter("approvals_member_refused", 0)
    r = member.get("/api/approvals")
    ck("member: 403 even with their own ask waiting", r.status_code == 403, [r.status_code, r.text[:200]])
    ck("approvals_member_refused moved by one", threads.bump_counter("approvals_member_refused", 0) - c0 == 1)

    print("── the browser window ──")
    r = member.get("/api/approvals?kind=browser")
    got = [a["id"] for a in r.json().get("approvals", [])] if r.status_code == 200 else None
    ck("member, kind=browser: only their own ask", r.status_code == 200 and got == [mine], [r.status_code, got])
    r = admin.get("/api/approvals?kind=browser")
    got = [a["id"] for a in r.json().get("approvals", [])] if r.status_code == 200 else None
    ck("admin, kind=browser: only their own ask", r.status_code == 200 and got == [theirs], [r.status_code, got])
    ck("any other kind is 422", member.get("/api/approvals?kind=email").status_code == 422)

    print("── deciding ──")
    r = member.post(f"/api/approvals/{tenant}", json={"decision": "approve"})
    ck("member deciding the tenant's item: 403", r.status_code == 403, [r.status_code, r.text[:200]])
    ck("and it stays pending", store.get_approval(tenant)["status"] == "pending")
    r = member.post(f"/api/approvals/{mine}", json={"decision": "reject"})
    ck("member declining their own browser ask: 200, rejected", r.status_code == 200
       and store.get_approval(mine)["status"] == "rejected", [r.status_code, r.text[:200]])
    r = member.post(f"/api/approvals/{theirs}", json={"decision": "reject"})
    ck("member deciding someone else's browser ask: 403", r.status_code == 403
       and store.get_approval(theirs)["status"] == "pending", r.status_code)

    print("── tasks waiting for review ──")
    ck("member GET /api/tasks/review: 403", member.get("/api/tasks/review").status_code == 403)
    ck("member POST /api/tasks/x/review: 403",
       member.post("/api/tasks/tk_none/review", json={"decision": "keep"}).status_code == 403)
    ck("owner GET /api/tasks/review: 200", owner.get("/api/tasks/review").status_code == 200)

    print("── web and iOS ──")
    app_tsx = (env.APP / "frontend/src/App.tsx").read_text(encoding="utf-8")
    bw = (env.APP / "frontend/src/components/BrowserWindow.tsx").read_text(encoding="utf-8")
    shell = (env.APP / "ios/JarvisApp/JarvisApp/Screens/ShellView.swift").read_text(encoding="utf-8")
    chat = (env.APP / "ios/JarvisApp/JarvisApp/Screens/ChatScreen.swift").read_text(encoding="utf-8")
    ck("web: no Approvals for members, routing refused, count asked by managers only",
       "!manager && pending > 0" not in app_tsx and "(id === 'members' || id === 'approvals') && !manager" in app_tsx
       and "if (structureOnly || !manager) return" in app_tsx
       and "...(manager ? [{ id: 'members', label: 'Members', icon: 'members' as const }, approvalsItem] : [])," in app_tsx)
    ck("web: the browser window asks kind=browser", "getApprovals('browser')" in bw)
    ck("iOS: no Approvals for members, routing refused, count and chat banner managers only",
       "} else if pending > 0 {" not in shell and "(id == .members || id == .approvals) && !manager" in shell
       and 'if role == "operator" || !manager { return }' in shell
       and "if model.isManager, let queue = try? await model.client.approvals()" in chat)

    print(f"\n{sum(ok)}/{len(ok)} passed")
    code = 0 if ok and all(ok) else 1
finally:
    as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-m", "immediate", "stop")
    shutil.rmtree(PG_DIR, ignore_errors=True)
sys.exit(code)
