#!/usr/bin/env python3
"""The App Review demo tenant against the tenant start-up check.

Every tenant unit runs /opt/<slug>/<slug>_preflight.sh before it starts
(ExecStartPre; scripts/templates/preflight.sh). Under writes_posture blocked
or live it refuses to start when .example, testco or FIXTURE- is anywhere in
the config the tenant reads: on a real tenant those are leftovers from a test
stamp. The first draft of docs/tenants/appreview.yaml used .example addresses
and was refused on the host. This script runs that check, unchanged, the way
a unit runs it.

What it builds, in a temp directory that stands where /opt/<slug> is:

    skills/openclaw-imports/_shared/{runtime,identity,channels}.json
                      written by the provisioner's render_skill_config and the
                      skills checkout's own provision_client.py
    hermes/config.yaml, <slug>_preflight.sh
                      the provisioner's templates, filled from its own mapping
    the unit's environment
                      the Environment= lines of the unit templates and the
                      drop-ins a two-user tenant gets

and then runs <slug>_preflight.sh as the app unit and as the gateway unit do.
Nothing is stamped on this machine: no /opt, no users, no units, no network.

What it checks:

  stamped     the demo tenant starts: app and gateway, posture blocked,
              writes off, all four files present so none is skipped
  reviewer    the reviewer signs in with Google as appreview@34dev.com, and
              34dev is a prior tenant's name, which the check refuses. The
              manifest names that one address (preflight_person_addresses)
              and the check skips exactly it: with the address named it
              starts, with the naming taken out it is refused, and any other
              34dev address or the bare name still stops it
  seeded      scripts/seed_demo_tenant.py runs against the same tree; the four
              files are byte for byte what they were; it still starts, also
              after the app has served the reviewer's phone
  no pass     the demo tenant gets no other exemption: .example, testco,
              FIXTURE- or a prior tenant's name planted in any one of the four
              files stops it, and the refusal names the file; so do writes
              switched on, a mock sign-in flag and a live-shaped HERMES_HOME
  first draft the manifest with its first addresses (.example) is refused with
              the message the host gave
  Apple on    the apple_signin block's bundle ID reaches the unit's
              environment and none of the four files; without the block the
              unit has no such line
  real tenant a real tenant's manifest (docs/tenants/eddie.yaml) starts as it
              is stamped, and is refused with a leftover in its manifest or in
              any of the four files; the repo's own wrong-on-purpose manifest
              (clientzero-production-wrong.yaml) is refused and its right twin
              starts

    LT_PYTHONPATH=/path/to/site-packages python3 docs/mobile/verify_demo_preflight.py --skills DIR

DIR is a clone of the skills repository. The tenant is stamped from the commit
the manifest pins (skills_origin_sha), exported from that clone. A directory
that cannot show it is that commit is used as it is, and that counts as a
failed check: the host stamps from the pin.
"""
import copy
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
APP_ROOT = HERE.parent.parent
TENANTS = APP_ROOT / "docs" / "tenants"
REFUSAL = "production leftover (.example / testco / FIXTURE-) in reachable config"

if "--skills" not in sys.argv:
    sys.exit("usage: verify_demo_preflight.py --skills DIR   (a clone of the skills repository; see the docstring)")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vds = _load("verify_demo_seed", HERE / "verify_demo_seed.py")
ck = vds.ck

import yaml  # noqa: E402  (verify_demo_seed put LT_PYTHONPATH on the path)
from scripts import provision_tenant as pt  # noqa: E402

pt.log = lambda *a, **k: None
ROLES = {
    "app": ["app.service", "oauth.isolated.conf", "app.isolation.conf"],
    "gateway": ["gateway.service", "gateway.isolation.conf"],
}


