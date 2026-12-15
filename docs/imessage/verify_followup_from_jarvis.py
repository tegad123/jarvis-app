#!/usr/bin/env python3
"""The texts-awaiting-reply reminder sent from Jarvis's mailbox
(text_followup.send_from: assistant) instead of the person's own Gmail.

Runs the real text_followup.send_now and broker.send_reminder_from_assistant /
send_to_self, the real Sentinel policy read and the real Postgres actions
ledger (a scratch cluster, alembic head), inside the tasks box
(docs/tasks/env.py). Google is faked at broker._execute, the one place the
broker calls Google: it records which mailbox (person=None is the assistant
mailbox, person=<key> is that person's own Google) and returns what the real
call returns ({"result": {...}}).

Proves:
- send_from absent: the old path. One send through dana's own Google, From and
  To her own address;
- send_from assistant: one send through the assistant mailbox, From the
  mailbox, To dana's account address and nobody else; one executed actions
  row (skill text-followup, assistant_reminder); broker_reminder_sent and
  text_followup_sent each move by one; her own Google is never called;
- it still sends when her own Google is disconnected;
- the mailbox disconnected: not_connected, no send, no executed row;
- a person with no address: no_address, no send, counter moves;
- practice mode: no send, a shadowed row;
- a bad send_from falls back to her own Gmail and says so (counter);
- the Settings card (GET /api/imessage/status) says the reminder goes to her
  address from the mailbox; "email me now" (POST /api/imessage/reminder/email)
  sends from the mailbox even with her own send switch off, which still
  refuses it on the old path;
- the provisioner writes send_from and refuses a bad value.

--canary-own-gmail: the assistant path is wired to send_to_self; "through the
                    assistant mailbox" must FAIL.

No network, no tenant, never :8700/:8710.
"""
import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from email import message_from_bytes
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
env.reset()
os.environ["HERMES_HOME"] = str(env.BOX)
os.environ.update({"APP_SESSION_SECRET": "verify-followup-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver"})
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"), "JARVIS_SENTINEL_MODE": "enforce",
                   "JARVIS_SWITCH_SENTINEL": "on", "JARVIS_SWITCH_BROKER": "on", "JARVIS_ALLOW_WRITES": "1"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
