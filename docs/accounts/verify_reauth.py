#!/usr/bin/env python3
"""A fresh Google sign-in as proof, before a sign-in is closed or a team deleted.

There is no PIN. app/reauth.py makes a one-time proof out of a Google sign-in
done at that moment, and the two deletion routes take it. This runs the real
routes in a child process against temp SQLite files, the lead-tracker stubs
and the app's own mock of Google. Never a live tenant, no network.

Checked, with the counter and row deltas beside each:
- the round trip: a ticket, the browser sheet, Google, a proof back to the
  app; the sheet is never signed in; the proof is stored only as a hash
- how recent: a Google sign-in an hour old is refused, one from the future is
  refused, one a few minutes old is taken; Google saying nothing about when
  is accepted (and counted) for closing a sign-in and refused for a team
- whose Google: another member's account and a stranger's are refused
- the ticket: once, not forged, not late; a member cannot ask for a team's
- the proof: once, even when the request it came with was refused; not
  another person's; not for another purpose; not after it expires; a sign-in
  code is not a proof and a proof is not a sign-in code
- a PIN in the body is answered 410 and changes nothing; the old PIN routes
  are gone

Canaries (each rewrites one line of app/reauth.py in the child, and must make
its named check FAIL; --canaries runs them all and says whether each fired):
  --canary-recency       no age limit on auth_time
  --canary-account       any Google account will do
  --canary-undated-mint  a team proof is made without auth_time
  --canary-undated-spend an undated proof deletes a team
  --canary-once          a proof can be used again
  --canary-person        a proof works for anyone
  --canary-purpose       a proof works for anything
  --canary-expiry        a proof never expires
  --canary-ticket-once   a ticket can be used again

Usage: python3 docs/accounts/verify_reauth.py [--canary-… | --canaries]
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

# canary -> (the line of app/reauth.py it rewrites, what it becomes, the check that must fail)
CANARIES = {
    "recency": ("if age > MAX_AGE_SECONDS or age < -CLOCK_SKEW_SECONDS:", "if False:",
                "a Google sign-in an hour old is refused"),
    "account": ("if not own or accounts.normalize_email(google_email) != own:", "if not own:",
                "another member's Google account is refused"),
    "undated-mint": ("elif purpose not in UNDATED_ALLOWED:", "elif False:",
                     "Google saying nothing about when cannot confirm a team deletion"),
    "undated-spend": ("and (said.get(\"dated\") is True or purpose in UNDATED_ALLOWED))", ")",
                      "an undated proof does not delete a team, however it was made"),
    "once": ("ok = (bool(row) and cur.rowcount == 1 and ", "ok = (bool(row) and ",
             "a proof works once, even when the request it came with was refused"),
    "person": ("          and said.get(\"person\") == person_key\n", "",
               "one person's proof does not work for another"),
    "purpose": (" and said.get(\"for\") == purpose\n", "\n",
                "a proof for closing a sign-in does not delete a team"),
    "expiry": ("row[\"expires_at\"] >= int(time.time())", "True",
               "an expired proof is refused"),
    "ticket-once": ("if not accounts.consume_oauth_state(str(data.get(\"jti\") or \"\"), TICKET_PURPOSE):",
                    "if False:", "a ticket works once"),
}

CHILD = r'''
import json, os, sys, time, types
CANARY = os.environ.get("RA_CANARY", "")
if CANARY:
    old, new = json.loads(os.environ["RA_PATCH"])
    path = os.path.join(os.environ["APP_ROOT"], "app", "reauth.py")
    src = open(path).read()
    if src.count(old) != 1:
        print("RESULT " + json.dumps({"canary_missing": old}))
        sys.exit(0)
    import app
    mod = types.ModuleType("app.reauth")
    mod.__file__, mod.__package__ = path, "app"
    sys.modules["app.reauth"] = mod
    exec(compile(src.replace(old, new), path, "exec"), mod.__dict__)
    app.reauth = mod

from fastapi.testclient import TestClient
from app import accounts, reauth, tenant_delete, threads
import app.main as main
import signin_mock as sm

for key, role in (("dana", "owner"), ("priya", "admin"), ("omar", "member"), ("maya", "member"),
                  ("lena", "member")):
    accounts.add(key, role)
    accounts.set_email(key, f"{key}@example.com")
mail = lambda key: f"{key}@example.com"
ACC, TEAM = reauth.ACCOUNT_DELETION, reauth.TEAM_DELETION

checks = []
def ck(name, cond, extra=None):
    checks.append([name, bool(cond), None if cond else extra])

def ctr(name):
    return int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)
def rows(prefix):
    return accounts._ensure().execute(
        "SELECT COUNT(*) FROM oauth_states WHERE substr(nonce, 1, 3) = ?", (prefix,)).fetchone()[0]
def enabled(key):
    return accounts.get(key)["disabled"] == 0

def phone(key):
    """A phone signed in as this person: a client and its bearer header."""
    c = TestClient(main.app)
    t = sm.phone_signin(TestClient(main.app), mail(key), phone=c)
    return c, {"Authorization": "Bearer " + t["access_token"]}

def confirm(who, purpose, as_email=None, auth_time=None, sheet=None):
    c, bearer = who
    return sm.google_confirm(c, as_email, purpose, auth_time=auth_time, auth=bearer,
                             sheet=sheet if sheet is not None else TestClient(main.app))

def close_signin(who, **body):
    c, bearer = who
    return c.post("/api/account/deletion-request", headers=bearer,
                  json={"confirm": "request-account-deletion", **body})

def delete_team(who, **body):
    """The phrase is right and the header is there, so the confirmation is what
    is being judged. The nonce is made up: were a proof ever let through here,
    the answer would be 409 and still nothing deleted."""
    c, bearer = who
    return c.post("/api/account/tenant-deletion", headers={**bearer, "x-jarvis-confirm": "delete-tenant"},
                  json={"confirm": tenant_delete.phrase_for(tenant_delete.slug()), "nonce": "n" * 24, **body})

def everything():
    omar, maya, dana, priya, lena = (phone(k) for k in ("omar", "maya", "dana", "priya", "lena"))
    now = int(time.time())

    # ── the round trip ────────────────────────────────────────────────────────────
    c0 = {n: ctr(n) for n in ("google_reauth_started", "google_reauth_proved")}
    p0 = rows("rp_")
    sheet = TestClient(main.app)
    got = confirm(omar, ACC, mail("omar"), sheet=sheet)
    proof = got.get("proof") or ""
    ck("a fresh Google sign-in by the person comes back as a proof",
       len(proof) >= 20 and got.get("purpose") == ACC and got.get("dated") == "1", got)
    ck("started and proved are each counted once, and one proof row is added",
       [ctr("google_reauth_started") - c0["google_reauth_started"],
        ctr("google_reauth_proved") - c0["google_reauth_proved"], rows("rp_") - p0] == [1, 1, 1])
    ck("the confirmation signs nobody in: the sheet has no session", sm.signed_in(sheet) is None)
    stored = [r[0] for r in accounts._ensure().execute("SELECT nonce FROM oauth_states")]
    ck("the proof is stored only as a hash",
       proof and proof not in stored and reauth._proof_row(proof) in stored and not any(proof in s for s in stored))

    # ── how recent the Google sign-in is ──────────────────────────────────────────
    s0, p0 = ctr("google_reauth_stale"), rows("rp_")
    got = confirm(omar, ACC, mail("omar"), auth_time=now - 3600)
    ck("a Google sign-in an hour old is refused",
       got.get("confirm_error") == "stale" and "proof" not in got and rows("rp_") == p0
       and ctr("google_reauth_stale") - s0 == 1, [got, ctr("google_reauth_stale") - s0, rows("rp_") - p0])
    ck("the refusal says what to do", "Sign in to Google again" in (got.get("message") or ""), got.get("message"))
    got = confirm(omar, ACC, mail("omar"), auth_time=now + 3600)
    ck("a Google sign-in dated in the future is refused", got.get("confirm_error") == "stale", got)
    got = confirm(omar, ACC, mail("omar"), auth_time=now - 200)
    ck("a Google sign-in a few minutes old is taken (the limit is not zero)",
       got.get("dated") == "1" and got.get("proof"), got)
    ck("the limit is five minutes unless the tenant sets it", reauth.MAX_AGE_SECONDS == 300, reauth.MAX_AGE_SECONDS)

    u0 = {n: ctr(n) for n in ("google_reauth_undated_accepted", "google_reauth_undated_refused")}
    undated_acc = confirm(maya, ACC, mail("maya"), auth_time="none")
    ck("Google saying nothing about when still confirms closing a sign-in, marked undated, and is counted",
       undated_acc.get("proof") and undated_acc.get("dated") == "0"
       and ctr("google_reauth_undated_accepted") - u0["google_reauth_undated_accepted"] == 1, undated_acc)
    p0 = rows("rp_")
    got = confirm(dana, TEAM, mail("dana"), auth_time="none")
    ck("Google saying nothing about when cannot confirm a team deletion",
       got.get("confirm_error") == "undated" and "proof" not in got and rows("rp_") == p0
       and ctr("google_reauth_undated_refused") - u0["google_reauth_undated_refused"] == 1, got)
    ck("and the owner is told to confirm with Apple", "Apple" in (got.get("message") or ""), got.get("message"))

    planted = "planted-undated-team-proof-" + "x" * 20
    accounts.put_oauth_state(reauth._proof_row(planted), json.dumps(
        {"kind": reauth.PROOF_KIND, "for": TEAM, "person": "dana", "dated": False}, sort_keys=True), now + 300)
    r0 = ctr("google_reauth_proof_refused")
    r = delete_team(dana, google_proof=planted)
    ck("an undated proof does not delete a team, however it was made",
       r.status_code == 401 and not tenant_delete.closed() and ctr("google_reauth_proof_refused") - r0 == 1,
       [r.status_code, tenant_delete.closed()])

    # ── whose Google account ──────────────────────────────────────────────────────
    w0, p0 = ctr("google_reauth_wrong_account"), rows("rp_")
    got = confirm(omar, ACC, mail("maya"))
    ck("another member's Google account is refused",
       got.get("confirm_error") == "wrong_account" and "proof" not in got and rows("rp_") == p0, got)
    got2 = confirm(omar, ACC, "stranger@example.net")
    ck("a stranger's Google account is refused, and both are counted",
       got2.get("confirm_error") == "wrong_account" and ctr("google_reauth_wrong_account") - w0 == 2,
       [got2, ctr("google_reauth_wrong_account") - w0])

    # ── the ticket ────────────────────────────────────────────────────────────────
    c, bearer = omar
    start = c.post("/api/account/confirm/google", headers=bearer, json={"purpose": ACC}).json()["start_url"]
    ck("the start address is this tenant's own /app/confirm", start.startswith("http://testserver/app/confirm?ticket="),
       start[:60])
    path = start[len("http://testserver"):]
    t0 = ctr("google_reauth_ticket_refused")
    first = TestClient(main.app).get(path, follow_redirects=False)
    second = TestClient(main.app).get(path, follow_redirects=False)
    ck("a ticket works once",
       first.status_code == 302 and second.status_code == 400 and ctr("google_reauth_ticket_refused") - t0 == 1,
       [first.status_code, second.status_code])
    forged = TestClient(main.app).get("/app/confirm?ticket=" + path.split("ticket=")[1][:-6] + "AAAAAA",
                                      follow_redirects=False)
    ck("a forged ticket is refused", forged.status_code == 400, forged.status_code)
    start = c.post("/api/account/confirm/google", headers=bearer, json={"purpose": ACC}).json()["start_url"]
    keep, reauth.TICKET_SECONDS = reauth.TICKET_SECONDS, -1
    late = TestClient(main.app).get(start[len("http://testserver"):], follow_redirects=False)
    reauth.TICKET_SECONDS = keep
    ck("a late ticket is refused", late.status_code == 400, late.status_code)
    ck("a member cannot ask to confirm a team deletion",
       c.post("/api/account/confirm/google", headers=bearer, json={"purpose": TEAM}).status_code == 403)
    ck("nobody signed in cannot ask at all",
       TestClient(main.app).post("/api/account/confirm/google", json={"purpose": ACC}).status_code == 401)
    ck("an unknown purpose is refused",
       c.post("/api/account/confirm/google", headers=bearer, json={"purpose": "anything"}).status_code == 422)
    ck("the proof goes only to the Jarvis app's own address",
       c.post("/api/account/confirm/google", headers=bearer,
              json={"purpose": ACC, "redirect": "https://evil.example/collect"}).status_code == 422)

    # ── the proof ─────────────────────────────────────────────────────────────────
    r0 = ctr("google_reauth_proof_refused")
    r = close_signin(omar, google_proof="not-a-proof-" + "z" * 20)
    ck("a made-up proof is refused and nothing changes",
       r.status_code == 401 and enabled("omar") and ctr("google_reauth_proof_refused") - r0 == 1, r.status_code)
    r = close_signin(omar)
    ck("no confirmation at all is refused", r.status_code == 422 and enabled("omar"), r.status_code)

    lena_proof = confirm(lena, ACC, mail("lena"))["proof"]
    r = close_signin(omar, google_proof=lena_proof)
    ck("one person's proof does not work for another",
       r.status_code == 401 and enabled("omar") and enabled("lena"), [r.status_code, enabled("omar")])
    r = close_signin(lena, google_proof=lena_proof)
    ck("and a wrong try spends it: its owner cannot use it afterwards", r.status_code == 401 and enabled("lena"),
       r.status_code)

    dana_acc = confirm(dana, ACC, mail("dana"))["proof"]
    r = delete_team(dana, google_proof=dana_acc)
    ck("a proof for closing a sign-in does not delete a team",
       r.status_code == 401 and not tenant_delete.closed(), [r.status_code, tenant_delete.closed()])
    dana_team = confirm(dana, TEAM, mail("dana"))
    ck("the owner's dated Google sign-in does make a team proof", dana_team.get("dated") == "1", dana_team)
    r = close_signin(dana, google_proof=dana_team.get("proof") or "x" * 24)
    ck("a proof for deleting a team does not close a sign-in", r.status_code == 401 and enabled("dana"), r.status_code)

    old = confirm(omar, ACC, mail("omar"))["proof"]
    accounts._ensure().execute("UPDATE oauth_states SET expires_at = ? WHERE nonce = ?",
                               (now - 1, reauth._proof_row(old)))
    accounts._ensure().commit()
    r = close_signin(omar, google_proof=old)
    ck("an expired proof is refused", r.status_code == 401 and enabled("omar"), [r.status_code, enabled("omar")])
    ck("a proof lasts five minutes", reauth.PROOF_SECONDS == 300)

    again = confirm(dana, ACC, mail("dana"))["proof"]
    r1 = close_signin(dana, google_proof=again)
    r2 = close_signin(dana, google_proof=again)
    ck("the only owner cannot close their own sign-in, proof or not", r1.status_code == 422 and enabled("dana"),
       r1.status_code)
    ck("a proof works once, even when the request it came with was refused", r2.status_code == 401,
       [r1.status_code, r2.status_code])

    code, verifier = sm.phone_code(TestClient(main.app), mail("omar"))
    r = close_signin(omar, google_proof=code)
    ck("a sign-in code is not a proof", r.status_code == 401 and enabled("omar"), r.status_code)
    spare = confirm(omar, ACC, mail("omar"))["proof"]
    r = TestClient(main.app).post("/api/app/exchange", json={"code": spare, "verifier": verifier,
                                                             "device_name": "x", "platform": "ios"})
    ck("a proof is not a sign-in code", r.status_code in (400, 401), r.status_code)

    # ── a PIN is not an answer ────────────────────────────────────────────────────
    g0 = ctr("signin_pin_refused_removed")
    r = close_signin(omar, pin="abcd-1234-wxyz", google_proof=spare)
    ck("a PIN in the request is answered 410, counted, and nothing changes",
       r.status_code == 410 and "PIN sign-in was removed" in r.json().get("detail", "") and enabled("omar")
       and ctr("signin_pin_refused_removed") - g0 == 1, [r.status_code, r.text[:120]])
    r = delete_team(dana, pin="abcd-1234-wxyz")
    ck("the same for a team deletion", r.status_code == 410 and not tenant_delete.closed(), r.status_code)

    # ── and the real thing ────────────────────────────────────────────────────────
    s0 = ctr("google_reauth_proof_spent")
    r = close_signin(omar, google_proof=spare)
    body = r.json()
    ck("a dated proof closes the person's own sign-in",
       r.status_code == 200 and body.get("deleted") is False and body.get("deactivated") is True
       and not enabled("omar") and ctr("google_reauth_proof_spent") - s0 == 1, [r.status_code, body])
    ck("the answer says it was Google and that the sign-in time was checked",
       body.get("confirmed_with") == {"by": "google", "sign_in_time_checked": True}, body.get("confirmed_with"))
    r = close_signin(maya, google_proof=undated_acc["proof"])
    ck("an undated proof closes a sign-in, and the answer says the time was not checked",
       r.status_code == 200 and not enabled("maya")
       and r.json().get("confirmed_with") == {"by": "google", "sign_in_time_checked": False},
       [r.status_code, r.json().get("confirmed_with")])

    c, bearer = priya
    start = c.post("/api/account/confirm/google", headers=bearer, json={"purpose": ACC}).json()["start_url"]
    accounts.set_disabled("priya", True)
    a0 = ctr("google_reauth_proved")
    resp, app_url = sm._walk(TestClient(main.app), start[len("http://testserver"):], None, {"email": mail("priya")})
    ck("an account turned off in the meantime gets no proof",
       "confirm_error=account_off" in (app_url or "") and ctr("google_reauth_proved") == a0, app_url)

# A check that wrongly passes (a canary) can leave someone signed out and the
# steps after it without a session. The checks made so far are still reported.
try:
    everything()
    ck("the run reached its last step", True)
except Exception as exc:
    ck("the run reached its last step", False, f"{type(exc).__name__}: {exc}")
print("RESULT " + json.dumps({"checks": checks}))
'''


def run(canary: str = ""):
    with tempfile.TemporaryDirectory(prefix="verify-reauth-") as tmp:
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
            "lena": {"name": "Lena Agent", "display_name": "Lena", "roles": ["member"]},
        }}
        (box / "identity.json").write_text(json.dumps(team))
        (box / "runtime.json").write_text(json.dumps(
            {"client": {"timezone": "America/Chicago", "slug": "lt"},
             "skills": {"leads": {"source": "store"}}}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_", "RA_"))}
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
            "APP_SESSION_SECRET": "verify-reauth-session-secret",
            "APP_COOKIE_SECURE": "0",
            "APP_PUBLIC_ORIGIN": "http://testserver",
            "APP_GOOGLE_OAUTH_MOCK": "1",
            "APP_TENANT_SLUG": "lt",
            "APP_LOGIN_MAX_FAILURES": "1000",
        })
        if canary:
            old, new, _ = CANARIES[canary]
            env.update({"RA_CANARY": canary, "RA_PATCH": json.dumps([old, new])})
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
    """True when the canary fired: the line was there, and its check failed."""
    result = run(name)
    target = CANARIES[name][2]
    if not result or "canary_missing" in result:
        print(f"  CANARY {name}: DID NOT RUN (the line it rewrites is not in app/reauth.py)")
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
            print("the line this canary rewrites is not in app/reauth.py")
            return 2
        return report(result)
    result = run()
    return report(result) if result else 1


if __name__ == "__main__":
    sys.exit(main())
