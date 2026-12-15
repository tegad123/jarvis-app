#!/usr/bin/env python3
"""The email Yamin writes in Ask Yamin: shown under the reply with Send and Edit,
and a reply stays in its thread (Yamin phase one, PR 4).

Runs the agent tool (scripts/hermes_plugin/jarvis/run_action.py draft_email)
into the real POST /api/broker/google/person route with a real actor reference
(app/actor_refs.py), the real gate, approvals and platform_store SQL against a
throwaway Postgres cluster (the real alembic migration), and the card's real
routes through FastAPI's TestClient on app.main with cookies the app's own
serializer signs. Inside the tasks box (docs/tasks/env.py).

Stand-ins, each answering only what the real one answers:
- Gmail (broker._execute): messages.send -> {id, threadId, labelIds};
- the tool's read of the email answered (users.messages.get, format metadata)
  -> {id, threadId, payload.headers};
- the person's Google connection status -> {"status": "connected"};
- the skills' send gate for a filed send_email -> gated_send's own result shape.

Proves:
- a held send from a chat turn asks for the email card on that turn; the tool
  tells the model the card is there; nothing reaches Gmail;
- the card is drawn for the owner, not for another member (saved actions and
  GET both);
- a reply names In-Reply-To, the References chain, the thread and "Re:";
- Edit replaces the draft, keeps the thread, bumps rev, writes an `edited`
  ledger row; a stale rev is 409; a recipient outside the boundary is 403;
- Send with a stale rev is 409 and sends nothing; Send with the shown rev sends
  exactly the edited email once, in its thread, from the person's own Gmail;
  a second Send is 409;
- a member's email: they see and edit it, cannot send it (403), the owner can;
- an approved filed send_email hands thread_id, In-Reply-To and References to
  the send gate.

--canary-rev:  the revision guard is off; the stale-send check must FAIL.
--canary-card: the card is never asked for; the card check must FAIL.

No network, no tenant, never :8700/:8710.
"""
import base64
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from email import message_from_bytes
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "tasks"))
import env  # noqa: E402

env.apply()
env.reset()
os.environ["HERMES_HOME"] = str(env.BOX)
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"), "JARVIS_SENTINEL_MODE": "enforce",
                   "JARVIS_SWITCH_SENTINEL": "on", "JARVIS_SWITCH_BROKER": "on", "JARVIS_ALLOW_WRITES": "1",
                   "APP_SESSION_SECRET": "verify-email-card-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "API_SERVER_KEY": "verify-email-card-broker-key"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "email-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "email-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
_rt = json.loads(RUNTIME.read_text())
_rt.setdefault("safety", {})["outbound_recipient_suffix"] = ".example"
_rt.setdefault("client", {})["timezone"] = "America/Chicago"
RUNTIME.write_text(json.dumps(_rt))

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="email-card-pg-"))
shutil.chown(PG_DIR, "postgres", "postgres")
os.chmod(PG_DIR, 0o700)