def skills_tree(given: str, sha: str, tmp: pathlib.Path):
    """(the tree to stamp from, what it is, whether it is the pinned commit)."""
    given = pathlib.Path(given).resolve()
    has = (given / ".git").exists() and subprocess.run(
        ["git", "-C", str(given), "cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode == 0
    if not has:
        return given, f"{given} as it is, NOT known to be skills_origin_sha {sha[:7]}", False
    out = tmp / "skills-at-pin"
    out.mkdir()
    packed = subprocess.run(["git", "-C", str(given), "archive", sha], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        tar.extractall(out, filter="data")
    return out, f"skills_origin_sha {sha[:7]}, exported from {given}", True


class Stamped:
    """A verify_demo_seed.Box plus what provision() writes beside the skills
    config, and the start-up check run the way a unit runs it."""

    def __init__(self, root: pathlib.Path, manifest: dict):
        self.manifest, self.slug = manifest, manifest["slug"]
        self.box = vds.Box(root, manifest)
        there, here = f"/opt/{self.slug}", str(root)
        mapping = pt.common_map(manifest, pt.posture_rules(manifest), "PENDING", "", self.box.shipped)
        self.mapping = {k: str(v).replace(there, here) for k, v in mapping.items()}
        self.script = root / f"{self.slug}_preflight.sh"
        self.script.write_text(pt.fill(pt.read_template("preflight.sh"), self.mapping))
        self.script.chmod(0o755)
        (root / "hermes" / "config.yaml").write_text(pt.fill(pt.read_template("hermes-config.yaml"), self.mapping))
        shared = self.box.skills / "_shared"
        self.files = {"runtime.json": shared / "runtime.json", "identity.json": shared / "identity.json",
                      "channels.json": shared / "channels.json", "config.yaml": root / "hermes" / "config.yaml"}
        self.env = {role: self.unit_env(names) for role, names in ROLES.items()}

    def unit_env(self, templates) -> dict:
        env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}
        for name in templates:
            for line in pt.fill(pt.read_template(name), self.mapping).splitlines():
                found = re.fullmatch(r'Environment="?([A-Za-z0-9_]+)=(.*?)"?', line.strip())
                if found:
                    env[found.group(1)] = found.group(2)
        return env

    def start(self, role: str, **env):
        """Run the check as ExecStartPre does. (exit code, stdout, stderr)."""
        full = {**self.env[role], **env}
        done = subprocess.run([str(self.script), *(["app"] if role == "app" else [])], env=full,
                              capture_output=True, text=True, timeout=120)
        return done.returncode, done.stdout, done.stderr

    def starts(self, **env) -> bool:
        return all(rc == 0 and f"PREFLIGHT SUCCESS: writes=0 boundary='none' HERMES_HOME={self.box.root}/hermes" in out
                   for rc, out, _ in (self.start(role, **env) for role in ROLES))

    def refuses(self, why: str, where: str = "", **env) -> bool:
        return all(rc == 1 and f"PREFLIGHT REFUSED: {why}" in err and where in err and "PREFLIGHT SUCCESS" not in out
                   for rc, out, err in (self.start(role, **env) for role in ROLES))

    def hashes(self) -> dict:
        return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in self.files.items()}

    def planted(self, name: str, text: str, why: str) -> bool:
        """Put `text` in one file, see the check refuse and name that file,
        then put the file back."""
        path = self.files[name]
        was = path.read_bytes()
        try:
            if path.suffix == ".json":
                body = json.loads(was)
                body["leftover_note"] = text
                path.write_text(json.dumps(body, indent=2) + "\n")
            else:
                path.write_bytes(was + f"# {text}\n".encode())
            return self.refuses(why, str(path))
        finally:
            path.write_bytes(was)


LEFTOVERS = [
    ("old@maplestreet.example", REFUSAL),
    ("copied from testco", REFUSAL),
    ("row FIXTURE-0001", REFUSAL),
    ("the cqhouston team", "prior-tenant term found in reachable config"),
    ("someone@34dev.com", "prior-tenant term found in reachable config"),
    ("the 34dev team", "prior-tenant term found in reachable config"),
]


def every_file_is_read(tenant: Stamped, label: str) -> None:
    for name in tenant.files:
        bad = [text for text, why in LEFTOVERS if not tenant.planted(name, text, why)]
        ck(f"{label}: .example, testco, FIXTURE-, a prior tenant's name or another 34dev address in {name} stops it, "
           "and the refusal names the file",
           bad == [], bad)


def main() -> int:
    demo = yaml.safe_load((TENANTS / "appreview.yaml").read_text())
    with tempfile.TemporaryDirectory(prefix="verify-demo-preflight-") as tmp:
        tmp = pathlib.Path(tmp)
        tree, what, pinned = skills_tree(sys.argv[sys.argv.index("--skills") + 1], demo["skills_origin_sha"], tmp)
        vds.SKILLS = str(tree)
        print(f"stamping from {what}")
        ck("the skills tree is the commit the manifest pins", pinned, what)

        print("\nstamped")
        tenant = Stamped(tmp / "demo", demo)
        ck("the four files the check reads are all there, so none is skipped",
           all(p.is_file() and p.stat().st_size > 50 for p in tenant.files.values()),
           {n: p.is_file() for n, p in tenant.files.items()})
        script = tenant.script.read_text()
        ck("the check is stamped for a blocked tenant with no approval to write",
           'POSTURE="blocked"' in script and 'LIVE_WRITES=""' in script and f'SLUG="{tenant.slug}"' in script)
        env = tenant.env["app"]
        ck("the units point the check at those files, with writes off",
           env.get("HERMES_HOME") == str(tenant.box.root / "hermes")
           and env.get("JARVIS_SKILLS_ROOT") == str(tenant.box.skills)
           and env.get("JARVIS_RUNTIME_CONFIG") == str(tenant.files["runtime.json"])
           and not any("JARVIS_ALLOW_WRITES" in e for e in tenant.env.values()), env)
        for role in ROLES:
            rc, out, err = tenant.start(role)
            print("    " + (out.strip().splitlines() or [err.strip()])[-1][:200])
            ck(f"the {role} unit's start-up check lets it start", rc == 0 and "PREFLIGHT SUCCESS: writes=0" in out,
               (rc, err[-300:]))
        identity = tenant.files["identity.json"].read_text()
        ck("what it read has the demo's people in it, at .invalid addresses",
           all(f"{who}@maplestreet.invalid" in identity for who in ("morgan", "riley", "sam", "maple")))
        ck("the app unit is told how people sign in: Google through the front door, and Apple",
           (env.get("APP_SIGNIN"), env.get("APP_OAUTH_FRONT"), env.get("APP_OPERATOR_ACCESS"),
            env.get("APP_APPLE_AUDIENCES")) == ("google", "https://join.yamin.io", "host", "com.34dev.jarvis")
           and "APP_GOOGLE" not in env, {k: v for k, v in env.items() if k.startswith("APP_")})

        print("\nthe reviewer's address")
        reviewer = vds.REVIEWER_ADDRESS
        ck(f"identity.json has the reviewer at {reviewer}, and no other file has that name in it",
           identity.count(reviewer) == 1 and identity.lower().count("34dev") == 1
           and not any("34dev" in p.read_text().lower() for n, p in tenant.files.items() if n != "identity.json"))
        ck("the check is stamped to skip exactly that address", f"OWNER_ADDRS='{reviewer}'" in script, 
           [line for line in script.splitlines() if line.startswith("OWNER_ADDRS=")])
        unnamed = copy.deepcopy(demo)
        del unnamed["preflight_person_addresses"]
        bare = Stamped(tmp / "unnamed", unnamed)
        rc, out, err = bare.start("app")
        print("    " + (err.strip().splitlines() or ["(no refusal)"])[-1][:200])
        ck("with the naming taken out of the manifest the same tenant is refused, on identity.json: the skip is "
           "what lets it start, and nothing else does",
           "OWNER_ADDRS=''" in bare.script.read_text()
           and bare.refuses("prior-tenant term found in reachable config", str(bare.files["identity.json"])))

        print("\nseeded")
        before, was = tenant.hashes(), tenant.box.ledger()
        rc, out, err = tenant.box.seed()
        now = tenant.box.ledger()
        print(f"    ledger before {was}\n    ledger after  {now}")
        ck("the seed runs against this tree: leads 0 -> 8, tasks 0 -> 8, channels 0 -> 3, one account, no PIN",
           rc == 0 and (was["leads"], was["tasks"], was["channels"], was["accounts"]) == (0, 0, 0, 0)
           and (now["leads"], now["tasks"], now["channels"], now["accounts"], now["pins"]) == (8, 8, 3, 1, 0)
           and "REVIEWER_PIN" not in out + err, err[-400:])
        ck("the seed changed none of the four files the check reads", tenant.hashes() == before)
        ck("the seeded tenant still starts", tenant.starts())
        got = tenant.box.phone()
        ck("the app serves the reviewer's phone from it (Google sign-in, their five leads, the eight tasks)",
           got.get("login") == 200 and len((got.get("leads") or [0, []])[1]) == 5 and got.get("tasks") == [200, 8],
           got)
        ck("and after that the four files are the same and it still starts",
           tenant.hashes() == before and tenant.starts())

        print("\nno pass for a demo")
        every_file_is_read(tenant, "the demo tenant")
        ck("with each file put back it starts again", tenant.hashes() == before and tenant.starts())
        ck("writes switched on are refused", tenant.refuses("JARVIS_ALLOW_WRITES=1 is not a blocked posture",
                                                            JARVIS_ALLOW_WRITES="1"))
        ck("a mock sign-in flag is refused", tenant.refuses("production posture refuses APP_GOOGLE_OAUTH_MOCK=1",
                                                            APP_GOOGLE_OAUTH_MOCK="1"))
        ck("a live-shaped HERMES_HOME is refused", tenant.refuses("HERMES_HOME is live-shaped",
                                                                  HERMES_HOME="/root/.hermes"))

        print("\nfirst draft")
        draft = yaml.safe_load((TENANTS / "appreview.yaml").read_text().replace("maplestreet.invalid",
                                                                                "maplestreet.example"))
        old = Stamped(tmp / "draft", draft)
        rc, out, err = old.start("app")
        print("    " + (err.strip().splitlines() or ["(no refusal)"])[-1][:200])
        ck("the manifest with its first addresses is refused, app and gateway, with the host's message",
           old.refuses(REFUSAL, str(old.box.skills / "_shared")))

        print("\nApple on")
        ck("the bundle ID reaches the app unit's environment",
           tenant.env["app"].get("APP_APPLE_AUDIENCES") == "com.34dev.jarvis", tenant.env["app"].get("APP_APPLE_AUDIENCES"))
        ck("and none of the four files, where the prior-tenant check would stop on it",
           not any("com.34dev.jarvis" in p.read_text().lower() for p in tenant.files.values()))
        no_apple = copy.deepcopy(demo)
        del no_apple["apple_signin"]
        plain = Stamped(tmp / "no-apple", no_apple)
        ck("without the apple_signin block the unit has no such line, and the tenant starts the same",
           "APP_APPLE_AUDIENCES" not in plain.env["app"] and plain.starts())

        print("\nreal tenant")
        source = (TENANTS / "eddie.yaml").read_text()
        real = Stamped(tmp / "real", yaml.safe_load(source))
        ck("eddie.yaml is a real tenant's manifest: blocked, https, isolated, no demo in it",
           (real.manifest["writes_posture"], real.manifest["isolation"]) == ("blocked", "two_user")
           and str(real.manifest["public_origin"]).startswith("https://") and "demo" not in source.lower())
        ck("as it is stamped, it starts (the check is not refusing everything)", real.starts())
        every_file_is_read(real, "a real tenant")
        ck("with each file put back it starts again", real.starts())
        assert "assistant.invalid" in source
        left = Stamped(tmp / "real-left", yaml.safe_load(source.replace("assistant.invalid", "assistant.example")))
        ck("stamped from a manifest with a test stamp's addresses left in, it is refused",
           left.refuses(REFUSAL, str(left.box.skills / "_shared")))
        right = Stamped(tmp / "cz", yaml.safe_load((TENANTS / "clientzero-production.yaml").read_text()))
        wrong = Stamped(tmp / "cz-wrong", yaml.safe_load((TENANTS / "clientzero-production-wrong.yaml").read_text()))
        ck("the repo's production drill manifest starts", right.starts())
        ck("and its wrong-on-purpose twin (a .example capture suffix on a blocked tenant) is refused",
           wrong.refuses("production"), wrong.start("app")[2][-300:])

    print(f"\n{vds.PASS} passed, {vds.FAIL} failed")
    return 1 if vds.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
