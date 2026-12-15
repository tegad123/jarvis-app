#!/usr/bin/env python3
"""Task emails in the owner's own inbox (app/owner_inbox_watch.py), CC'd mail
included, deduplicated against Jarvis's mailbox intake (app/inbox_watch.py).

Runs the real owner_inbox_watch.tick, the real inbox_watch._handle (Jarvis's
intake, receipt and all), the real tasks store, the real claim table and the
real broker against a scratch Postgres ledger, inside the tasks box
(docs/tasks/env.py). Two stand-ins, each at the edge and each returning only
what the real thing returns:
- Google at broker._execute: two mailboxes, picked by its `person` argument
  (person="owner" is his own grant, None is Jarvis's mailbox); list returns
  {"messages":[{"id","threadId"}]}, get returns Gmail's message shape for the
  format asked (metadata: only the asked headers, no body).
- The model at httpx.post: an Anthropic messages response whose text is the
  JSON the extractor asks for. It records every email it is shown.

Proves:
- off: nothing is read; not connected: nothing read, counter moves;
- first run: a watermark, no list;
- the list asks only for inbox mail after the watermark, outside
  Promotions/Social/Forums/Updates, not from him;
- a client's email that only CCs him and asks him for something makes one
  task: assignee owner, private, source email, source_owner owner;
- mail also addressed to jarvis@, mailing-list mail and automated mail are
  read as headers only, never in full, and never shown to the extractor;
- an FYI makes no task; mail older than the watermark is left alone;
- the same message in both inboxes makes one set of tasks, whichever intake
  reads it first, and Jarvis's receipt says it's already on the list;
- only users.messages.list/get ever run on his grant; a write is refused
  before it reaches Google, with a counter;
- his ledger keeps no subject, sender or body;
- the provisioner block: off by default, refusals.

--canary-no-claim: the claim always says yes; "one set of tasks" must FAIL.

No network, no tenant, never :8700/:8710.
"""
import base64
import importlib.util
import json
import os
import re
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
os.environ.update({"JARVIS_ACCOUNTS_DB": str(env.BOX / "accounts.db"), "JARVIS_SENTINEL_MODE": "enforce",
                   "JARVIS_SWITCH_SENTINEL": "on", "JARVIS_SWITCH_BROKER": "on", "JARVIS_ALLOW_WRITES": "1",
                   "API_SERVER_KEY": "verify-owner-inbox-key"})
(env.BOX / "accounts.db").unlink(missing_ok=True)
(env.BOX / "state" / "jarvis_inbox_log.db").unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "owner-inbox-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "owner-inbox-identity.json")
RUNTIME = Path(os.environ["JARVIS_RUNTIME_CONFIG"])
if not str(RUNTIME).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: runtime.json resolved outside the box: {RUNTIME}")
BASE_RUNTIME = json.loads(RUNTIME.read_text())
_args = sys.argv[1:]
SKILLS = Path(_args[_args.index("--skills") + 1] if "--skills" in _args
              else os.environ.get("JARVIS_SKILLS_CHECKOUT", "") or "/nonexistent")
if not (SKILLS / "_shared" / "tenant_config.py").is_file():
    sys.exit("give the skills checkout: --skills /path or JARVIS_SKILLS_CHECKOUT")
os.environ["JARVIS_SKILLS_ROOT"] = str(SKILLS)