from cryptography.fernet import Fernet  # noqa: E402
os.environ["APP_GOOGLE_TOKEN_KEY"] = Fernet.generate_key().decode()
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="followup-pg-"))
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

    from app import accounts, broker, google_connection, platform_db, text_followup, threads  # noqa: E402
    import tenant_config  # noqa: E402
    env.assert_isolated()
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")
    if "--canary-own-gmail" in sys.argv:
        broker.send_reminder_from_assistant = broker.send_to_self

    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    def ctr(name):
        return threads.bump_counter(name, 0)

    def setting(followup):
        c = json.loads(json.dumps(BASE_RUNTIME))
        c.setdefault("app", {}).pop("text_followup", None)
        if followup is not None:
            c["app"]["text_followup"] = followup
        c.setdefault("client", {})["timezone"] = "America/Chicago"
        RUNTIME.write_text(json.dumps(c))
        tenant_config.reset_cache()

    def rows():
        with platform_db.connect() as c:
            return c.execute("SELECT outcome, skill, detail FROM actions WHERE skill = 'text-followup' "
                             "ORDER BY id").fetchall()

    MAILBOX = "assistant@testco.example.com"
    DANA = "dana@testco.example.com"
    mailbox = {"status": google_connection.STATUS_CONNECTED, "google_email": MAILBOX}
    google_connection.status_public = lambda: dict(mailbox, connected_at=None, refreshed_at=None)
    own = {"dana": True}
    google_connection.person_status = lambda person: {
        "status": google_connection.STATUS_CONNECTED if own.get(person) else google_connection.STATUS_DISCONNECTED,
        "google_email": f"{person}@testco.example.com" if own.get(person) else None,
        "connected_at": None, "refreshed_at": None}
    calls = []

    def fake_execute(api, version, method, params, klass, person=None):
        calls.append({"method": method, "params": params, "person": person})
        if method == "users.messages.send":
            return {"result": {"id": f"gm{len(calls)}", "threadId": f"th{len(calls)}", "labelIds": ["SENT"]}}
        raise AssertionError(f"unexpected Google call {api}.{method}")

    broker._execute = fake_execute

    def headers(call):
        m = message_from_bytes(base64.urlsafe_b64decode(call["params"]["body"]["raw"]))
        return {"From": m["From"], "To": m["To"], "Cc": m["Cc"], "Bcc": m["Bcc"], "Subject": m["Subject"]}

    accounts.add("dana", "owner")
    accounts.set_email("dana", DANA)
    accounts.add("omar", "member")
    with accounts._ensure() as conn:
        conn.execute("UPDATE accounts SET email = NULL WHERE person_key = 'omar'")

    print("── send_from absent: her own Gmail, as before ──")
    setting({"enabled": True})
    n = len(calls)
    out = text_followup.send_now("dana")
    new = calls[n:]
    ck("sent once, through dana's own Google", out["result"] == "sent" and len(new) == 1 and new[0]["person"] == "dana",
       [out, [c["person"] for c in new]])
    h = headers(new[0]) if new else {}
    ck("From and To her own address", h.get("From") == DANA and h.get("To") == DANA, h)

    print("── send_from assistant: from Jarvis's mailbox ──")
    setting({"enabled": True, "send_from": "assistant"})
    n, r0 = len(calls), len(rows())
    c_sent, c_fu = ctr("broker_reminder_sent"), ctr("text_followup_sent")
    out = text_followup.send_now("dana")
    new = calls[n:]
    ck("sent once, through the assistant mailbox (person=None)",
       out["result"] == "sent" and len(new) == 1 and new[0]["person"] is None, [out, [c["person"] for c in new]])
    h = headers(new[0]) if new else {}
    ck("From the mailbox, To dana and nobody else", h.get("From") == MAILBOX and h.get("To") == DANA
       and not h.get("Cc") and not h.get("Bcc"), h)
    ck("the subject is the reminder's", "text" in (h.get("Subject") or "").lower()
       or "caught up" in (h.get("Subject") or "").lower(), h.get("Subject"))
    added = rows()[r0:]
    ck("ledger: allowed then executed, skill text-followup, marked assistant_reminder",
       [r["outcome"] for r in added] == ["allowed", "executed"]
       and all((r["detail"] or {}).get("assistant_reminder") is True for r in added), added)
    ck("broker_reminder_sent and text_followup_sent each moved by one",
       ctr("broker_reminder_sent") - c_sent == 1 and ctr("text_followup_sent") - c_fu == 1)

    own["dana"] = False
    n = len(calls)
    out = text_followup.send_now("dana")
    ck("still sends when her own Google is disconnected",
       out["result"] == "sent" and len(calls) - n == 1 and calls[-1]["person"] is None, out)
    own["dana"] = True

    mailbox["status"] = google_connection.STATUS_DISCONNECTED
    n, r0 = len(calls), len(rows())
    out = text_followup.send_now("dana")
    ck("mailbox disconnected: not_connected, no send, no row",
       out["result"] == "not_connected" and len(calls) == n and len(rows()) == r0, out)
    mailbox["status"] = google_connection.STATUS_CONNECTED

    n, c0 = len(calls), ctr("broker_reminder_no_address")
    out = text_followup.send_now("omar")
    ck("no address on file: no_address, no send, counter moved",
       out["result"] == "no_address" and len(calls) == n and ctr("broker_reminder_no_address") - c0 == 1, out)

    os.environ["JARVIS_SENTINEL_MODE"] = "shadow"
    n, r0 = len(calls), len(rows())
    out = text_followup.send_now("dana")
    os.environ["JARVIS_SENTINEL_MODE"] = "enforce"
    ck("practice mode: no send, one shadowed row",
       out["result"] == "shadowed" and len(calls) == n and [r["outcome"] for r in rows()[r0:]] == ["shadowed"], out)

    setting({"enabled": True, "send_from": "jarvis"})
    n, c0 = len(calls), ctr("text_followup_send_from_invalid")
    out = text_followup.send_now("dana")
    ck("a bad send_from falls back to her own Gmail and counts it",
       out["result"] == "sent" and calls[-1]["person"] == "dana" and ctr("text_followup_send_from_invalid") > c0, out)

    print("── Settings ──")
    import time  # noqa: E402
    from fastapi.testclient import TestClient  # noqa: E402
    from app import auth, config  # noqa: E402
    import app.main as main  # noqa: E402
    accounts.set_email("omar", "omar@testco.example.com")

    def web_as(person, role):
        c = TestClient(main.app, raise_server_exceptions=False)
        c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
            {"sid": f"s-{person}", "iat": int(time.time()), "person_key": person, "role": role}))
        c.headers.update({"Origin": "http://testserver"})
        return c

    dana_web, omar_web = web_as("dana", "owner"), web_as("omar", "member")
    setting({"enabled": True, "send_from": "assistant"})
    rem = dana_web.get("/api/imessage/status").json().get("reminder") or {}
    ck("the card: to dana, from the mailbox, send_from assistant",
       rem.get("to") == DANA and rem.get("from") == MAILBOX and rem.get("send_from") == "assistant", rem)
    accounts.set_feature("omar", "send", False, "dana")
    n = len(calls)
    r = omar_web.post("/api/imessage/reminder/email")
    h = headers(calls[-1]) if len(calls) > n else {}
    ck("email me now: 200 with omar's send switch off, one send from the mailbox to omar",
       r.status_code == 200 and len(calls) - n == 1 and calls[-1]["person"] is None
       and h.get("From") == MAILBOX and h.get("To") == "omar@testco.example.com", [r.status_code, r.text, h])
    setting({"enabled": True})
    n = len(calls)
    r = omar_web.post("/api/imessage/reminder/email")
    ck("the old path still refuses with his send switch off, and sends nothing",
       r.status_code == 403 and len(calls) == n, [r.status_code, r.text])

    print("── provisioner ──")
    spec = importlib.util.spec_from_file_location("prov", env.APP / "scripts" / "provision_tenant.py")
    prov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prov)
    try:
        prov.text_followup({"text_followup": {"send_from": "jarvis"}})
        refused = False
    except SystemExit:
        refused = True
    ck("absent is self, assistant is kept, anything else refused",
       prov.text_followup({})["send_from"] == "self"
       and prov.text_followup({"text_followup": {"enabled": True, "send_from": "assistant"}})["send_from"] == "assistant"
       and refused)

    print(f"\n{sum(ok)}/{len(ok)} passed")
    code = 0 if ok and all(ok) else 1
finally:
    as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-m", "immediate", "stop")
    shutil.rmtree(PG_DIR, ignore_errors=True)
sys.exit(code)
