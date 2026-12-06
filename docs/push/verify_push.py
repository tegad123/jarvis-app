#!/usr/bin/env python3
"""Push notifications to the phone app (app/push.py).

Runs the real routes in a child process against temp SQLite files. Apple is
played at the transport's edge (push.TRANSPORT records each request and
answers what APNs would). The APNs key is invented here; nothing leaves this
machine. The curl config is also fed to the real curl, pointed at a local
listener, to prove the request it builds.

Checked, with row and counter deltas:
- registering: only a signed-in phone (no session 401, a web cookie 400, a
  malformed token 422); one row per phone; a token moves with a reinstall
- a channel message: every other member is told, the person it @-names is
  told "mentioned you", the author and non-members are not, a turned-off
  person and a signed-out phone are not; no message text in any payload
- an approval: the owner is told (the real platform_store.create_approval,
  its database played); a browser approval goes to its own person; seeded
  and imported approvals are not pushed
- a task: given by someone else, the assignee is told, without the title;
  a task you give yourself or one Jarvis files is not pushed
- the APNs request: host by the phone's environment, /3/device/<token>,
  apns-topic, alert push type, an ES256 JWT that verifies against the key
  with the right kid and iss, reused rather than re-signed each time
- APNs answers: 410 drops the token; 403 re-signs the JWT next time
- not configured: nothing is queued or sent, and it is counted
- curl: the JWT and token travel on stdin, never on the command line, and
  the real curl sends the headers and body intact

Canaries (each rewrites one line of app/push.py in the child and must make its
named check FAIL; --canaries runs them all):
  --canary-author-told      the author is not removed from the recipients
  --canary-revoked-phone    a signed-out phone is still a target

Usage: python3 docs/push/verify_push.py [--canary-… | --canaries]
       LT_PYTHONPATH=/path/to/site-packages when the interpreter lacks fastapi.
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

CANARIES = {
    "author-told": ("others = {m[\"person_key\"] for m in threads.members(thread[\"thread_id\"])} - {author}",
                    "others = {m[\"person_key\"] for m in threads.members(thread[\"thread_id\"])}",
                    "a channel message: omar is told, maya is told she was mentioned, dana (the author) is not"),
    "revoked-phone": ("JOIN app_devices d ON d.device_id = t.device_id AND d.revoked_at IS NULL",
                      "JOIN app_devices d ON d.device_id = t.device_id",
                      "a signed-out phone is never a target"),
}

CHILD = r'''
import base64, contextlib, http.server, json, os, sys, threading, time, types
CANARY = os.environ.get("PN_CANARY", "")
if CANARY:
    old, new = json.loads(os.environ["PN_PATCH"])
    path = os.path.join(os.environ["APP_ROOT"], "app", "push.py")
    src = open(path).read()
    if src.count(old) != 1:
        print("RESULT " + json.dumps({"canary_missing": old}))
        sys.exit(0)
    import app
    mod = types.ModuleType("app.push")
    mod.__file__, mod.__package__ = path, "app"
    sys.modules["app.push"] = mod
    exec(compile(src.replace(old, new), path, "exec"), mod.__dict__)
    app.push = mod

from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from app import accounts, auth, config, devices, platform_store, push, tasks_store, threads
import app.main as main

checks = []
def ck(name, cond, extra=None):
    checks.append([name, bool(cond), None if cond else extra])
def ctr(name):
    return int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)

for key, role in (("dana", "owner"), ("omar", "member"), ("maya", "member"), ("lena", "member"),
                  ("quinn", "member")):
    accounts.add(key, role)
    accounts.set_email(key, f"{key}@example.com")

# Apple, played at the transport.
SENT, ANSWER = [], {"code": 200, "body": ""}
def fake_transport(url, headers, body):
    SENT.append({"url": url, "headers": dict(headers), "body": json.loads(body)})
    return ANSWER["code"], ANSWER["body"]
push.TRANSPORT = fake_transport

def tok(n):
    return f"{n:02x}" * 32

def phone(person, n, env="production", token=None):
    did = f"dev-{person}-{n}"
    devices._db().execute(
        "INSERT INTO app_devices (device_id, person_key, name, platform, refresh_hash, created_at, last_seen_at) "
        "VALUES (?,?,?,?,?,?,?)", (did, person, f"{person} phone", "ios", "x", devices._now().isoformat(), devices._now().isoformat()))
    devices._db().commit()
    c = TestClient(main.app, raise_server_exceptions=False)
    role = accounts.get(person)["role"]
    c.headers.update({"Authorization": "Bearer " + devices._access(person, role, did)})
    return did, c

def rows():
    return [dict(r) for r in push._db().execute(
        "SELECT device_id, person_key, token, environment FROM push_tokens ORDER BY device_id")]

def deliveries():
    push.flush()
    out = [(s["url"].rsplit("/", 1)[1], s["body"]["aps"]["alert"]["body"], s["body"]["jarvis"]) for s in SENT]
    SENT.clear()
    return out

def who(sent):
    tokmap = {r["token"]: r["person_key"] for r in rows()}
    return sorted(tokmap.get(t, "?" + t[:4]) for t, _, _ in sent)

# --- registering
d_dana, DANA = phone("dana", 1)
d_omar, OMAR = phone("omar", 1)
d_maya, MAYA = phone("maya", 1, env="sandbox")
d_lena, LENA = phone("lena", 1)
d_quinn, QUINN = phone("quinn", 1)
d_omar2, OMAR2 = phone("omar", 2)
r0 = rows()
nobody = TestClient(main.app, raise_server_exceptions=False).put("/api/push/token",
                                                                 json={"token": tok(1), "environment": "production"})
web = TestClient(main.app, raise_server_exceptions=False)
web.cookies.set(config.COOKIE_NAME, auth._serializer().dumps({"sid": "w", "iat": int(time.time()),
                                                              "person_key": "omar", "role": "member"}))
from_web = web.put("/api/push/token", json={"token": tok(1), "environment": "production"})
bad = OMAR.put("/api/push/token", json={"token": "zz" * 32, "environment": "production"})
badenv = OMAR.put("/api/push/token", json={"token": tok(1), "environment": "staging"})
ck("only a signed-in phone registers: no session 401, a web cookie 400, a malformed token or environment 422",
   nobody.status_code == 401 and from_web.status_code == 400 and bad.status_code == 422
   and badenv.status_code == 422 and rows() == r0,
   [nobody.status_code, from_web.status_code, bad.status_code, badenv.status_code, rows()])
reg0 = ctr("push_token_registered")
codes = [c.put("/api/push/token", json={"token": tok(n), "environment": env}).status_code
         for c, n, env in ((DANA, 1, "production"), (OMAR, 2, "production"), (MAYA, 3, "sandbox"),
                           (LENA, 4, "production"), (QUINN, 5, "production"))]
OMAR.put("/api/push/token", json={"token": tok(12).upper(), "environment": "production"})
ck("each phone registers once (+5 rows); a new token replaces the phone's old one, stored lowercase",
   codes == [200] * 5 and len(rows()) == 5 and [r["token"] for r in rows() if r["device_id"] == d_omar] == [tok(12)]
   and ctr("push_token_registered") == reg0 + 6, [codes, rows()])
OMAR2.put("/api/push/token", json={"token": tok(12), "environment": "production"})
ck("a reinstall's token moves to the new phone row; the old row is gone",
   [r["device_id"] for r in rows() if r["token"] == tok(12)] == [d_omar2]
   and not [r for r in rows() if r["device_id"] == d_omar], rows())
st = OMAR2.get("/api/push/status").json()
ck("the phone can see it is registered and push is configured", st == {"configured": True, "registered": True}, st)

# --- a channel message
ch = threads.create_thread("listings", creator="dana")
for k in ("dana", "omar", "maya", "lena"):
    threads.add_member(ch["thread_id"], k, added_by="dana")
accounts.set_disabled("lena", True)
SENT.clear()
web_dana = TestClient(main.app, raise_server_exceptions=False)
web_dana.cookies.set(config.COOKIE_NAME, auth._serializer().dumps({"sid": "d", "iat": int(time.time()),
                                                                   "person_key": "dana", "role": "owner"}))
q0 = ctr("push_queued")
r = web_dana.post("/api/chat", json={"thread_id": ch["thread_id"], "message": "@Maya the Elm St offer came in"},
                  headers={"Origin": "http://testserver"})
got = deliveries()
by = {}
for t, body, data in got:
    by.setdefault({x["token"]: x["person_key"] for x in rows()}.get(t), []).append((body, data["kind"]))
ck("a channel message: omar is told, maya is told she was mentioned, dana (the author) is not",
   r.status_code == 200 and by.get("omar") == [("New message from Dana", "channel_message")]
   and by.get("maya") == [("Dana mentioned you", "mention")] and "dana" not in by, [r.status_code, by])
ck("a non-member (quinn) and a turned-off member (lena) are not told", "quinn" not in by and "lena" not in by, by)
ck("no message text reaches Apple", not any("Elm" in json.dumps(s) for s in got), got)
ck("the payload names the thread so a tap opens it",
   all(d.get("thread_id") == ch["thread_id"] for _, _, d in got) and ctr("push_queued") == q0 + 2,
   [got, ctr("push_queued") - q0])

# --- the APNs request
SENT.clear()
push._reset_provider_token()
push.notify({"maya", "omar"}, "#listings", "New message from Dana", {"kind": "channel_message"}, collapse="ch_x")
push.flush()
reqs = list(SENT)
SENT.clear()
pem = open(os.environ["APP_APNS_KEY_FILE"], "rb").read()
pub = serialization.load_pem_private_key(pem, password=None).public_key()
def jwt_ok(token):
    head, body, sig = token.split(".")
    pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    raw = pad(sig)
    try:
        pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                   f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
    except Exception:
        return None
    return json.loads(pad(head)), json.loads(pad(body))
hosts = sorted(r["url"].split("/3/device/")[0] for r in reqs)
h = reqs[0]["headers"] if reqs else {}
j = jwt_ok(h.get("authorization", "bearer x.y.z").split(" ", 1)[1]) if reqs else None
ck("each phone's host follows its environment, at /3/device/<token>",
   hosts == ["https://api.push.apple.com", "https://api.sandbox.push.apple.com"]
   and all(r["url"].rsplit("/", 1)[1] in (tok(3), tok(12)) for r in reqs), [r["url"] for r in reqs])
ck("headers: apns-topic is the bundle ID, alert push type, collapse id; the JWT verifies with kid and iss",
   h.get("apns-topic") == os.environ["APP_APNS_TOPIC"] and h.get("apns-push-type") == "alert"
   and h.get("apns-collapse-id") == "ch_x" and j is not None and j[0] == {"alg": "ES256", "kid": "VERIFYKEY1"}
   and j[1].get("iss") == "VERIFYTEAM", [h.get("apns-topic"), h.get("apns-push-type"), j])
ck("the JWT is reused, not signed for every notification",
   len({r["headers"]["authorization"] for r in reqs}) == 1, len({r["headers"]["authorization"] for r in reqs}))

# --- APNs answers
ANSWER.update(code=410, body='{"reason":"Unregistered"}')
d0 = ctr("push_token_dropped")
push.notify({"maya"}, "t", "b", {"kind": "x"})
push.flush()
SENT.clear()
ck("410 Unregistered: the token is dropped (-1 row), counted",
   not [x for x in rows() if x["person_key"] == "maya"] and ctr("push_token_dropped") == d0 + 1, rows())
ANSWER.update(code=403, body='{"reason":"InvalidProviderToken"}')
a0 = ctr("push_apns_auth_refused")
push.notify({"omar"}, "t", "b", {"kind": "x"})
push.flush()
first = SENT[-1]["headers"]["authorization"]
ANSWER.update(code=200, body="")
time.sleep(1.1)
push.notify({"omar"}, "t", "b", {"kind": "x"})
push.flush()
second = SENT[-1]["headers"]["authorization"]
SENT.clear()
ck("403 InvalidProviderToken: counted, and the next send signs a fresh JWT",
   ctr("push_apns_auth_refused") == a0 + 1 and first != second and [x for x in rows() if x["person_key"] == "omar"],
   [ctr("push_apns_auth_refused") - a0, first == second])

# --- an approval, through the real create_approval with its database played
class FakeCursor:
    def fetchone(self): return {"id": 1}
    def fetchall(self): return []
class FakeConn:
    def execute(self, *a, **k): return FakeCursor()
platform_store.platform_db.connect = contextlib.contextmanager(lambda: (yield FakeConn()))
platform_store.create_approval(origin="broker", user_id="omar", kind="action", skill="owner-email",
                               summary="Send email to riley@example.com", action={"type": "gmail.send"})
a = deliveries()
ck("an approval waiting: the owner is told, nobody else, with no summary",
   who(a) == ["dana"] and a[0][1] == "Yamin is waiting for your approval." and a[0][2]["kind"] == "approval"
   and "riley" not in json.dumps(a), a)
platform_store.create_approval(origin="broker", user_id="omar", kind="action", skill="browser",
                               summary="click", action={"type": "browser.click"})
b = deliveries()
ck("a browser approval goes to its own person (omar), not the owner", who(b) == ["omar"], b)
platform_store.create_approval(origin="seed", user_id="owner", kind="action", skill="x", summary="s", action={})
platform_store.create_approval(origin="import", user_id="owner", kind="action", skill="x", summary="s", action={})
ck("seeded and imported approvals are not pushed", deliveries() == [], None)

# --- a task
t = tasks_store.create("Call the Elm St buyer", "dana", assignee="omar")
c1 = deliveries()
ck("a task dana gives omar: omar is told who gave it, not the title",
   who(c1) == ["omar"] and c1[0][1] == "Dana gave you a task" and c1[0][2] == {"kind": "task", "task_id": t["task_id"]}
   and "Elm" not in json.dumps(c1), c1)
tasks_store.create("My own thing", "omar", assignee="omar")
tasks_store.create("Filed by Jarvis", "jarvis", assignee="omar")
ck("a task you give yourself, or one Jarvis files, is not pushed", deliveries() == [], None)
tasks_store.assign(t["task_id"], "dana", by="omar")
c2 = deliveries()
ck("reassigned by omar to dana: dana is told", who(c2) == ["dana"] and c2[0][1] == "Omar gave you a task", c2)

# --- signed out
d_dana2, DANA2 = phone("dana", 2)
DANA2.put("/api/push/token", json={"token": tok(20), "environment": "production"})
before = sorted(x["device_id"] for x in push.targets({"dana"}))
devices._db().execute("UPDATE app_devices SET revoked_at = ? WHERE device_id = ?", ("2026-01-02", d_dana2))
devices._db().commit()
after = sorted(x["device_id"] for x in push.targets({"dana"}))
ck("a signed-out phone is never a target", before == sorted([d_dana, d_dana2]) and after == [d_dana],
   [before, after])
devices.revoke(d_omar2, "omar")
ck("signing a phone out drops its token row", not push.targets({"omar"}) and not
   [x for x in rows() if x["device_id"] == d_omar2], [push.targets({"omar"}), rows()])
devices.revoke_person("quinn", "quinn")
ck("erasing a person drops their tokens", not [x for x in rows() if x["person_key"] == "quinn"], rows())

# --- not configured
key_id = os.environ.pop("APP_APNS_KEY_ID")
n0, q1 = ctr("push_not_configured"), ctr("push_queued")
queued = push.notify({"dana"}, "t", "b", {"kind": "x"})
push.flush()
ck("not configured: nothing queued or sent, and it is counted",
   queued is False and SENT == [] and ctr("push_not_configured") == n0 + 1 and ctr("push_queued") == q1,
   [queued, len(SENT), ctr("push_not_configured") - n0])
os.environ["APP_APNS_KEY_ID"] = key_id

# --- curl
import subprocess as sp
seen = {}
real_run = sp.run
def spy(args, **kw):
    seen["args"], seen["input"] = list(args), kw.get("input", "")
    return types.SimpleNamespace(returncode=0, stdout='{}\n200', stderr="")
push.subprocess.run = spy
code, _ = push.curl_transport("https://api.push.apple.com/3/device/" + tok(9),
                              {"authorization": "bearer SECRETJWT"}, '{"a":"b"}')
push.subprocess.run = real_run
ck("curl gets the JWT and the token on stdin, never on its command line",
   code == 200 and seen["args"] == ["curl", "-K", "-"] and "SECRETJWT" in seen["input"]
   and tok(9) in seen["input"] and not any("SECRET" in a or tok(9) in a for a in seen["args"]), seen.get("args"))

got_req = {}
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        got_req["path"] = self.path
        got_req["headers"] = {k.lower(): v for k, v in self.headers.items()}
        got_req["body"] = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
        self.send_response(200); self.end_headers(); self.wfile.write(b'')
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.handle_request, daemon=True).start()
body = json.dumps(push.payload('He said "hi" \\ bye', "b", {"kind": "x"}), separators=(",", ":"))
code, _ = push.curl_transport(f"http://127.0.0.1:{srv.server_port}/3/device/{tok(7)}",
                              {"authorization": "bearer a.b.c", "apns-topic": "com.example.verify"}, body)
ck("the real curl sends the path, headers and an escaped JSON body intact",
   code == 200 and got_req.get("path") == f"/3/device/{tok(7)}"
   and got_req.get("headers", {}).get("authorization") == "bearer a.b.c"
   and got_req.get("headers", {}).get("apns-topic") == "com.example.verify" and got_req.get("body") == body,
   [code, got_req])

print("RESULT " + json.dumps({"checks": checks}))
'''


def run(canary: str = ""):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    with tempfile.TemporaryDirectory(prefix="verify-push-") as tmp:
        box = pathlib.Path(tmp)
        shared = box / "skills" / "_shared"
        shared.mkdir(parents=True)
        for name, src in vlt.SHARED.items():
            (shared / name).write_text(src)
        with open(shared / "identity.py", "a") as f:
            f.write("\n\ndef roster(): return _people()\n")
        (box / "hermes" / "state").mkdir(parents=True)
        (box / "identity.json").write_text(json.dumps({"people": {
            k: {"name": f"{k.title()} Person", "display_name": k.title(), "roles": [r]}
            for k, r in (("dana", "owner"), ("omar", "member"), ("maya", "member"), ("lena", "member"),
                         ("quinn", "member"))}}))
        (box / "runtime.json").write_text(json.dumps(
            {"client": {"timezone": "America/Chicago", "slug": "lt"}, "skills": {"leads": {"source": "store"}}}))
        # Invented for this run; Apple never sees it.
        key = box / "AuthKey_VERIFY.p8"
        key.write_bytes(ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        os.chmod(key, 0o600)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_", "PN_", "YAMIN_", "GOOGLE_"))}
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
            "JARVIS_TASKS_DB": str(box / "tasks.db"),
            "JARVIS_ACTIVITY_FEED": str(box / "feed.jsonl"),
            "JARVIS_TEAM_FILE": str(box / "hermes" / "state" / "team.json"),
            "JARVIS_SWITCH_SENTINEL": "off",
            "APP_SESSION_SECRET": "verify-push-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_TENANT_SLUG": "lt",
            "APP_APNS_KEY_ID": "VERIFYKEY1",
            "APP_APNS_TEAM_ID": "VERIFYTEAM",
            "APP_APNS_KEY_FILE": str(key),
            "APP_APNS_TOPIC": "com.example.verify",
        })
        if canary:
            old, new, _ = CANARIES[canary]
            env.update({"PN_CANARY": canary, "PN_PATCH": json.dumps([old, new])})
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
    target = CANARIES[name][2]
    if not result or "canary_missing" in result:
        print(f"  CANARY {name}: DID NOT RUN (the line it rewrites is not in app/push.py)")
        return False
    failed = [n for n, passed, _ in result["checks"] if not passed]
    fired = target in failed
    print(f"  CANARY {name}: {'fired' if fired else 'DID NOT FIRE'} -> \"{target}\" "
          f"{'FAIL' if fired else 'PASS'} ({len(failed)} of {len(result['checks'])} checks failed)")
    return fired


def main() -> int:
    args = sys.argv[1:]
    if args == ["--canaries"]:
        fired = [canary(name) for name in CANARIES]
        print(f"\n{sum(fired)}/{len(fired)} canaries fired")
        return 0 if all(fired) else 1
    one = [a[len("--canary-"):] for a in args if a.startswith("--canary-")]
    if one:
        if one[0] not in CANARIES:
            sys.exit(f"unknown canary {one[0]}; one of {', '.join(CANARIES)}")
        print(f"[CANARY {one[0]}: this run must FAIL \"{CANARIES[one[0]][2]}\"]")
        result = run(one[0])
        if not result or "canary_missing" in result:
            return 2
        return report(result)
    result = run()
    return report(result) if result else 1


if __name__ == "__main__":
    sys.exit(main())
