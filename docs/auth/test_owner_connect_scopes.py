#!/usr/bin/env python3
"""Owner connect asks for Gmail and Calendar. Sheets and Drive are incremental.

No sandbox and no network. Imports app.google_oauth and checks the scope
sets, the partial-grant rule, and the lead-sheet switch. Does not print
tokens or config values.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# config.py reads HERMES_HOME/.env if it exists. Point it at an empty dir
# so this test never opens a real env file. accounts.py imports identity
# from the skills tree at import time; a stub is enough, nothing is called.
_home = Path(tempfile.mkdtemp(prefix="connect-scopes-"))
(_home / "_shared").mkdir()
(_home / "_shared" / "identity.py").write_text("def load():\n    return {}\n", encoding="utf-8")
os.environ["HERMES_HOME"] = str(_home)
os.environ["JARVIS_SKILLS_ROOT"] = str(_home)

from app import google_oauth as go  # noqa: E402

GMAIL = "https://www.googleapis.com/auth/gmail.modify"
SEND = "https://www.googleapis.com/auth/gmail.send"
CAL = "https://www.googleapis.com/auth/calendar.events"
SHEETS = "https://www.googleapis.com/auth/spreadsheets"
DRIVE = "https://www.googleapis.com/auth/drive.file"
CORE = (GMAIL, SEND, CAL)

ok = []


def ck(name, cond):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")


def main():
    print("\n── core connect scopes ───────────────────────────────")
    ck("CONNECT_SCOPES is gmail.modify, gmail.send, calendar.events",
       go.CONNECT_SCOPES == CORE)
    ck("Sheets and Drive are not in CONNECT_SCOPES",
       SHEETS not in go.CONNECT_SCOPES and DRIVE not in go.CONNECT_SCOPES)
    ck("SHEET_SCOPES is spreadsheets and drive.file",
       go.SHEET_SCOPES == (SHEETS, DRIVE))
    ck("a person's scopes stay inside the core set",
       set(go.PERSON_SCOPES) <= set(go.CONNECT_SCOPES))
    ck("login scopes do not include a mailbox scope",
       not any(s.startswith("https://www.googleapis.com/auth/") for s in go.LOGIN_SCOPES))

    print("\n── partial grant ─────────────────────────────────────")
    ck("the three core scopes are a complete owner grant",
       go.granted_all(" ".join(CORE), go.CONNECT_SCOPES))
    ck("dropping calendar is not a complete owner grant",
       not go.granted_all(f"{GMAIL} {SEND}", go.CONNECT_SCOPES))
    ck("core scopes do not satisfy a lead-sheet connect",
       not go.granted_all(" ".join(CORE), go.CONNECT_SCOPES + go.SHEET_SCOPES))
    ck("core plus Sheets and Drive satisfies a lead-sheet connect",
       go.granted_all(" ".join(CORE + go.SHEET_SCOPES), go.CONNECT_SCOPES + go.SHEET_SCOPES))
    ck("a cookie without the sheets flag requires only the core scopes",
       go.required_connect_scopes({}) == go.CONNECT_SCOPES)
    ck("a cookie with sheets=1 requires Sheets and Drive as well",
       go.required_connect_scopes({"sheets": "1"}) == go.CONNECT_SCOPES + go.SHEET_SCOPES)
    ck("the rejection sentence no longer says five permissions",
       "five" not in go._PARTIAL_MSG)

    print("\n── what the mock mints ───────────────────────────────")
    ck("full owner grant, sync off, is the three core scopes",
       go.mint_scopes(go.PURPOSE_CONNECT, "full", False) == go.CONNECT_SCOPES)
    ck("partial owner grant, sync off, drops one core scope",
       go.mint_scopes(go.PURPOSE_CONNECT, "partial", False) == go.CONNECT_SCOPES[:-1])
    ck("full owner grant, sync on, adds Sheets and Drive",
       go.mint_scopes(go.PURPOSE_CONNECT, "full", True) == go.CONNECT_SCOPES + go.SHEET_SCOPES)
    ck("partial owner grant, sync on, is missing one requested scope",
       not go.granted_all(
           " ".join(go.mint_scopes(go.PURPOSE_CONNECT, "partial", True)),
           go.CONNECT_SCOPES + go.SHEET_SCOPES,
       ))
    ck("a person's grant never includes Sheets or Drive",
       SHEETS not in go.mint_scopes(go.PURPOSE_CONNECT_PERSON, "full", True))

    print("\n── lead-sheet switch ─────────────────────────────────")
    ck("export off and no sheet id does not request Sheets",
       go.lead_sheet_flags(lambda key, default=None: default) is False)
    ck("export_enabled requests Sheets",
       go.lead_sheet_flags(lambda key, default=None: key == "skills.leads.export_enabled") is True)
    ck("an import sheet id requests Sheets",
       go.lead_sheet_flags(
           lambda key, default=None: "sheet-1" if key == "skills.lead-reply.sheet_id" else default
       ) is True)
    ck("an export sheet id requests Sheets",
       go.lead_sheet_flags(
           lambda key, default=None: "sheet-2" if key == "skills.leads.export_sheet_id" else default
       ) is True)
    ck("a blank sheet id does not request Sheets",
       go.lead_sheet_flags(
           lambda key, default=None: "   " if key == "skills.lead-reply.sheet_id" else default
       ) is False)

    # No tenant_config module on this path. The fallback must say so and
    # must not widen the grant.
    ck("unreadable lead-sheet setting stays on the core scopes",
       go.lead_sheet_sync_on() is False)
    ck("connect_scopes follows that and stays core",
       go.connect_scopes(go.PURPOSE_CONNECT) == go.CONNECT_SCOPES)
    go.lead_sheet_sync_on = lambda: True
    ck("connect_scopes adds Sheets and Drive when sync is on",
       go.connect_scopes(go.PURPOSE_CONNECT) == go.CONNECT_SCOPES + go.SHEET_SCOPES)
    ck("a person's connect does not add Sheets even when sync is on",
       go.connect_scopes(go.PURPOSE_CONNECT_PERSON) == go.PERSON_SCOPES)

    print(f"\n{sum(ok)}/{len(ok)} passed")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
