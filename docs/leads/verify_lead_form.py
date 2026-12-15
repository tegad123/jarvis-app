#!/usr/bin/env python3
"""The lead form's qualifying questions (budget, pre-approved, timeline,
rent/own, lease expiration) and Detailed notes.

Runs the real lead routes on app.main through FastAPI's TestClient, the real
leads_store (SQLite) and lead_tools' add (Yamin's add_lead), inside the tasks
box (docs/tasks/env.py). Sessions are cookies signed by the app's own
serializer. No stand-ins.

Proves:
- POST /api/leads stores every answer; GET /api/leads/{id} returns them with
  budget as price_point and the notes; the ledger has one more lead;
- PATCH changes one answer and leaves the others; '' clears one;
- closed answers are closed: pre_approved maybe, rent_own lease, a lease date
  that is not a date are 422 at the route and LeadError at the store (for the
  importer and the tool too), and nothing is written;
- answers are normalised (YES -> yes) on the store path;
- the operator gets the lead with every answer blanked (bodies withheld);
- Yamin's add_lead stores the answers it was given and refuses a bad one;
- an older leads file gains the four columns with no lead rewritten.

--canary-open: the store accepts any pre_approved; the closed-answer check
               must FAIL.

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
                   "APP_SESSION_SECRET": "verify-lead-form-not-a-secret", "APP_COOKIE_SECURE": "0",
                   "APP_PUBLIC_ORIGIN": "http://testserver", "JARVIS_ALLOW_WRITES": "1",
                   "JARVIS_SWITCH_SENTINEL": "off", "JARVIS_LEADS_SOURCE": "store"})
for f in ("accounts.db", "leads.db"):
    (env.BOX / f).unlink(missing_ok=True)
_ident = json.loads(Path(os.environ["JARVIS_IDENTITY_CONFIG"]).read_text())
_ident.setdefault("people", {})["owner"] = dict(_ident["people"]["dana"], role="owner")
(env.BOX / "leadform-identity.json").write_text(json.dumps(_ident))
os.environ["JARVIS_IDENTITY_CONFIG"] = str(env.BOX / "leadform-identity.json")

from fastapi.testclient import TestClient  # noqa: E402
from app import accounts, auth, config, lead_tools, leads_store  # noqa: E402
import app.main as main  # noqa: E402

env.assert_isolated()
if not str(leads_store.DB_PATH).startswith(str(env.BOX)):
    sys.exit(f"REFUSING: the leads store resolved outside the box: {leads_store.DB_PATH}")
if "--canary-open" in sys.argv:
    leads_store.PRE_APPROVED = ("yes", "no", "maybe")

ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" ({extra})" if extra and not cond else ""))


for key, role in (("owner", "owner"),):
    if not accounts.get(key):
        accounts.add(key, role)


def client(person, role):
    c = TestClient(main.app, raise_server_exceptions=False)
    c.cookies.set(config.COOKIE_NAME, auth._serializer().dumps(
        {"sid": f"s-{person or role}", "iat": int(time.time()), "person_key": person, "role": role}))
    c.headers.update({"Origin": "http://testserver"})
    return c


OWNER, OPERATOR = client("owner", "owner"), client(None, "operator")


def n_leads():
    return leads_store._ensure().execute("SELECT count(*) FROM leads").fetchone()[0]


print("── create and read back ──")
n0 = n_leads()
r = OWNER.post("/api/leads", json={"name": "Jena Ruiz", "price_point": "$450k", "pre_approved": "yes",
                                   "timeline": "3-6 months", "rent_own": "rent", "lease_expiration": "2027-05-31",
                                   "notes": "Wants a yard for the dog.\nFlexible on closing."})
lid = (r.json().get("lead") or {}).get("lead_id", "")
row = leads_store.get(lid) or {}
ck("201, one more lead, every answer in the row",
   r.status_code == 201 and n_leads() == n0 + 1 and row.get("price_point") == "$450k"
   and row.get("pre_approved") == "yes" and row.get("timeline") == "3-6 months" and row.get("rent_own") == "rent"
   and row.get("lease_expiration") == "2027-05-31" and row.get("notes", "").startswith("Wants a yard"),
   [r.status_code, r.text[:200], row])
d = OWNER.get(f"/api/leads/{lid}").json().get("lead", {})
ck("detail returns budget, the four answers and the notes",
   d.get("price_point") == "$450k" and d.get("pre_approved") == "yes" and d.get("timeline") == "3-6 months"
   and d.get("rent_own") == "rent" and d.get("lease_expiration") == "2027-05-31" and "dog" in d.get("notes", ""), d)

print("── patch one answer; clear one ──")
r = OWNER.patch(f"/api/leads/{lid}", json={"timeline": "ASAP"})
row = leads_store.get(lid)
ck("only timeline changed", r.status_code == 200 and row["timeline"] == "ASAP" and row["pre_approved"] == "yes"
   and row["lease_expiration"] == "2027-05-31", [r.status_code, row])
r = OWNER.patch(f"/api/leads/{lid}", json={"rent_own": "own", "lease_expiration": ""})
row = leads_store.get(lid)
ck("'' clears the lease date; rent_own is own", r.status_code == 200 and row["rent_own"] == "own"
   and row["lease_expiration"] == "", row)

print("── closed answers are closed ──")
n1, before = n_leads(), leads_store.get(lid)
bad = [OWNER.post("/api/leads", json={"name": "X", "pre_approved": "maybe"}).status_code,
       OWNER.post("/api/leads", json={"name": "X", "rent_own": "lease"}).status_code,
       OWNER.patch(f"/api/leads/{lid}", json={"lease_expiration": "May 31"}).status_code,
       OWNER.patch(f"/api/leads/{lid}", json={"lease_expiration": "2027-02-30"}).status_code]
ck("route: maybe / lease / 'May 31' / Feb 30 are 422, nothing written",
   bad == [422, 422, 422, 422] and n_leads() == n1 and leads_store.get(lid) == before, bad)
refused = 0
for fields in ({"pre_approved": "maybe"}, {"rent_own": "lease"}, {"lease_expiration": "soon"}):
    try:
        leads_store.create("Store path", **fields)
    except leads_store.LeadError:
        refused += 1
ck("store: the same three are LeadError (importer and tool paths)", refused == 3 and n_leads() == n1, refused)
lead = leads_store.create("Case test", pre_approved="YES", rent_own=" Own ")
ck("store normalises YES -> yes, ' Own ' -> own", lead["pre_approved"] == "yes" and lead["rent_own"] == "own", lead)

print("── operator ──")
od = OPERATOR.get(f"/api/leads/{lid}")
o = od.json().get("lead", {}) if od.status_code == 200 else {}
ck("the operator sees the lead with every answer and the notes blank",
   od.status_code == 200 and all(o.get(k) == "" for k in ("price_point", "pre_approved", "timeline", "rent_own",
                                                            "lease_expiration", "notes")), [od.status_code, o])

print("── Yamin's add_lead ──")
res = lead_tools._add("owner", None, {"name": "Tony Park", "price_point": "$600k", "pre_approved": "no",
                                       "timeline": "spring", "rent_own": "rent", "lease_expiration": "2027-03-01",
                                       "notes": "Relocating from Houston"})
t = leads_store.get(res["lead"]["lead_id"]) if isinstance(res, dict) and res.get("ok") else {}
ck("stores the answers it was given; brief carries them",
   t.get("pre_approved") == "no" and t.get("lease_expiration") == "2027-03-01"
   and res["lead"].get("budget") == "$600k" and res["lead"].get("timeline") == "spring", res)
n2 = n_leads()
bad_tool = lead_tools._add("owner", None, {"name": "Bad Tool", "rent_own": "lease", "add_anyway": True})
ck("refuses a bad answer with 422, nothing written",
   getattr(bad_tool, "status_code", None) == 422 and n_leads() == n2, getattr(bad_tool, "status_code", bad_tool))

print("── an older leads file gains the columns ──")
old = env.BOX / "old-leads.db"
old.unlink(missing_ok=True)
c = sqlite3.connect(old)
c.executescript("""
CREATE TABLE leads (lead_id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT, phone TEXT, property TEXT,
  price_point TEXT, source TEXT, notes TEXT, status TEXT NOT NULL DEFAULT 'New',
  temperature TEXT NOT NULL DEFAULT '', follow_up TEXT, owner_person TEXT, thread_id TEXT,
  last_activity_at TEXT, next_touch_at TEXT, created_by TEXT NOT NULL DEFAULT 'user',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0, external_ref TEXT);
INSERT INTO leads (lead_id, name, created_at, updated_at, price_point) VALUES ('ld_old', 'Old Lead', 't0', 't0', '$300k');
""")
c.commit()
c.close()
c = sqlite3.connect(old)
c.row_factory = sqlite3.Row
leads_store.migrate(c)
c.commit()
cols = {r[1] for r in c.execute("PRAGMA table_info(leads)")}
r0 = dict(c.execute("SELECT * FROM leads WHERE lead_id='ld_old'").fetchone())
ck("four columns added; the old row keeps its budget and updated_at, answers NULL",
   {"pre_approved", "timeline", "rent_own", "lease_expiration"} <= cols and r0["price_point"] == "$300k"
   and r0["updated_at"] == "t0" and r0["pre_approved"] is None, [cols, r0])

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if ok and all(ok) else 1)
