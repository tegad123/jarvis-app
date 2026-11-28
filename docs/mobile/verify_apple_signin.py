#!/usr/bin/env python3
"""Sign in with Apple on the server (app/apple_signin.py).

Runs the real app in a child process (FastAPI TestClient) on temp SQLite
files with the lead-tracker stubs for the shared skills modules. Never a live
tenant, and nothing here talks to Apple: the two doors to Apple
(apple_signin._fetch_keys and apple_signin._post_form) are replaced by a
stand-in that answers in Apple's shapes. Its key set is a JWKS like
https://appleid.apple.com/auth/keys; identity tokens carry Apple's claims
and are RS256-signed with the matching private key; its token endpoint
checks the ES256 client secret the way Apple does and answers
{"error": "invalid_client"} or {"error": "invalid_grant"} with 400.

Four runs:

  main        Apple sign-in on, Apple key configured.
              - a verified email that is one member's sign-in email links
                and signs in; the token is that person and role
              - the same Apple Account later signs in by its Apple id, even
                when the email in the token has changed
              - refused, with no link and no phone row: a token signed by
                another key, alg none, HS256 with the public key, an unknown
                kid, another app's audience, another issuer, an expired
                token, a nonce the token was not made for, a nonce this
                server never issued, a replayed token
              - refused: an unverified email, a Hide My Email address, an
                address nobody has, a switched-off member, and a second
                Apple Account claiming a member who already has one
              - linking from a signed-in session works with a Hide My Email
                address; that Apple Account then signs in as that person;
                the same Apple Account cannot be linked to someone else; an
                operator session cannot link
              - the refresh token is stored encrypted, not in the clear
              - unlinking revokes at Apple and removes the row
              - closing the sign-in with a fresh Apple sign-in: another
                person's Apple Account is refused, a PIN is refused (410),
                the right one turns the sign-in off, revokes at Apple, and
                ends the phone's token
              - Apple's keys unreadable: 503 with nothing cached, and the
                cached keys keep working, counted
  off         APP_APPLE_AUDIENCES unset: methods says apple false, every
              route answers 404, and the table is never created.
  nokey       No Apple key: sign-in still works, nothing is stored to
              revoke, unlinking says Apple was not told, and both are
              counted.
  teamdelete  The owner deletes the team with a fresh Apple sign-in: another
              person's Apple Account, a forged token and a PIN are each
              refused and delete nothing. The deletion revokes every link at
              Apple and leaves no row behind (the closure marker survives
              reconcile).

Canaries, each of which must turn checks red:

    --canary-signature   the signature check accepts anything
    --canary-nonce       a nonce can be spent twice
    --canary-email       an unverified or hidden email is trusted
    --canary-revoke      revoking does nothing
    --canary-wipe-count  the revoke after a team deletion bumps counters

    LT_PYTHONPATH=/path/to/site-packages python3 docs/mobile/verify_apple_signin.py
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
import base64, hashlib, hmac, json, os, secrets, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0, os.environ["VERIFY_DOCS"])
import signin_mock
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from fastapi.testclient import TestClient
from app import accounts, apple_signin as apple, tenant_delete, threads
import app.main as main

MODE, CANARY = os.environ["APPLE_MODE"], os.environ.get("CANARY", "")
BUNDLE, TEAM, KEY_ID = "com.34dev.jarvis", "TESTTEAM01", "TESTKEYID1"
ISSUER = "https://appleid.apple.com"
box = Path(os.environ["HERMES_HOME"]).parent
for label, path in (("accounts", accounts.DB_PATH), ("threads", threads.DB_PATH)):
    if not str(Path(path).resolve()).startswith(str(box.resolve())):
        raise SystemExit(f"REFUSING: {label} store resolved outside the box: {path}")

P = F = 0
def ck(name, cond, extra=""):
    global P, F
    P, F = P + bool(cond), F + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra != "" and not cond else ""))

b64e = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip("=")
b64d = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
seg = lambda obj: b64e(json.dumps(obj, separators=(",", ":")).encode())

# ── the stand-in for Apple ───────────────────────────────────────────────────
APPLE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = "T8tIJ1zSrO"
EC_KEY = serialization.load_pem_private_key(Path(os.environ["TEST_P8"]).read_bytes(), password=None)
CODES, REFRESH, REVOKED, CALLS = {}, {}, [], []
keys_down = [False]

def jwks():
    nums = APPLE_KEY.public_key().public_numbers()
    return {"keys": [{"kty": "RSA", "kid": KID, "use": "sig", "alg": "RS256",
                      "n": b64e(nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")), "e": "AQAB"}]}

def fetch_keys():
    CALLS.append("keys")
    if keys_down[0]:
        raise OSError("apple is unreachable")
    return jwks()

def secret_ok(fields):
    try:
        h, p, sig = fields["client_secret"].split(".")
        head, pay, raw = json.loads(b64d(h)), json.loads(b64d(p)), b64d(sig)
        EC_KEY.public_key().verify(
            encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
            f"{h}.{p}".encode(), ec.ECDSA(hashes.SHA256()))
        return (head.get("alg") == "ES256" and head.get("kid") == KEY_ID and pay.get("iss") == TEAM
                and pay.get("aud") == ISSUER and pay.get("sub") == fields.get("client_id") == BUNDLE
                and time.time() < pay.get("exp", 0) <= time.time() + 15777000)
    except Exception:
        return False

def post_form(url, fields):
    CALLS.append(url.rsplit("/", 1)[-1])
    if not secret_ok(fields):
        return 400, {"error": "invalid_client"}
    if url == apple.TOKEN_URL:
        code = fields.get("code")
        if fields.get("grant_type") != "authorization_code" or code not in CODES:
            return 400, {"error": "invalid_grant"}
        sub = CODES.pop(code)
        refresh = "rt." + secrets.token_urlsafe(24)
        REFRESH[refresh] = sub
        return 200, {"access_token": "at." + secrets.token_urlsafe(24), "token_type": "Bearer",
                     "expires_in": 3600, "refresh_token": refresh, "id_token": "not.read.here"}
    if url == apple.REVOKE_URL:
        REVOKED.append(fields.get("token"))
        return 200, {}
    return 404, {}

apple._fetch_keys = fetch_keys
apple._post_form = post_form

def auth_code(sub):
    code = "c." + secrets.token_urlsafe(24)
    CODES[code] = sub
    return code

def id_token(sub, email, nonce, key=APPLE_KEY, alg="RS256", kid=KID, private=False, **over):
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": BUNDLE, "exp": now + 600, "iat": now, "sub": sub,
              "nonce": hashlib.sha256(nonce.encode()).hexdigest(), "c_hash": "c_hash", "email": email,
              "email_verified": True, "auth_time": now, "nonce_supported": True}
    if private:
        claims["is_private_email"] = True
    claims.update(over)
    signing_input = seg({"kid": kid, "alg": alg}) + "." + seg(claims)
    if alg == "none":
        return signing_input + "."
    if alg == "HS256":
        pem = APPLE_KEY.public_key().public_bytes(serialization.Encoding.PEM,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo)
        return signing_input + "." + b64e(hmac.new(pem, signing_input.encode(), hashlib.sha256).digest())
    return signing_input + "." + b64e(key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256()))

if CANARY == "signature":
    apple._verify_rs256 = lambda key, signing_input, signature: True
if CANARY == "nonce":
    accounts.consume_oauth_state = lambda nonce, purpose: True
if CANARY == "email":
    apple.verified_own_email = lambda claims: accounts.normalize_email(str(claims.get("email") or "")) or None
if CANARY == "revoke":
    apple._revoke_at_apple = lambda cipher, client_id, count=True: True
if CANARY == "wipe-count":
    apple.revoke_links_after_wipe = lambda rows: sum(
        not apple._revoke_at_apple(row.get("token_cipher"), row["client_id"]) for row in rows)

# ── the ledger ───────────────────────────────────────────────────────────────
def q(sql, args=()):
    conn = sqlite3.connect(f"file:{accounts.DB_PATH}?mode=ro", uri=True)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()

def has_table():
    return bool(q("SELECT 1 FROM sqlite_master WHERE type='table' AND name='apple_identities'"))

def links():
    if not has_table():
        return []
    return sorted(q("SELECT person_key, apple_sub, linked_how, token_cipher IS NOT NULL FROM apple_identities"))

def phones():
    return q("SELECT count(*) FROM app_devices")[0][0] if q(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_devices'") else 0

ctr = lambda name: int(((threads.all_counters() or {}).get(name) or {}).get("value") or 0)
def feed_kinds():
    path = Path(os.environ["JARVIS_ACTIVITY_FEED"])
    return [json.loads(line).get("kind") for line in path.read_text().splitlines()] if path.is_file() else []

c = TestClient(main.app)
bearer = lambda tokens: {"Authorization": "Bearer " + tokens["access_token"]}

def nonce():
    r = c.post("/api/app/apple/nonce")
    assert r.status_code == 200, r.text
    return r.json()["nonce"]

def signin(sub, email, code=True, token=None, use_nonce=None, **over):
    n = use_nonce or nonce()
    body = {"identity_token": token or id_token(sub, email, n, **over), "nonce": n,
            "device_name": "Test iPhone", "platform": "ios"}
    if code:
        body["authorization_code"] = auth_code(sub)
    return c.post("/api/app/apple", json=body)

def refused(label, want, r, before):
    ck(label, r.status_code == want and (links(), phones()) == before, [r.status_code, r.text[:120]])

for key, email in (("dana", "dana@demo.example"), ("omar", "omar@demo.example"), ("priya", "priya@demo.example"),
                   ("maya", "maya@demo.example")):
    accounts.add(key)
    accounts.set_email(key, email)

if MODE == "off":
    print("── Apple sign-in is off unless configured")
    ck("methods says apple is not offered", c.get("/api/auth/methods").json().get("apple") is False)
    ck("the nonce route answers 404", c.post("/api/app/apple/nonce").status_code == 404)
    n = "n" * 43
    r = c.post("/api/app/apple", json={"identity_token": id_token("sub-omar", "omar@demo.example", n), "nonce": n})
    ck("a genuine token is not accepted", r.status_code == 404, r.status_code)
    ck("no table was made and no phone signed in", not has_table() and phones() == 0)

elif MODE == "nokey":
    print("── no Apple key: sign-in works, nothing to revoke, and it says so")
    c0 = {k: ctr(k) for k in ("apple_code_exchange_skipped_unconfigured", "apple_revoke_skipped_unconfigured")}
    r = signin("sub-omar", "omar@demo.example")
    ck("a verified email signs in", r.status_code == 200 and r.json().get("person_key") == "omar", r.text[:160])
    ck("the link has no stored token", links() == [("omar", "sub-omar", "verified email", 0)], links())
    ck("Apple's token endpoint was not called", "token" not in CALLS, CALLS)
    ck("the missing exchange is counted",
       ctr("apple_code_exchange_skipped_unconfigured") == c0["apple_code_exchange_skipped_unconfigured"] + 1)
    st = c.get("/api/apple/link", headers=bearer(r.json())).json()
    ck("status says linked and not revocable", st.get("linked") is True and st.get("revocable") is False, st)
    d = c.request("DELETE", "/api/apple/link", headers=bearer(r.json()))
    ck("unlinking says Apple was not told and how to finish on the iPhone",
       d.status_code == 200 and d.json().get("revoked_at_apple") is False
       and "Stop Using Apple Account" in (d.json().get("detail") or ""), d.text[:200])
    ck("the row is gone and no revoke was sent", links() == [] and "revoke" not in CALLS, [links(), CALLS])
    ck("the skipped revoke is counted",
       ctr("apple_revoke_skipped_unconfigured") == c0["apple_revoke_skipped_unconfigured"] + 1)

elif MODE == "teamdelete":
    print("── deleting the team revokes every Apple link and leaves no row behind")
    a = signin("sub-omar", "omar@demo.example")
    b = signin("sub-priya", "priya@demo.example")
    ck("two people are linked with stored tokens",
       [row[0] for row in links()] == ["omar", "priya"] and all(row[3] for row in links()), links())
    d = signin("sub-dana", "dana@demo.example")
    ck("the owner signs in with Apple", d.status_code == 200 and d.json().get("role") == "owner", d.text[:160])
    held = sorted(REFRESH)
    hdr = {"X-Jarvis-Confirm": "delete-tenant", **bearer(d.json())}
    rows = lambda: (len(links()), q("SELECT count(*) FROM accounts")[0][0], tenant_delete.closed())

    def delete(**proof):
        ch = c.post("/api/account/tenant-deletion/challenge", headers=hdr).json()
        return c.post("/api/account/tenant-deletion", headers=hdr,
                      json={"confirm": ch["phrase"], "nonce": ch["nonce"], **proof})

    was = rows()
    ck("with no fresh sign-in the deletion is refused (422) and deletes nothing",
       delete().status_code == 422 and rows() == was and was[0] == 3 and was[2] is False, rows())
    ck("with a PIN in its place it is refused (410) and deletes nothing",
       delete(pin="aaaa-bbbb-cccc").status_code == 410 and rows() == was, rows())
    n = nonce()
    r = delete(apple_identity_token=id_token("sub-omar", "omar@demo.example", n), apple_nonce=n)
    ck("omar's Apple Account cannot delete the owner's team (401); nothing is deleted",
       r.status_code == 401 and rows() == was, [r.status_code, rows()])
    n = nonce()
    r = delete(apple_identity_token=id_token("sub-dana", "dana@demo.example", n, key=OTHER_KEY), apple_nonce=n)
    ck("a forged token for the owner's Apple Account cannot either", r.status_code == 401 and rows() == was,
       [r.status_code, rows()])
    n = nonce()
    r = delete(apple_identity_token=id_token("sub-dana", "dana@demo.example", n), apple_nonce="m" * 43)
    ck("nor the owner's token with a nonce it was not made for", r.status_code == 401 and rows() == was,
       [r.status_code, rows()])
    n = nonce()
    done = delete(apple_identity_token=id_token("sub-dana", "dana@demo.example", n), apple_nonce=n)
    ck("the owner's own fresh Apple sign-in deletes the team, and the answer says what confirmed it",
       done.status_code == 200 and done.json().get("deleted_local") is True
       and done.json().get("confirmed_with") == {"by": "apple", "sign_in_time_checked": True}, done.text[:300])
    ck("all three refresh tokens were revoked at Apple", sorted(REVOKED) == held and len(held) == 3, [REVOKED, held])
    ck("the answer does not claim an Apple link is left", "Apple sign-in links" not in json.dumps(done.json()))
    tenant_delete.reconcile()
    ck("no row was written after the wipe: the closure marker survives reconcile", tenant_delete.closed() is True)
    left = {k: v.get("value") for k, v in (threads.all_counters() or {}).items() if k.startswith("apple_")}
    ck("revoking after the wipe wrote no counter into the emptied database", left == {}, left)
    ck("Apple sign-in is refused afterwards", c.post("/api/app/apple/nonce").status_code == 401)

else:
    names = ("apple_linked", "apple_signed_in", "apple_token_refused", "apple_signin_unknown",
             "apple_signin_second_account_refused", "apple_link_refused", "apple_unlinked", "apple_revoked",
             "apple_proof_refused", "apple_keys_fetch_failed", "app_device_signed_in", "account_deletion_requested")
    c0 = {k: ctr(k) for k in names}
    ck("methods offers apple", c.get("/api/auth/methods").json().get("apple") is True)

    print("── 1. a verified email that is a member's sign-in email links and signs in")
    before = (links(), phones())
    r = signin("sub-omar", "omar@demo.example")
    omar = r.json()
    ck("signed in as omar, a member", r.status_code == 200 and omar.get("person_key") == "omar"
       and omar.get("role") == "member", r.text[:200])
    ck("ledger: no link and no phone before; one link, one phone after",
       before == ([], 0) and links() == [("omar", "sub-omar", "verified email", 1)] and phones() == 1,
       [before, links(), phones()])
    sess = c.get("/api/session", headers=bearer(omar))
    ck("the phone token is omar's session", sess.status_code == 200 and sess.json().get("person_key") == "omar")
    cipher = q("SELECT token_cipher FROM apple_identities WHERE person_key='omar'")[0][0]
    ck("the refresh token Apple issued is stored encrypted, not in the clear",
       len(REFRESH) == 1 and bytes(cipher) and next(iter(REFRESH)).encode() not in bytes(cipher))
    ck("counters and feed moved", ctr("apple_linked") == c0["apple_linked"] + 1
       and ctr("apple_signed_in") == c0["apple_signed_in"] + 1 and "apple.linked" in feed_kinds())

    print("── 2. the same Apple Account signs in by its Apple id from then on")
    r = signin("sub-omar", "x9k2@privaterelay.appleid.com", private=True)
    ck("omar again, with a different email in the token", r.status_code == 200 and r.json().get("person_key") == "omar")
    ck("still one link; a second phone row", len(links()) == 1 and phones() == 2, [links(), phones()])

    print("── 3. tokens that are not Apple's, not for this app, or not for this sign-in")
    before = (links(), phones())
    refused("signed by another key", 401, signin("sub-dana", "dana@demo.example", key=OTHER_KEY), before)
    refused("alg none", 401, signin("sub-dana", "dana@demo.example", alg="none"), before)
    refused("HS256 with the public key as the secret", 401, signin("sub-dana", "dana@demo.example", alg="HS256"), before)
    refused("an unknown key id", 401, signin("sub-dana", "dana@demo.example", kid="nope"), before)
    refused("another app's audience", 401, signin("sub-dana", "dana@demo.example", aud="com.example.other"), before)
    refused("another issuer", 401, signin("sub-dana", "dana@demo.example", iss="https://accounts.example"), before)
    refused("expired", 401, signin("sub-dana", "dana@demo.example", exp=int(time.time()) - 3600), before)
    n1, n2 = nonce(), nonce()
    refused("a nonce the token was not made for", 401,
            signin("sub-dana", "dana@demo.example", token=id_token("sub-dana", "dana@demo.example", n1), use_nonce=n2), before)
    made_up = secrets.token_urlsafe(32)
    refused("a nonce this server never issued", 401, signin("sub-dana", "dana@demo.example", use_nonce=made_up), before)
    n3 = nonce()
    tok = id_token("sub-dana", "dana@demo.example", n3)
    first = signin("sub-dana", "dana@demo.example", token=tok, use_nonce=n3)
    ck("companion: that genuine token signs dana in once",
       first.status_code == 200 and first.json().get("role") == "owner", first.text[:160])
    before = (links(), phones())
    refused("the same token and nonce a second time", 401,
            signin("sub-dana", "dana@demo.example", token=tok, use_nonce=n3), before)
    ck("each refusal was counted", ctr("apple_token_refused") == c0["apple_token_refused"] + 10,
       ctr("apple_token_refused") - c0["apple_token_refused"])

    print("── 4. genuine tokens that are nobody on this team")
    before = (links(), phones())
    refused("an unverified email that is priya's", 403,
            signin("sub-priya", "priya@demo.example", email_verified="false"), before)
    r = signin("sub-priya", "priya@demo.example", private=True)
    refused("an address Apple marks as hidden", 403, r, before)
    r = signin("sub-relay", "ab12@privaterelay.appleid.com", private=True)
    refused("a Hide My Email address", 403, r, before)
    ck("the Hide My Email refusal says what to do", "link Apple in Settings" in r.json().get("detail", ""))
    refused("an address nobody has", 403, signin("sub-x", "stranger@demo.example"), before)
    refused("a second Apple Account claiming omar's email", 403, signin("sub-omar-2", "omar@demo.example"), before)
    accounts.set_disabled("priya", True)
    refused("a switched-off member's email", 403, signin("sub-priya", "priya@demo.example"), before)
    accounts.set_disabled("priya", False)
    r = signin("sub-priya", "priya@demo.example", email_verified="true")
    ck("companion: the same address, verified and enabled, signs priya in",
       r.status_code == 200 and r.json().get("role") == "admin", r.text[:160])
    priya = r.json()

    print("── 5. linking from a signed-in session")
    m = signin_mock.phone_signin(TestClient(main.app), "maya@demo.example", device_name="Maya", phone=c)
    ck("maya, signed in with Google, is not linked",
       m.get("person_key") == "maya" and c.get("/api/apple/link", headers=bearer(m)).json().get("linked") is False)
    n = nonce()
    r = c.post("/api/apple/link", headers=bearer(m), json={
        "identity_token": id_token("sub-maya", "zz77@privaterelay.appleid.com", n, private=True), "nonce": n,
        "authorization_code": auth_code("sub-maya")})
    ck("linked with a Hide My Email address", r.status_code == 200 and r.json().get("linked") is True
       and r.json().get("revocable") is True, r.text[:200])
    ck("ledger: maya's link came from her session", ("maya", "sub-maya", "signed-in session", 1) in links(), links())
    r = signin("sub-maya", "zz77@privaterelay.appleid.com", private=True)
    ck("that Apple Account now signs in as maya", r.status_code == 200 and r.json().get("person_key") == "maya")
    n = nonce()
    r = c.post("/api/apple/link", headers=bearer(priya), json={
        "identity_token": id_token("sub-maya", "zz77@privaterelay.appleid.com", n, private=True), "nonce": n})
    ck("it cannot also be linked to priya", r.status_code == 409 and len([x for x in links() if x[1] == "sub-maya"]) == 1)
    n = nonce()
    ck("no session, no link", c.post("/api/apple/link", json={
        "identity_token": id_token("sub-q", "q@demo.example", n), "nonce": n}).status_code == 401)
    op = TestClient(main.app)
    op.post("/api/login", json={"passphrase": os.environ["APP_PASSPHRASE"]})
    n = nonce()
    r = op.post("/api/apple/link", json={"identity_token": id_token("sub-op", "op@demo.example", n), "nonce": n})
    ck("an operator session cannot link", r.status_code == 403 and not [x for x in links() if x[1] == "sub-op"], r.status_code)

    print("── 6. unlinking revokes at Apple")
    maya_refresh = [t for t, sub in REFRESH.items() if sub == "sub-maya"]
    r = c.request("DELETE", "/api/apple/link", headers=bearer(m))
    ck("unlinked and revoked", r.status_code == 200 and r.json().get("revoked_at_apple") is True, r.text[:200])
    ck("Apple got maya's refresh token, and only hers", REVOKED == maya_refresh and len(maya_refresh) == 1, [REVOKED, maya_refresh])
    ck("the row is gone", not [x for x in links() if x[0] == "maya"])
    before = (links(), phones())
    refused("that Apple Account no longer signs in", 403, signin("sub-maya", "zz77@privaterelay.appleid.com", private=True), before)
    ck("a second unlink finds nothing", c.request("DELETE", "/api/apple/link", headers=bearer(m)).status_code == 404)

    print("── 7. closing the sign-in with a fresh Apple sign-in")
    confirm = {"confirm": "request-account-deletion"}
    r = c.post("/api/account/deletion-request", headers=bearer(omar), json=confirm)
    ck("neither Google nor Apple: refused, omar still enabled", r.status_code == 422 and accounts.get("omar")["disabled"] == 0)
    r = c.post("/api/account/deletion-request", headers=bearer(omar), json={**confirm, "pin": "aaaa-bbbb-cccc"})
    ck("a PIN: refused (410), omar still enabled", r.status_code == 410 and accounts.get("omar")["disabled"] == 0, r.status_code)
    n = nonce()
    r = c.post("/api/account/deletion-request", headers=bearer(omar), json={
        **confirm, "apple_identity_token": id_token("sub-dana", "dana@demo.example", n), "apple_nonce": n})
    ck("dana's Apple Account cannot close omar's sign-in", r.status_code == 401 and accounts.get("omar")["disabled"] == 0, r.status_code)
    n = nonce()
    r = c.post("/api/account/deletion-request", headers=bearer(omar), json={
        **confirm, "apple_identity_token": id_token("sub-omar", "omar@demo.example", n, key=OTHER_KEY), "apple_nonce": n})
    ck("a forged token cannot either", r.status_code == 401 and accounts.get("omar")["disabled"] == 0, r.status_code)
    omar_refresh = [t for t, sub in REFRESH.items() if sub == "sub-omar"]
    n = nonce()
    r = c.post("/api/account/deletion-request", headers=bearer(omar), json={
        **confirm, "apple_identity_token": id_token("sub-omar", "omar@demo.example", n), "apple_nonce": n})
    body = r.json()
    ck("omar's own Apple Account does: pending, deactivated, not deleted",
       r.status_code == 200 and body.get("deletion") == "pending" and body.get("deactivated") is True
       and body.get("deleted") is False, r.text[:200])
    ck("the answer says Apple was told", body.get("apple") == {"unlinked": True, "revoked_at_apple": True}, body.get("apple"))
    ck("omar's refresh token was revoked at Apple", omar_refresh and set(omar_refresh) <= set(REVOKED), [omar_refresh, REVOKED])
    ck("ledger: omar is off, has no link, and one request is pending",
       accounts.get("omar")["disabled"] == 1 and not [x for x in links() if x[0] == "omar"]
       and q("SELECT status, person_key FROM deletion_requests") == [("pending", "omar")])
    ck("the phone token is refused", c.get("/api/session", headers=bearer(omar)).status_code == 401)
    before = (links(), phones())
    refused("omar's Apple Account no longer signs in", 403, signin("sub-omar", "omar@demo.example"), before)

    print("── 8. Apple's keys unreadable")
    keys_down[0] = True
    r = signin("sub-dana", "dana@demo.example")
    ck("the keys read earlier keep working", r.status_code == 200 and r.json().get("person_key") == "dana", r.text[:120])
    apple._reset_key_cache()
    before = (links(), phones())
    r = signin("sub-dana", "dana@demo.example")
    refused("nothing cached: 503, not a sign-in", 503, r, before)
    ck("the failed read is counted", ctr("apple_keys_fetch_failed") > c0["apple_keys_fetch_failed"])
    keys_down[0] = False
    ck("Apple back: dana signs in again", signin("sub-dana", "dana@demo.example").status_code == 200)

    print("── counters, before and after")
    delta = {k: ctr(k) - c0[k] for k in names}
    print("   " + json.dumps(delta, sort_keys=True))
    ck("counter deltas are the ones this run caused",
       delta["apple_linked"] == 4 and delta["apple_unlinked"] == 2 and delta["apple_revoked"] == 2
       and delta["apple_signin_second_account_refused"] == 1 and delta["apple_link_refused"] == 1
       and delta["apple_proof_refused"] == 1 and delta["account_deletion_requested"] == 1
       and delta["apple_signed_in"] == delta["app_device_signed_in"] - 1, delta)

print("RESULT " + json.dumps({"pass": P, "fail": F}))
'''

CANARIES = ("signature", "nonce", "email", "revoke", "wipe-count")


def run(mode: str, canary: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="verify-apple-") as tmp:
        box = pathlib.Path(tmp)
        hermes = box / "hermes"
        shared = box / "skills" / "_shared"
        shared.mkdir(parents=True)
        for name, src in vlt.SHARED.items():
            (shared / name).write_text(src)
        (hermes / "state").mkdir(parents=True)
        team = {"people": {
            "dana": {"name": "Dana Owner", "display_name": "Dana", "roles": ["owner"]},
            "priya": {"name": "Priya Admin", "display_name": "Priya", "roles": ["admin"]},
            "omar": {"name": "Omar Agent", "display_name": "Omar", "roles": ["member"]},
            "maya": {"name": "Maya Agent", "display_name": "Maya", "roles": ["member"]},
        }}
        (shared / "identity.json").write_text(json.dumps(team))
        (shared / "runtime.json").write_text(json.dumps(
            {"client": {"timezone": "America/Chicago", "slug": "apl"},
             "skills": {"leads": {"source": "store"}}}))
        extra = os.environ.get("LT_PYTHONPATH", "")
        sys.path[:0] = [p for p in (extra,) if p]
        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        p8 = box / "AuthKey_TESTKEYID1.p8"
        p8.write_bytes(ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "APP_", "ANTHROPIC", "HERMES_"))}
        env.update({
            "APP_ROOT": str(APP_ROOT),
            "PYTHONPATH": os.pathsep.join(x for x in (extra, str(APP_ROOT)) if x),
            "HOME": str(box),
            "HERMES_HOME": str(hermes),
            "JARVIS_SKILLS_ROOT": str(box / "skills"),
            "LT_RUNTIME": str(shared / "runtime.json"),
            "LT_IDENTITY": str(shared / "identity.json"),
            "JARVIS_IDENTITY_CONFIG": str(shared / "identity.json"),
            "JARVIS_RUNTIME_CONFIG": str(shared / "runtime.json"),
            "JARVIS_LEADS_DB": str(hermes / "state" / "leads.db"),
            "JARVIS_ACCOUNTS_DB": str(hermes / "state" / "accounts.db"),
            "JARVIS_THREADS_DB": str(hermes / "state" / "threads.db"),
            "JARVIS_TASKS_DB": str(hermes / "state" / "tasks.db"),
            "JARVIS_ACTIVITY_FEED": str(hermes / "state" / "activity_feed.jsonl"),
            "JARVIS_TEAM_FILE": str(hermes / "state" / "team.json"),
            "JARVIS_ATTACHMENTS_DIR": str(hermes / "attachments"),
            "JARVIS_TRANSCRIBE_SPOOL": str(hermes / "spool"),
            "JARVIS_PLATFORM_SQLITE": str(hermes / "state" / "platform.sqlite"),
            "JARVIS_SWITCH_SENTINEL": "off",
            "JARVIS_TENANT_DELETE_TEST": "1",
            "APP_SESSION_SECRET": "verify-apple-session-secret",
            "APP_PASSPHRASE": "verify-apple-operator-pass",
            "APP_COOKIE_SECURE": "0",
            "APP_TENANT_SLUG": "apl",
            "APP_LOGIN_MAX_FAILURES": "1000",
            "APP_GOOGLE_TOKEN_KEY": Fernet.generate_key().decode(),
            # Google is the app's own stand-in for it: one person signs in that way before linking Apple.
            "APP_GOOGLE_OAUTH_MOCK": "1", "APP_PUBLIC_ORIGIN": "http://testserver",
            "VERIFY_DOCS": str(APP_ROOT / "docs"),
            "APPLE_MODE": mode,
            "CANARY": canary,
            "TEST_P8": str(p8),
        })
        if mode != "off":
            env["APP_APPLE_AUDIENCES"] = "com.34dev.jarvis"
        if mode in ("main", "teamdelete"):
            env.update({"APP_APPLE_TEAM_ID": "TESTTEAM01", "APP_APPLE_KEY_ID": "TESTKEYID1",
                        "APP_APPLE_KEY_FILE": str(p8)})
        proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=str(APP_ROOT),
                              capture_output=True, text=True, timeout=300)
    lines = proc.stdout.splitlines()
    for line in lines:
        if not line.startswith("RESULT "):
            print(line)
    result = [ln for ln in lines if ln.startswith("RESULT ")]
    if not result:
        print(proc.stderr[-4000:])
        return {"pass": 0, "fail": 1}
    return json.loads(result[-1][7:])


def main() -> int:
    canary = next((name for name in CANARIES if f"--canary-{name}" in sys.argv), "")
    if canary:
        print(f"[CANARY: {canary}] checks below are expected to go red")
    total = {"pass": 0, "fail": 0}
    for mode in ("main", "off", "nokey", "teamdelete"):
        print(f"\n═══ {mode} ═══")
        got = run(mode, canary)
        total = {k: total[k] + got[k] for k in total}
    print(f"\n{total['pass']}/{total['pass'] + total['fail']} passed")
    return 0 if total["fail"] == 0 and total["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