PG_BIN = Path("/usr/lib/postgresql/16/bin")
PG_DIR = Path(tempfile.mkdtemp(prefix="owner-inbox-pg-"))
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

    from app import broker, google_connection, inbox, inbox_watch, owner_inbox_watch, platform_db  # noqa: E402
    from app import tasks_store, threads  # noqa: E402
    import tenant_config  # noqa: E402
    env.assert_isolated()
    if not str(platform_db.dsn()).startswith(f"host={PG_DIR}"):
        sys.exit("REFUSING: the platform database resolved outside the scratch cluster")
    if not str(inbox._ledger_path()).startswith(str(env.BOX)):
        sys.exit("REFUSING: the inbox ledger resolved outside the box")
    if "--canary-no-claim" in sys.argv:
        inbox.claim_mail = lambda key, source, gmail_id: source

    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    def ctr(name):
        return threads.bump_counter(name, 0)

    def setting(watch):
        c = json.loads(json.dumps(BASE_RUNTIME))
        c.setdefault("app", {}).pop("owner_inbox_watch", None)
        if watch is not None:
            c["app"]["owner_inbox_watch"] = watch
        c.setdefault("client", {})["timezone"] = "America/Chicago"
        RUNTIME.write_text(json.dumps(c))
        tenant_config.reset_cache()

    JARVIS = "jarvis@34dev.example.com"
    SPENCER = "spencer@34dev.example.com"
    box = {"status": google_connection.STATUS_CONNECTED, "google_email": JARVIS}
    google_connection.status_public = lambda: dict(box, connected_at=None, refreshed_at=None)
    own = {"status": google_connection.STATUS_DISCONNECTED}
    google_connection.person_status = lambda person: {
        "status": own["status"] if person == "owner" else google_connection.STATUS_DISCONNECTED,
        "google_email": SPENCER if person == "owner" else None, "connected_at": None, "refreshed_at": None}

    def b64(text):
        return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")

    mail = {"owner": {}, None: {}}

    def put(mailbox, gid, headers, body, arrived_ms):
        mail[mailbox][gid] = {"headers": headers, "body": body, "internalDate": str(arrived_ms)}

    calls = []

    def fake_execute(api, version, method, params, klass, person=None):
        calls.append({"method": method, "person": person, "klass": klass, "params": params})
        store = mail.get(person, {})
        if method == "users.messages.list":
            return {"result": {"messages": [{"id": g, "threadId": f"t-{g}"} for g in sorted(store)],
                               "resultSizeEstimate": len(store)}}
        if method == "users.messages.get":
            m = store[params["id"]]
            want = params.get("metadataHeaders")
            hs = [{"name": k, "value": v} for k, v in m["headers"].items()
                  if params.get("format") != "metadata" or k in (want or [])]
            payload = {"mimeType": "text/plain", "headers": hs}
            if params.get("format") != "metadata":
                payload["body"] = {"data": b64(m["body"]), "size": len(m["body"])}
            return {"result": {"id": params["id"], "threadId": f"t-{params['id']}", "labelIds": ["INBOX"],
                               "internalDate": m["internalDate"], "payload": payload, "snippet": m["body"][:60]}}
        if method in ("users.messages.send", "users.messages.modify"):
            return {"result": {"id": f"out{len(calls)}", "labelIds": []}}
        raise AssertionError(f"unexpected Google call {api}.{method}")

    broker._execute = fake_execute

    shown = []

    class FakeResponse:
        def __init__(self, text):
            self._text = text

        def raise_for_status(self):
            return None

        def json(self):
            return {"id": "msg_verify", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
                    "content": [{"type": "text", "text": self._text}], "stop_reason": "end_turn"}

    def fake_post(url, json=None, headers=None, timeout=None):
        text = json["messages"][0]["content"]
        shown.append({"system": json["system"], "text": text})
        tasks = [{"title": t.strip(), "deadline": ""} for t in re.findall(r"TASK:([^\n.]+)", text)]
        return FakeResponse(__import__("json").dumps({"tasks": tasks, "calendar": None}))

    inbox_watch.httpx.post = fake_post

    def owner_calls():
        return [c for c in calls if c["person"] == "owner"]

    def full_reads(gid):
        return [c for c in owner_calls() if c["method"] == "users.messages.get"
                and c["params"].get("id") == gid and c["params"].get("format") == "full"]

    def task_count():
        return len([t for t in tasks_store.list_all() if t.get("source") == "email"]) \
            if hasattr(tasks_store, "list_all") else \
            tasks_store._ensure().execute("SELECT count(*) FROM tasks WHERE source='email'").fetchone()[0]

    print("── off and not connected ──")
    setting(None)
    ck("off: nothing is read", owner_inbox_watch.tick()["result"] == "off" and not owner_calls())
    setting({"enabled": True})
    c0 = ctr("owner_inbox_not_connected")
    ck("not connected: nothing read, counter moved",
       owner_inbox_watch.tick()["result"] == "not_connected" and not owner_calls()
       and ctr("owner_inbox_not_connected") - c0 == 1)

    print("── first run ──")
    own["status"] = google_connection.STATUS_CONNECTED
    t0 = int(time.time() * 1000)
    out = owner_inbox_watch.tick(now_ms=t0)
    ck("watermark, no list", out["result"] == "watermarked" and not owner_calls()
       and inbox.meta_get("owner_watermark_ms") == str(t0), out)

    later = t0 + 60_000
    put("owner", "m1", {"From": "Kim Client <kim@client.example>", "To": "Lou Lender <lou@lender.example>",
                        "Cc": f"Spencer <{SPENCER}>", "Subject": "Disclosure for 11 Tiel",
                        "Date": "Tue, 15 Dec 2026 16:00:00 -0600", "Message-ID": "<m1@client.example>"},
        "Lou, loan docs attached. Spencer, can you TASK:Send the seller disclosure for 11 Tiel to Lou.", later)
    put("owner", "m2", {"From": "Ann Buyer <ann@buyer.example>", "To": f"{SPENCER}, {JARVIS}",
                        "Subject": "Showing", "Date": "Tue, 15 Dec 2026 16:01:00 -0600",
                        "Message-ID": "<m2@buyer.example>"}, "Please TASK:Book a showing for Friday.", later)
    put("owner", "m3", {"From": "Market Weekly <news@market.example>", "To": SPENCER, "Subject": "This week",
                        "Date": "Tue, 15 Dec 2026 16:02:00 -0600", "Message-ID": "<m3@market.example>",
                        "List-Unsubscribe": "<mailto:unsub@market.example>"}, "TASK:Read our deals.", later)
    put("owner", "m4", {"From": "DocuSign <noreply@docusign.example>", "To": SPENCER, "Subject": "Completed",
                        "Date": "Tue, 15 Dec 2026 16:03:00 -0600", "Message-ID": "<m4@docusign.example>"},
        "TASK:Download the envelope.", later)
    put("owner", "m5", {"From": "Pat Friend <pat@friend.example>", "To": SPENCER, "Subject": "FYI",
                        "Date": "Tue, 15 Dec 2026 16:04:00 -0600", "Message-ID": "<m5@friend.example>"},
        "Just letting you know the open house went fine. Nothing needed.", later)
    put("owner", "m6", {"From": "Old Sender <old@client.example>", "To": SPENCER, "Subject": "Old",
                        "Date": "Mon, 14 Dec 2026 09:00:00 -0600", "Message-ID": "<m6@client.example>"},
        "TASK:Old thing.", t0 - 3_600_000)

    print("── his inbox: what is read, what becomes a task ──")
    n_tasks, n_calls = task_count(), len(calls)
    owner_inbox_watch.tick(now_ms=later + 1000)
    owner_inbox_watch.tick(now_ms=later + 1500)
    lists = [c for c in owner_calls() if c["method"] == "users.messages.list"]
    q = lists[-1]["params"]["q"] if lists else ""
    ck("the list asks for inbox mail after the watermark, outside the bulk tabs, not from him",
       q == f"in:inbox after:{t0 // 1000} -category:promotions -category:social -category:forums "
            "-category:updates -from:me", q)
    added = task_count() - n_tasks
    ck("one task from the CC'd client email (and none from the others)", added == 1, added)
    row = tasks_store._ensure().execute("SELECT * FROM tasks WHERE external_ref LIKE 'owner-mail:m1:%'").fetchone()
    row = dict(row) if row else {}
    ck("filed as before: assignee owner, private, source email, source_owner owner",
       row.get("assignee") == "owner" and row.get("private") == 1 and row.get("source") == "email"
       and row.get("source_owner") == "owner" and "Send the seller disclosure" in (row.get("title") or ""), row)
    ck("to jarvis@, mailing list and automated mail: headers only, never read in full",
       not full_reads("m2") and not full_reads("m3") and not full_reads("m4"))
    seen_text = " ".join(s["text"] for s in shown)
    ck("and never shown to the extractor (the FYI and the client mail were)",
       "Book a showing" not in seen_text and "Read our deals" not in seen_text and "Download the envelope" not in seen_text
       and "seller disclosure" in seen_text and "open house went fine" in seen_text)
    ck("the extractor got the owner-inbox prompt", all(s["system"] == owner_inbox_watch.PROMPT for s in shown))
    status = {r["gmail_id"]: r["status"] for r in owner_inbox_watch._ledger().execute("SELECT * FROM owner_mail")}
    ck("each message's outcome is in his ledger",
       status == {"m1": "filed", "m2": "skipped_to_assistant", "m3": "skipped_mailing_list",
                  "m4": "skipped_automated", "m5": "no_tasks", "m6": "seeded"}, status)
    cols = {r[1] for r in owner_inbox_watch._ledger().execute("PRAGMA table_info(owner_mail)")}
    notes = " ".join(str(r["note"] or "") for r in owner_inbox_watch._ledger().execute("SELECT note FROM owner_mail"))
    ck("his ledger keeps no subject, sender or body", not ({"subject", "from_addr", "body"} & cols)
       and "Disclosure" not in notes and "kim@" not in notes, [cols, notes])
    writes = [c for c in owner_calls() if c["method"] not in owner_inbox_watch.READ_METHODS or c["klass"] != broker.READ]
    ck("only list/get ran on his grant, as reads", not writes, writes)

    print("── the same message in both inboxes ──")
    dup = {"From": "Tom Title <tom@title.example>", "To": SPENCER, "Subject": "Closing docs",
           "Date": "Tue, 15 Dec 2026 17:00:00 -0600", "Message-ID": "<dup1@title.example>"}
    body = "Spencer, please TASK:Sign the closing docs for Elm St."
    put(None, "j1", dup, body, later + 5000)
    jmsg = fake_execute("gmail", "v1", "users.messages.get", {"userId": "me", "id": "j1", "format": "full"},
                        broker.READ, None)["result"]
    calls.pop()
    n_tasks = task_count()
    inbox_watch._handle(None, jmsg, JARVIS)
    first = task_count() - n_tasks
    put("owner", "o1", dup, body, later + 5000)
    owner_inbox_watch.tick(now_ms=later + 6000)
    ck("jarvis@ first, then his inbox: one set of tasks", first == 1 and task_count() - n_tasks == 1,
       [first, task_count() - n_tasks])
    o1 = owner_inbox_watch._ledger().execute("SELECT status FROM owner_mail WHERE gmail_id='o1'").fetchone()
    ck("his copy is recorded as already filed", o1 and o1["status"] == "already_filed", dict(o1) if o1 else None)

    dup2 = dict(dup, **{"Message-ID": "<dup2@title.example>", "Subject": "Inspection"})
    body2 = "Spencer, please TASK:Order the inspection for Oak Ln."
    put("owner", "o2", dup2, body2, later + 9000)
    n_tasks = task_count()
    owner_inbox_watch.tick(now_ms=later + 10_000)
    put(None, "j2", dup2, body2, later + 9000)
    jmsg2 = fake_execute("gmail", "v1", "users.messages.get", {"userId": "me", "id": "j2", "format": "full"},
                         broker.READ, None)["result"]
    calls.pop()
    c_dup = ctr("inbox_tasks_already_filed")
    sends_before = len([c for c in calls if c["method"] == "users.messages.send"])
    inbox_watch._handle(None, jmsg2, JARVIS)
    ck("his inbox first, then jarvis@: one set of tasks", task_count() - n_tasks == 1, task_count() - n_tasks)
    ck("jarvis@'s intake counts the duplicate", ctr("inbox_tasks_already_filed") - c_dup == 1)
    sent = [c for c in calls if c["method"] == "users.messages.send"][sends_before:]
    receipt = base64.urlsafe_b64decode(sent[-1]["params"]["body"]["raw"]).decode("utf-8", "replace") if sent else ""
    ck("its receipt says it's already on the list", "already on Spencer's list" in receipt, receipt[-300:])

    print("── read-only, enforced ──")
    c0, n = ctr("owner_inbox_write_refused"), len(calls)
    try:
        owner_inbox_watch._read("owner", "users.messages.modify", {"userId": "me", "id": "m1", "body": {}})
        refused = False
    except owner_inbox_watch.NotReadOnly:
        refused = True
    ck("a write on his grant is refused before Google, with a counter",
       refused and len(calls) == n and ctr("owner_inbox_write_refused") - c0 == 1)

    print("── provisioner ──")
    spec = importlib.util.spec_from_file_location("prov", env.APP / "scripts" / "provision_tenant.py")
    prov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prov)

    def dies(m):
        try:
            prov.owner_inbox_watch(m)
            return False
        except SystemExit:
            return True

    ck("absent is off for the owner; refusals", prov.owner_inbox_watch({}) == {"enabled": False, "person": "owner"}
       and prov.owner_inbox_watch({"owner_inbox_watch": {"enabled": True}}) == {"enabled": True, "person": "owner"}
       and dies({"owner_inbox_watch": {"labels": ["x"]}}) and dies({"owner_inbox_watch": {"person": "Spencer Huck"}}))

    print(f"\n{sum(ok)}/{len(ok)} passed")
    code = 0 if ok and all(ok) else 1
finally:
    as_postgres(PG_BIN / "pg_ctl", "-D", PG_DIR / "data", "-m", "immediate", "stop")
    shutil.rmtree(PG_DIR, ignore_errors=True)
sys.exit(code)