def as_postgres(*cmd):
    subprocess.run(["runuser", "-u", "postgres", "--", *map(str, cmd)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


as_postgres(PG_BIN / "initdb", "-D", PG_DIR / "data", "-A", "trust", "-U", "postgres")
as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-w", "-l", PG_DIR / "log",
            "-o", f"-k {PG_DIR} -c listen_addresses=''", "start")



def stop_pg():
    try:
        as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-m", "immediate", "stop")
    finally:
        shutil.rmtree(PG_DIR, ignore_errors=True)


ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


try:
    from alembic import command
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", str(env.APP / "app" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"postgresql+psycopg://postgres@/postgres?host={PG_DIR}")
    command.upgrade(cfg, "head")
    os.environ["JARVIS_PG_DSN"] = f"host={PG_DIR} dbname=postgres user=postgres"

    from fastapi.testclient import TestClient  # noqa: E402
    from app import accounts, actor_refs, agent_status, approvals, auth, broker, config  # noqa: E402
    from app import email_drafts, google_connection, member_access, platform_db  # noqa: E402
    import app.platform_store as store  # noqa: E402
    import app.main as main  # noqa: E402
    import tenant_config  # noqa: E402
    tenant_config.reset_cache()
    env.assert_isolated()
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")

    # The agent tool needs a skills tree with _shared/app_broker.py; the verify
    # fixture's predates it. Only BrokerError is used from it: Google is replaced below.
    tool_skills = os.environ.get("VERIFY_SKILLS_ROOT", "/root/jarvis-skills-platform")
    if not (Path(tool_skills) / "_shared" / "app_broker.py").exists():
        sys.exit(f"REFUSING: set VERIFY_SKILLS_ROOT to a jarvis-skills checkout (no app_broker.py in {tool_skills})")
    saved_root = os.environ["JARVIS_SKILLS_ROOT"]
    os.environ["JARVIS_SKILLS_ROOT"] = tool_skills
    spec = importlib.util.spec_from_file_location(
        "run_action", env.APP / "scripts" / "hermes_plugin" / "jarvis" / "run_action.py")
    ra = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ra)
    os.environ["JARVIS_SKILLS_ROOT"] = saved_root

    sends = []

    def fake_execute(api, version, method, params, klass, person=None):
        if method == "users.messages.send":
            sends.append({"params": json.loads(json.dumps(params)), "person": person})
            return {"result": {"id": f"gm{len(sends)}", "threadId": (params.get("body") or {}).get("threadId")
                               or f"th-new{len(sends)}", "labelIds": ["SENT"]}}
        return {"result": {}}

    broker._execute = fake_execute
    google_connection.person_status = lambda person: {"status": "connected"}
    for key, role in (("owner", "owner"), ("omar", "member")):
        if not accounts.get(key):
            accounts.add(key, role)
    if "--canary-card" in sys.argv:
        actor_refs.request_action = lambda ref, action: False
    if "--canary-rev" in sys.argv:
        email_drafts.rev_of = lambda row: 0
        _resolve = store.resolve_approval
        store.resolve_approval = lambda *a, rev=None, **k: _resolve(*a, **k)

    from starlette.requests import Request  # noqa: E402
    import asyncio  # noqa: E402

    def person_route(ref, method, params):
        body = json.dumps({"api": "gmail", "version": "v1", "method": method, "params": params,
                           "ref": ref}).encode()
        headers = [(b"authorization", f"Bearer {os.environ['API_SERVER_KEY']}".encode()),
                   (b"content-type", b"application/json"), (b"x-jarvis-run", b"run-email-verify"),
                   (b"x-jarvis-skill", b"jarvis")]
        scope = {"type": "http", "method": "POST", "path": "/api/broker/google/person", "headers": headers,
                 "client": ("127.0.0.1", 50000), "query_string": b""}

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        res = asyncio.run(broker.post_google_person(Request(scope, receive)))
        if hasattr(res, "status_code"):
            return res.status_code, json.loads(res.body)
        return 200, res

    ANSWERED = {"id": "m-answered", "threadId": "th-77", "payload": {"headers": [
        {"name": "Message-ID", "value": "<m1@mail.client.example>"},
        {"name": "References", "value": "<m0@mail.client.example>"},
        {"name": "Subject", "value": "Showing Saturday"}]}}

    def tool(ref, args):
        def google(api, version, method, params):
            if method == "users.messages.get":
                return {"result": ANSWERED if params.get("id") == "m-answered" else {"id": params.get("id"),
                                                                                      "payload": {"headers": []}}}
            st, body = person_route(ref, method, params)
            if st != 200:
                raise ra.app_broker.BrokerError(st, body)
            return body
        ra.google = google
        ra.actor = lambda t, target: True
        ra.bump = lambda name: None
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ra.draft_email(args)
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def client(person, role):
        c = TestClient(main.app, raise_server_exceptions=False)
        c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
            {"sid": f"s-{person}", "iat": int(time.time()), "person_key": person, "role": role}))
        c.headers.update({"Origin": "http://testserver"})
        return c

    OWNER, OMAR = client("owner", "owner"), client("omar", "member")

    def mime(aid):
        row = store.get_approval(aid)
        raw = row["action_json"]["params"]["body"]["raw"]
        return message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))), row

    def outcomes():
        with platform_db.connect() as c:
            return {r["outcome"]: r["n"] for r in
                    c.execute("SELECT outcome, count(*) AS n FROM actions GROUP BY outcome").fetchall()}

    print("── a held send from a chat turn asks for the email card ──")
    ref = actor_refs.mint("owner", "th-email-1", "owner")
    said = tool(ref, {"to": "buyer@client.example", "subject": "Thursday walkthrough",
                      "body": "Hi Sam, does Thursday at 4 work?"})
    pending = [r for r in store.list_approvals() if r["status"] == "pending"]
    aid = pending[0]["id"] if pending else ""
    ck("held: one pending approval, nothing reached Gmail", len(pending) == 1 and not sends, [len(pending), sends])
    ck("the card is asked for on this turn and the tool says it is there",
       email_drafts.action_for(aid) in actor_refs.actions(ref) and said.get("say") == ra.EMAIL_CARD_SAY,
       [actor_refs.actions(ref), said])
    saved = [email_drafts.action_for(aid)]
    ck("saved card: drawn for the owner, not for another member",
       agent_status.live_actions(saved, "owner", "owner") == [
           {"action": "email", "approval_id": aid, "label": agent_status.ACTION_LABELS["email"]}]
       and agent_status.live_actions(saved, "member", "omar") == [])
    got = OWNER.get(f"/api/approvals/{aid}/email")
    ck("GET: the owner sees the email, can send it, rev 0; omar gets 404",
       got.status_code == 200 and got.json()["to"] == "buyer@client.example" and got.json()["can_send"]
       and got.json()["rev"] == 0 and OMAR.get(f"/api/approvals/{aid}/email").status_code == 404, got.text[:300])

    print("── a reply stays in its thread ──")
    ref2 = actor_refs.mint("owner", "th-email-2", "owner")
    tool(ref2, {"to": "sam@client.example", "subject": "", "body": "Saturday at 10 works.",
                "reply_to_id": "m-answered"})
    reply_id = next(r["id"] for r in store.list_approvals() if r["status"] == "pending" and r["id"] != aid)
    m, row = mime(reply_id)
    ck("In-Reply-To, the References chain, Re: subject and the thread",
       m["In-Reply-To"] == "<m1@mail.client.example>"
       and m["References"] == "<m0@mail.client.example> <m1@mail.client.example>"
       and m["Subject"] == "Re: Showing Saturday" and row["action_json"]["params"]["body"].get("threadId") == "th-77",
       dict(m.items()))

    print("── edit ──")
    before = outcomes().get("edited", 0)
    e = OWNER.patch(f"/api/approvals/{reply_id}/email", json={
        "rev": 0, "to": "sam@client.example", "cc": "", "subject": "Re: Showing Saturday",
        "body": "Saturday at 11 is better for me."})
    m, row = mime(reply_id)
    ck("edited: new body, thread kept, rev 1, one `edited` ledger row",
       e.status_code == 200 and e.json()["rev"] == 1 and "11 is better" in e.json()["body"]
       and m["In-Reply-To"] == "<m1@mail.client.example>" and "<m0@mail.client.example>" in m["References"]
       and row["action_json"]["params"]["body"].get("threadId") == "th-77" and outcomes().get("edited", 0) == before + 1,
       [e.status_code, e.text[:200]])
    stale = OWNER.patch(f"/api/approvals/{reply_id}/email", json={
        "rev": 0, "to": "sam@client.example", "cc": "", "subject": "x", "body": "y"})
    outside = OWNER.patch(f"/api/approvals/{reply_id}/email", json={
        "rev": 1, "to": "someone@realcompany.com", "cc": "", "subject": "x", "body": "y"})
    ck("a stale rev is 409; a recipient outside the boundary is 403; neither changed it",
       stale.status_code == 409 and outside.status_code == 403 and email_drafts.rev_of(store.get_approval(reply_id)) == 1
       and "11 is better" in OWNER.get(f"/api/approvals/{reply_id}/email").json()["body"],
       [stale.status_code, outside.status_code])

    print("── send ──")
    n0 = len(sends)
    s_stale = OWNER.post(f"/api/approvals/{reply_id}/email/send", json={"rev": 0})
    ck("Send with a stale rev is 409 and sends nothing",
       s_stale.status_code == 409 and len(sends) == n0 and store.get_approval(reply_id)["status"] == "pending",
       [s_stale.status_code, len(sends) - n0])
    if store.get_approval(reply_id)["status"] == "pending":
        s = OWNER.post(f"/api/approvals/{reply_id}/email/send", json={"rev": 1})
    else:
        s = s_stale
    sent = sends[-1] if len(sends) > n0 else {}
    sm = message_from_bytes(base64.urlsafe_b64decode(sent["params"]["body"]["raw"] + "==")) if sent else {}
    ck("Send: exactly the edited email, once, in its thread, from the owner's Gmail",
       s.status_code == 200 and s.json().get("sent") is True and len(sends) == n0 + 1 and sent.get("person") == "owner"
       and sent["params"]["body"].get("threadId") == "th-77" and sm.get("In-Reply-To") == "<m1@mail.client.example>"
       and "11 is better" in str(sm.get_payload(decode=True) or b""), [s.status_code, s.text[:300]])
    again = OWNER.post(f"/api/approvals/{reply_id}/email/send", json={"rev": 1})
    ck("a second Send is 409 and sends nothing", again.status_code == 409 and len(sends) == n0 + 1, again.status_code)

    print("── a member's email: they edit, the owner sends ──")
    member_access.on = lambda: True
    ref3 = actor_refs.mint("omar", "th-email-3", "member")
    said = tool(ref3, {"to": "lee@client.example", "subject": "Docs", "body": "Here are the docs."})
    mid = next(r["id"] for r in store.list_approvals() if r["status"] == "pending" and r["id"] != aid)
    mine = OMAR.get(f"/api/approvals/{mid}/email").json()
    ck("omar sees it, waiting for the owner; the tool says so",
       mine.get("can_send") is False and mine.get("waiting_for_owner") is True and mine.get("can_edit") is True
       and said.get("say") == ra.EMAIL_CARD_OWNER_SAY, [mine, said])
    o_send = OMAR.post(f"/api/approvals/{mid}/email/send", json={"rev": 0})
    o_edit = OMAR.patch(f"/api/approvals/{mid}/email", json={
        "rev": 0, "to": "lee@client.example", "cc": "", "subject": "Docs", "body": "Here are the signed docs."})
    ck("omar cannot send (403) and can edit (200)", o_send.status_code == 403 and o_edit.status_code == 200,
       [o_send.status_code, o_edit.status_code])
    n1 = len(sends)
    w_send = OWNER.post(f"/api/approvals/{mid}/email/send", json={"rev": 1})
    ck("the owner sends it from omar's own Gmail, as edited",
       w_send.status_code == 200 and len(sends) == n1 + 1 and sends[-1]["person"] == "omar"
       and "signed docs" in base64.urlsafe_b64decode(sends[-1]["params"]["body"]["raw"] + "==").decode(),
       [w_send.status_code, w_send.text[:200]])

    print("── a filed send_email keeps its thread at the send gate ──")
    gate_calls = []

    class FakeGate:
        @staticmethod
        def create_approval_token(to, subject, body):
            return "tok"

        @staticmethod
        def gated_send(**kw):
            gate_calls.append(kw)
            return {"sent": True, "blocked": False, "reason": "approved", "token": "tok"}

    approvals._send_gate = lambda: FakeGate
    fid = store.create_approval(origin="producer", user_id="owner", kind="action", skill="owner-email",
                                summary="Reply to Sam about Saturday", action={
                                    "action": "send_email", "to": "sam@client.example", "subject": "Re: Saturday",
                                    "body": "See you then.", "thread_id": "th-77",
                                    "in_reply_to": "<m1@mail.client.example>",
                                    "references": "<m0@mail.client.example> <m1@mail.client.example>"},
                                reason="filed by a skill")
    approvals.decide(fid, approvals.APPROVED, "owner")
    kw = gate_calls[-1] if gate_calls else {}
    ck("gated_send gets thread_id, in_reply_to and references as filed",
       kw.get("thread_id") == "th-77" and kw.get("in_reply_to") == "<m1@mail.client.example>"
       and kw.get("references") == "<m0@mail.client.example> <m1@mail.client.example>", kw)
finally:
    stop_pg()

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
