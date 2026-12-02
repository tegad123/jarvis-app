#!/usr/bin/env python3
"""@yamin calls the assistant, and @jarvis still does.

No sandbox and no network. The check is calls_jarvis, the same function the
channel send path uses (app/chat.py). HERMES_HOME is an empty temp directory
set before import, so this never reads a tenant's files.

    python3 docs/channels/verify_mention_alias.py
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOX = Path(tempfile.mkdtemp(prefix="mention-alias-"))
os.environ["HERMES_HOME"] = str(BOX)
os.environ["JARVIS_THREADS_DB"] = str(BOX / "threads.db")
os.environ["JARVIS_ACCOUNTS_DB"] = str(BOX / "accounts.db")
os.environ["JARVIS_SKILLS_ROOT"] = str(BOX / "no-skills")
os.environ.pop("JARVIS_IDENTITY_CONFIG", None)
sys.path.insert(0, str(ROOT))

from app.channels import JARVIS_ALIASES, calls_jarvis, mentioned  # noqa: E402

ok = []


def ck(name, cond, extra=""):
    ok.append(bool(cond))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" — {extra}" if extra and not cond else ""))


print("mention alias — @yamin calls the assistant, @jarvis still does\n")

ck("the names the server matches include yamin and the old jarvis",
   "yamin" in JARVIS_ALIASES and "jarvis" in JARVIS_ALIASES and "assistant" in JARVIS_ALIASES)

for text in ("@yamin when is the inspection window?", "@Yamin please", "@yamin's notes",
             "hey @jarvis", "@Jarvis sum up", "@assistant"):
    ck(f"calls: {text!r}", calls_jarvis(text))

for text in ("when is the inspection window?", "@yaminbot", "@jarvisbot",
             "mail yamin@example.com", "mail jarvis@example.com", "not @danab"):
    ck(f"does not call: {text!r}", not calls_jarvis(text))

people = {
    "dana": {"person_key": "dana", "name": "Dana", "aliases": {"dana", "Dana"}},
    "ya": {"person_key": "ya", "name": "Yamin Cole", "aliases": {"ya", "Yamin", "Yamin Cole"}},
}
ck("@yamin is the assistant, not a ping of a person named Yamin",
   calls_jarvis("@yamin ask @Dana") and mentioned("@yamin ask @Dana", people) == {"dana"})
# "@Yamin Cole" starts with the assistant's own @yamin, which is taken first,
# so it calls the assistant and does not also ping Yamin Cole.
ck("the assistant's span is not also a person mention",
   calls_jarvis("@Yamin Cole the file") and mentioned("@Yamin Cole the file", people) == set())
ck("@Dana still names Dana", mentioned("hi @Dana", people) == {"dana"} and not calls_jarvis("hi @Dana"))

ask = (ROOT / "frontend/src/screens/Ask.tsx").read_text(encoding="utf-8")
settings = (ROOT / "frontend/src/screens/Settings.tsx").read_text(encoding="utf-8")
ck("the web composer tells a person to type @yamin",
   "@yamin to ask Jarvis" in ask and "Type @yamin when you want Jarvis to answer." in ask
   and "name: 'yamin'" in ask and "@jarvis" not in ask)
ck("web Settings says @yamin",
   "Only when someone types @yamin" in settings and "@jarvis" not in settings)

print(f"\n{sum(ok)}/{len(ok)} passed")
sys.exit(0 if all(ok) else 1)
