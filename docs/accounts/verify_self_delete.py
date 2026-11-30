#!/usr/bin/env python3
"""A non-owner can permanently delete their own account. The team's records stay.

Runs in a child process against temp SQLite files, the lead-tracker stubs and
the app's own mock of Google. Never a live tenant. Prints one RESULT line.

The request is confirmed the same way as the other deletions: a fresh Google
sign-in (app/reauth.py) plus the typed phrase. An undated Google sign-in is
accepted, as it is for closing a sign-in, and counted. Confirming with Apple
is the same proof shape as docs/mobile/verify_apple_signin.py.

Checks:
- a wrong phrase, a missing header, no fresh sign-in, a made-up one, or a PIN
  changes nothing
- a spent nonce changes nothing
- the only owner is refused and stays signed in
- the person's own request deletes the account row and personal rows, and
  records an erasure
- the other person's lead and task are still there
- a message they wrote in a shared channel is gone, and so are its file,
  reaction, mention row, embedding, and pin; the other person's reply and
  the owner's message stay
- a reply that points at their message keeps a "message deleted" row, and
  an assistant reply keeps its own words but not the full text it quoted
- the erasure row does not contain the message text
- their private Ask line and synced iMessage are gone
- Google will not sign them in again
- an admin, who is not an owner, can delete their own account the same way
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

APP_ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "verify_lead_tracker", APP_ROOT / "docs" / "leads" / "verify_lead_tracker.py")
vlt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vlt)

CHILD = r'''
import json
import os
from pathlib import Path
from fastapi.testclient import TestClient
from app import accounts, imessage, leads_store, reauth, self_delete, tasks_store, threads
import app.main as main
import signin_mock as sm

mail = lambda who: f"{who}@example.com"
for key in ("dana", "priya", "omar", "maya"):
    accounts.add(key)
    accounts.set_email(key, mail(key))
leads_store.create("Omar Lead", owner_person="omar", emit=False)
leads_store.create("Maya Lead", owner_person="maya", emit=False)
tasks_store.create("Omar task", created_by="jarvis")
tasks_store.create("Maya task", created_by="jarvis")
OMAR = "The lockbox code is 4412 and the seller wants Friday."
OMAR_LINK = "Please book the inspector for the 21st only."
att_root = Path(os.environ["JARVIS_ATTACHMENTS_DIR"])
att_root.mkdir(parents=True, exist_ok=True)
omar_path = att_root / "omar-note.txt"
maya_path = att_root / "maya-note.txt"
omar_path.write_text("omar attachment bytes")
maya_path.write_text("maya attachment bytes")
channel = threads.create_thread("Alder", creator="omar")
threads.add_member(channel["thread_id"], "maya", "omar")
threads.add_member(channel["thread_id"], "dana", "omar")
store = threads._ensure()
store.execute(
    "INSERT INTO attachments (id, thread_id, filename, mime, size, ts, path, readable) "
    "VALUES (?,?,?,?,?,?,?,0)",
    ("att_omar", channel["thread_id"], "omar-note.txt", "text/plain", 21,
     "2026-01-01T00:00:00+00:00", str(omar_path)))
store.execute(
    "INSERT INTO attachments (id, thread_id, filename, mime, size, ts, path, readable) "
    "VALUES (?,?,?,?,?,?,?,0)",
    ("att_maya", channel["thread_id"], "maya-note.txt", "text/plain", 18,
     "2026-01-01T00:00:00+00:00", str(maya_path)))
store.commit()
threads.append_messages(channel["thread_id"], {
    "role": "user", "content": OMAR, "author": "omar", "attachments": ["att_omar"]})
threads.append_messages(channel["thread_id"], {
    "role": "user", "content": "I can do Thursday.", "author": "maya", "attachments": ["att_maya"]})
threads.append_messages(channel["thread_id"], {
    "role": "user", "content": "Dana owner note", "author": "dana"})
threads.append_messages(channel["thread_id"], {
    "role": "assistant", "content": "Omar wrote: " + OMAR + " I booked Friday."})
threads.append_messages(channel["thread_id"], {
    "role": "assistant", "content": "Omar will check the disclosure."})
linked = threads.create_thread("Linked", creator="omar")
threads.add_member(linked["thread_id"], "maya", "omar")
link_ids = threads.append_messages(linked["thread_id"], {
    "role": "user", "content": OMAR_LINK, "author": "omar"})
threads.append_messages(linked["thread_id"], {
    "role": "user", "content": "Replying to that.", "author": "maya"})
store.execute("ALTER TABLE messages ADD COLUMN parent_id INTEGER")
store.execute(
    "UPDATE messages SET parent_id = ? WHERE content = ?", (link_ids[0], "Replying to that."))
store.execute(
    "CREATE TABLE message_reactions (id INTEGER PRIMARY KEY, message_id INTEGER, person_key TEXT, emoji TEXT)")
store.execute(
    "CREATE TABLE message_mentions (id INTEGER PRIMARY KEY, message_id INTEGER, mentioned_person TEXT)")
store.execute(
    "CREATE TABLE message_embeddings (id INTEGER PRIMARY KEY, message_id INTEGER, content TEXT)")
store.execute(
    "CREATE TABLE pinned_messages (id INTEGER PRIMARY KEY, message_id INTEGER, person_key TEXT)")
omar_msg = store.execute("SELECT id FROM messages WHERE content = ?", (OMAR,)).fetchone()["id"]
maya_msg = store.execute("SELECT id FROM messages WHERE content = ?", ("I can do Thursday.",)).fetchone()["id"]
quote_id = store.execute(
    "SELECT id FROM messages WHERE content LIKE 'Omar wrote:%'").fetchone()["id"]
store.execute("INSERT INTO message_reactions (message_id, person_key, emoji) VALUES (?,?,?)", (omar_msg, "omar", "ok"))
store.execute("INSERT INTO message_reactions (message_id, person_key, emoji) VALUES (?,?,?)", (maya_msg, "maya", "ok"))
store.execute("INSERT INTO message_mentions (message_id, mentioned_person) VALUES (?,?)", (maya_msg, "omar"))
store.execute("INSERT INTO message_mentions (message_id, mentioned_person) VALUES (?,?)", (maya_msg, "priya"))
store.execute("INSERT INTO message_embeddings (message_id, content) VALUES (?,?)", (omar_msg, OMAR))
store.execute("INSERT INTO message_embeddings (message_id, content) VALUES (?,?)", (maya_msg, "I can do Thursday."))
store.execute(
    "INSERT INTO message_embeddings (message_id, content) VALUES (?,?)",
    (quote_id, "Omar wrote: " + OMAR + " I booked Friday."))
store.execute("INSERT INTO pinned_messages (message_id, person_key) VALUES (?,?)", (omar_msg, "dana"))
store.execute("INSERT INTO pinned_messages (message_id, person_key) VALUES (?,?)", (maya_msg, "maya"))
store.commit()
direct = threads.ensure_direct("omar")
threads.append_messages(direct["thread_id"], {
    "role": "user", "content": "Omar private note", "author": "omar"})
accounts._ensure().execute(
    "INSERT INTO person_google (person_key, google_email, scopes, token_cipher, status, connected_at) "
    "VALUES (?,?,?,?,?,?)",
    ("omar", mail("omar"), "", b"cipher", "connected", "2026-01-01T00:00:00+00:00"))
accounts._ensure().commit()
imessage._db().execute(
    "INSERT INTO imessages (person_key, guid, chat, sender, is_from_me, sent_at, text_cipher) "
    "VALUES (?,?,?,?,?,?,?)",
    ("omar", "g1", "chat", "sam", 1, "2026-01-01T00:00:00+00:00", b"secret"))
imessage._db().commit()

c = TestClient(main.app)
PHRASE = "delete my account"
HEADER = {"x-jarvis-confirm": "delete-my-account"}

def login(who):
    c.cookies.clear()
    sm.google_signin(c, mail(who))
    return sm.signed_in(c)

def proof(who, auth_time=None):
    return sm.google_confirm(
        c, mail(who), reauth.SELF_DELETION, auth_time=auth_time, sheet=TestClient(main.app)).get("proof")

def challenge():
    return c.post("/api/account/self-deletion/challenge", headers=HEADER, json={})

def ask(nonce, google_proof=None, confirm=PHRASE, headers=None, **body):
    body = {"confirm": confirm, "nonce": nonce, **body}
    if google_proof:
        body["google_proof"] = google_proof
    return c.post("/api/account/self-deletion", headers=HEADER if headers is None else headers, json=body)

def counter(name):
    row = threads._ensure().execute("SELECT value FROM counters WHERE name=?", (name,)).fetchone()
    return int(row["value"]) if row else 0

out = {}
out["signed_in"] = login("omar")
fresh = proof("omar")
ch = challenge()
out["challenge"] = [ch.status_code, (ch.json() or {}).get("phrase")]
nonce = (ch.json() or {}).get("nonce") or ""
out["no_header"] = ask(nonce, google_proof=fresh, headers={}).status_code
out["bad_confirm"] = ask(nonce, google_proof=fresh, confirm="please").status_code
out["no_proof"] = ask(nonce).status_code
out["bad_proof"] = ask(nonce, google_proof="made-up-" + "x" * 24).status_code
out["pin"] = ask(nonce, pin="abcd-1234-wxyz").status_code
out["omar_still"] = accounts.get("omar") is not None and accounts.get("omar")["disabled"] == 0
self_delete._consume(nonce, "omar")
out["spent_nonce"] = ask(nonce, google_proof=fresh).status_code
out["omar_after_spent"] = accounts.get("omar") is not None

ch = challenge()
nonce = ch.json()["nonce"]
undated = proof("omar", auth_time="none")
before = counter("account_self_deleted")
r = ask(nonce, google_proof=undated)
body = r.json()
out["self"] = [r.status_code, body.get("deleted"), body.get("action"),
               (body.get("detail") or "").startswith("Your account")]
out["confirmed_with"] = body.get("confirmed_with")
out["counter"] = counter("account_self_deleted") - before
out["session_after"] = c.get("/api/session").status_code
out["login_after"] = login("omar")
out["account_gone"] = accounts.get("omar") is None
out["google_row"] = accounts._ensure().execute(
    "SELECT count(*) FROM person_google WHERE person_key='omar'").fetchone()[0]
out["imessage"] = imessage._db().execute(
    "SELECT count(*) FROM imessages WHERE person_key='omar'").fetchone()[0]
out["private"] = threads._ensure().execute(
    "SELECT count(*) FROM messages WHERE content='Omar private note'").fetchone()[0]
def ncontent(text):
    return threads._ensure().execute(
        "SELECT count(*) FROM messages WHERE content=?", (text,)).fetchone()[0]
out["omar_text"] = ncontent(OMAR)
out["omar_link_text"] = ncontent(OMAR_LINK)
out["maya_text"] = ncontent("I can do Thursday.")
out["dana_text"] = ncontent("Dana owner note")
out["paraphrase"] = ncontent("Omar will check the disclosure.")
out["placeholder"] = ncontent("message deleted")
quote = threads._ensure().execute(
    "SELECT content FROM messages WHERE content LIKE '%I booked Friday.%'").fetchone()
out["quote"] = quote["content"] if quote else ""
reply = threads._ensure().execute(
    "SELECT parent_id FROM messages WHERE content='Replying to that.'").fetchone()
holder = threads._ensure().execute(
    "SELECT id, content, attachments FROM messages WHERE id=?", (reply["parent_id"],)).fetchone()
out["reply_holds"] = holder["content"] == "message deleted" and holder["attachments"] is None and holder["id"] == reply["parent_id"]
out["omar_file"] = omar_path.exists()
out["maya_file"] = maya_path.exists()
out["att_omar"] = threads._ensure().execute(
    "SELECT count(*) FROM attachments WHERE id='att_omar'").fetchone()[0]
out["att_maya"] = threads._ensure().execute(
    "SELECT count(*) FROM attachments WHERE id='att_maya'").fetchone()[0]
out["reactions"] = [row["person_key"] for row in threads._ensure().execute(
    "SELECT person_key FROM message_reactions ORDER BY person_key")]
out["mentions"] = [row["mentioned_person"] for row in threads._ensure().execute(
    "SELECT mentioned_person FROM message_mentions ORDER BY mentioned_person")]
out["embeddings"] = [row["content"] for row in threads._ensure().execute(
    "SELECT content FROM message_embeddings ORDER BY id")]
out["pins"] = [row["person_key"] for row in threads._ensure().execute(
    "SELECT person_key FROM pinned_messages ORDER BY person_key")]
out["indexes"] = [row["name"] for row in threads._ensure().execute(
    "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name IN ('messages','attachments') ORDER BY name")]
out["channel_remains"] = threads._ensure().execute(
    "SELECT count(*) FROM threads WHERE name='Alder'").fetchone()[0]
blob = accounts._ensure().execute(
    "SELECT removed, still_exists FROM account_erasures WHERE person_key='omar'").fetchone()
audit = (blob["removed"] or "") + (blob["still_exists"] or "")
out["erasure_clean"] = OMAR not in audit and OMAR_LINK not in audit and "4412" not in audit
out["erasure_labels"] = "messages_you_wrote" in (blob["removed"] or "")
out["dana_account"] = accounts.get("dana") is not None and accounts.get("dana")["role"] == "owner"
out["maya_account"] = accounts.get("maya") is not None
out["direct_thread"] = threads._ensure().execute(
    "SELECT count(*) FROM threads WHERE direct_for='omar'").fetchone()[0]
out["leads"] = sorted(row["name"] for row in leads_store.query())
out["tasks"] = sorted(row["title"] for row in tasks_store.query())
out["erasure"] = [row["person_key"] for row in accounts._ensure().execute(
    "SELECT person_key FROM account_erasures")]
out["host_file_named"] = any("settings file" in line for line in (body.get("still_exists") or []))
out["maya_session"] = login("maya")

login("dana")
ch = challenge()
out["sole_owner"] = [ch.status_code, accounts.get("dana") is not None, c.get("/api/session").status_code]

login("priya")
ch = challenge()
r = ask(ch.json()["nonce"], google_proof=proof("priya", auth_time="none"))
out["admin_self"] = [r.status_code, r.json().get("deleted"), accounts.get("priya") is None]
out["leads_after"] = sorted(row["name"] for row in leads_store.query())
out["tasks_after"] = sorted(row["title"] for row in tasks_store.query())
out["maya_lead_owner"] = accounts.get("maya") is not None
out["maya_after_admin"] = threads._ensure().execute(
    "SELECT count(*) FROM messages WHERE content='I can do Thursday.'").fetchone()[0]
out["dana_after_admin"] = accounts.get("dana") is not None
print("RESULT " + json.dumps(out))
'''


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="verify-self-delete-") as tmp:
        box = pathlib.Path(tmp)
        shared = box / "skills" / "_shared"
        shared.mkdir(parents=True)
        for name, src in vlt.SHARED.items():
            (shared / name).write_text(src)
        (box / "hermes" / "state").mkdir(parents=True)
        team = {"people": {
            "dana": {"name": "Dana Owner", "display_name": "Dana", "roles": ["owner"]},
            "priya": {"name": "Priya Admin", "display_name": "Priya", "roles": ["admin"]},
            "omar": {"name": "Omar Agent", "display_name": "Omar", "roles": ["member"]},
            "maya": {"name": "Maya Agent", "display_name": "Maya", "roles": ["member"]},
        }}
        (box / "identity.json").write_text(json.dumps(team))
        (box / "runtime.json").write_text(json.dumps(
            {"client": {"timezone": "America/Chicago", "slug": "lt"},
             "skills": {"leads": {"source": "store"}}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_"))}
        extra = os.environ.get("LT_PYTHONPATH", "")
        env.update({
            "APP_ROOT": str(APP_ROOT),
            "PYTHONPATH": os.pathsep.join(x for x in (extra, str(APP_ROOT), str(APP_ROOT / "docs")) if x),
            "HERMES_HOME": str(box / "hermes"),
            "JARVIS_SKILLS_ROOT": str(box / "skills"),
            "LT_RUNTIME": str(box / "runtime.json"),
            "LT_IDENTITY": str(box / "identity.json"),
            "JARVIS_LEADS_DB": str(box / "leads.db"),
            "JARVIS_ACCOUNTS_DB": str(box / "accounts.db"),
            "JARVIS_THREADS_DB": str(box / "threads.db"),
            "JARVIS_ATTACHMENTS_DIR": str(box / "attachments"),
            "JARVIS_TASKS_DB": str(box / "tasks.db"),
            "JARVIS_ACTIVITY_FEED": str(box / "feed.jsonl"),
            "JARVIS_TEAM_FILE": str(box / "hermes" / "state" / "team.json"),
            "JARVIS_SWITCH_SENTINEL": "off",
            "APP_SESSION_SECRET": "verify-self-delete-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_GOOGLE_OAUTH_MOCK": "1",
            "APP_TENANT_SLUG": "lt",
            "APP_LOGIN_MAX_FAILURES": "1000",
        })
        proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                              capture_output=True, text=True, timeout=180)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    if not line:
        print(proc.stdout[-2000:], proc.stderr[-3000:])
        return 1
    r = json.loads(line[-1][7:])
    ok = []

    def ck(name, cond, extra=""):
        ok.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))

    ck("a person signs in with Google", r["signed_in"] == "omar", r["signed_in"])
    ck("the challenge names the phrase and does not delete",
       r["challenge"] == [200, "delete my account"] and r["omar_still"] is True, r["challenge"])
    ck("a missing confirmation header changes nothing", r["no_header"] == 403 and r["omar_still"] is True, r["no_header"])
    ck("a wrong phrase changes nothing", r["bad_confirm"] == 422 and r["omar_still"] is True, r["bad_confirm"])
    ck("no fresh sign-in changes nothing", r["no_proof"] == 422 and r["omar_still"] is True, r["no_proof"])
    ck("a made-up Google confirmation changes nothing",
       r["bad_proof"] == 401 and r["omar_still"] is True, r["bad_proof"])
    ck("a PIN is answered 410 and changes nothing", r["pin"] == 410 and r["omar_still"] is True, r["pin"])
    ck("a spent nonce changes nothing", r["spent_nonce"] == 409 and r["omar_after_spent"] is True,
       r["spent_nonce"])
    ck("an undated Google sign-in deletes the account",
       r["self"] == [200, True, "account-deleted", True], r["self"])
    ck("the answer says Google confirmed it and did not check a sign-in time",
       r["confirmed_with"] == {"by": "google", "sign_in_time_checked": False}, r["confirmed_with"])
    ck("the erasure counter moved by one", r["counter"] == 1, r["counter"])
    ck("the old session is refused and Google will not sign them in again",
       r["session_after"] == 401 and r["login_after"] is None, [r["session_after"], r["login_after"]])
    ck("the account row and personal Google token are gone",
       r["account_gone"] is True and r["google_row"] == 0, [r["account_gone"], r["google_row"]])
    ck("the private Ask line and the synced text are gone",
       r["private"] == 0 and r["direct_thread"] == 0 and r["imessage"] == 0,
       [r["private"], r["direct_thread"], r["imessage"]])
    ck("the channel message they wrote is gone, and its file and attachment row are gone",
       r["omar_text"] == 0 and r["omar_link_text"] == 0 and r["omar_file"] is False and r["att_omar"] == 0,
       [r["omar_text"], r["omar_link_text"], r["omar_file"], r["att_omar"]])
    ck("the other member's reply and the owner's message stay, with her file",
       r["maya_text"] == 1 and r["dana_text"] == 1 and r["maya_file"] is True and r["att_maya"] == 1
       and r["channel_remains"] == 1,
       [r["maya_text"], r["dana_text"], r["maya_file"], r["att_maya"]])
    ck("a reply that pointed at their message keeps a placeholder and nothing else does",
       r["reply_holds"] is True and r["placeholder"] == 1, [r["reply_holds"], r["placeholder"]])
    ck("an assistant reply loses the quoted text and a reply that only names them stays",
       r["paraphrase"] == 1 and "I booked Friday." in r["quote"]
       and "The lockbox code is 4412 and the seller wants Friday." not in r["quote"]
       and "message deleted" in r["quote"],
       r["quote"])
    ck("reactions, mention rows, embeddings, and pins of their messages are gone",
       r["reactions"] == ["maya"] and r["mentions"] == ["priya"] and r["embeddings"] == ["I can do Thursday."]
       and r["pins"] == ["maya"],
       [r["reactions"], r["mentions"], r["embeddings"], r["pins"]])
    ck("the message indexes still cover the tables that lost those rows",
       r["indexes"] == ["idx_attachments_thread", "idx_messages_thread", "sqlite_autoindex_attachments_1"],
       r["indexes"])
    ck("the erasure row names the deletion and not the message",
       r["erasure_clean"] is True and r["erasure_labels"] is True,
       [r["erasure_clean"], r["erasure_labels"]])
    ck("the owner and the other member still have their accounts",
       r["dana_account"] is True and r["maya_account"] is True,
       [r["dana_account"], r["maya_account"]])
    ck("both people's leads and tasks are still there",
       r["leads"] == ["Maya Lead", "Omar Lead"] and r["tasks"] == ["Maya task", "Omar task"],
       [r["leads"], r["tasks"]])
    ck("an erasure row names the person", r["erasure"] == ["omar"], r["erasure"])
    ck("a name left in the host settings file is said so", r["host_file_named"] is True)
    ck("the other person can still sign in", r["maya_session"] == "maya", r["maya_session"])
    ck("the only owner is refused and stays signed in",
       r["sole_owner"] == [403, True, 200], r["sole_owner"])
    ck("an admin can delete their own account",
       r["admin_self"] == [200, True, True], r["admin_self"])
    ck("after that, the same leads and tasks are still there",
       r["leads_after"] == ["Maya Lead", "Omar Lead"] and r["tasks_after"] == ["Maya task", "Omar task"],
       [r["leads_after"], r["tasks_after"]])
    ck("the other member's account was not removed", r["maya_lead_owner"] is True)
    ck("after a second deletion, her message and the owner's account are still there",
       r["maya_after_admin"] == 1 and r["dana_after_admin"] is True,
       [r["maya_after_admin"], r["dana_after_admin"]])
    print(f"\n{sum(ok)}/{len(ok)} passed")
    return 0 if ok and all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
