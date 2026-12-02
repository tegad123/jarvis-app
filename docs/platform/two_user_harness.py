"""A two-user tenant in a temp directory, laid out and run as the provisioner
and its units do it. For verify scripts; not a script itself.

Earlier tests built a tenant with every store under one directory and an
environment written by hand. A provisioned tenant is not that: the app unit
keeps its accounts and threads databases in app-private, its attachments
under jarvis-app/data, shares hermes/state with the agent, gets Google's
client file whether or not Google can answer, and cannot write its own
config. Two bugs lived in that difference (team deletion refused; the demo
tenant offered Google). TwoUser builds the tenant from the real pieces:

    the skills config   render_skill_config, at the commit the manifest pins
                        (docs/mobile/verify_demo_preflight.py, Stamped)
    the layout          provision()'s directories, then the provisioner's own
                        apply_isolation()
    the environment     the Environment= lines of app.service and its
                        drop-ins, filled from the provisioner's mapping, plus
                        stand-ins for the secrets in the root-only file
    the sandbox         with sandbox=True and root (or passwordless sudo):
                        the tenant's users as numeric ids, the tree read-only
                        except the unit's ReadWritePaths, each of those its
                        own mount (docs/platform/unit_sandbox.py)

Without the sandbox everything belongs to the user running the test: the
paths and the environment are the tenant's, the permissions are not.
"""
import importlib.util
import json
import os
import pathlib
import pwd
import grp
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
APP_ROOT = HERE.parent.parent
SANDBOX = HERE / "unit_sandbox.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vdp = _load("verify_demo_preflight", APP_ROOT / "docs" / "mobile" / "verify_demo_preflight.py")
vds, pt, ck = vdp.vds, vdp.pt, vdp.ck

from cryptography.fernet import Fernet  # noqa: E402  (verify_demo_seed put LT_PYTHONPATH on the path)


def root_prefix():
    """How to become root here: [] when already root, sudo when it asks no
    password, None when there is no way."""
    if os.geteuid() == 0:
        return []
    if shutil.which("sudo") and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
        return ["sudo", "-n"]
    return None


def free_ids(count: int) -> list:
    """Numeric ids no user or group on this machine has."""
    out, n = [], 61001
    while len(out) < count:
        try:
            pwd.getpwuid(n)
        except KeyError:
            try:
                grp.getgrgid(n)
            except KeyError:
                out.append(str(n))
        n += 1
    return out


class TwoUser(vdp.Stamped):
    def __init__(self, root: pathlib.Path, manifest: dict, sandbox: bool = False):
        if manifest.get("isolation") != "two_user":
            raise ValueError("TwoUser is for isolation: two_user manifests")
        super().__init__(root, manifest)
        self.root, self.sandbox, self.calls = root, sandbox, 0
        self.private, self.data = root / "app-private", root / "jarvis-app" / "data"
        hermes = root / "hermes"
        # What provision() makes before it hands the tree to apply_isolation.
        for name in ("credentials", "workspace", "outbox"):
            (hermes / name).mkdir(exist_ok=True)
        (self.data / "attachments").mkdir(parents=True)
        (hermes / ".env").write_text("API_SERVER_KEY=verify-api-key\nANTHROPIC_API_KEY=verify-api-key\n")
        for stray in ("jarvis_accounts.db", "jarvis_threads.db"):   # Box's own places for them
            (root / stray).unlink(missing_ok=True)
        # Stands where /etc/jarvis/oauth_client.json is: outside the tenant.
        self.client = root.parent / f"{root.name}.platform-oauth-client.json"
        self.client.write_text(json.dumps({"web": {
            "client_id": "verify.apps.googleusercontent.com", "client_secret": "verify-not-a-secret",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token"}}))
        self.data_dirs = pt.skill_data_dirs(root, self.box.shipped)
        conf = pt.fill(pt.read_template("app.isolation.conf"), self.mapping)
        self.read_write = re.search(r"^ReadWritePaths=(.*)$", conf, re.M).group(1).split()
        self.umask = re.search(r"^UMask=(\d+)$", conf, re.M).group(1)
        self.secrets = {"APP_PASSPHRASE": "verify-operator-pass", "APP_SESSION_SECRET": "verify-session-secret",
                        "API_SERVER_KEY": "verify-api-key", "APP_GOOGLE_TOKEN_KEY": Fernet.generate_key().decode()}
        if sandbox:
            self.sudo = root_prefix()
            if self.sudo is None:
                raise PermissionError("the unit's sandbox needs root or passwordless sudo")
            app, agent, group = free_ids(3)
            self.names = {"app_user": app, "agent_user": agent, "group": group}
            traverse = [str(p) for p in root.parents if p.stat().st_uid == os.getuid() and not p.stat().st_mode & 0o001]
            self.spec = {
                "slug": self.slug, "root": str(root), "pythonpath": self.pythonpath(), "names": self.names,
                "data_dirs": [str(d) for d in self.data_dirs], "oauth_client": str(self.client),
                "traverse": traverse, "read_write": self.read_write, "umask": self.umask,
                "uid": app, "gid": app, "groups": [group], "cwd": str(APP_ROOT),
                "invoker_uid": os.getuid(), "invoker_gid": os.getgid(), "env": {},
            }
            self.helper("own")
        else:
            self.own_as_me()

    def pythonpath(self) -> list:
        return [p for p in (*os.environ.get("LT_PYTHONPATH", "").split(os.pathsep), str(APP_ROOT)) if p]

    def own_as_me(self, keep_private: bool = False) -> None:
        """apply_isolation with every owner change left out: this user stands
        for root, the app and the agent at once."""
        me, mine = pwd.getpwuid(os.getuid()).pw_name, grp.getgrgid(os.getgid()).gr_name
        real = pt.run

        def run(cmd, **kw):
            if cmd[0] == "chown":
                return None
            if cmd[0] == "install":
                cmd = [c for i, c in enumerate(cmd) if c not in ("-o", "-g") and cmd[i - 1] not in ("-o", "-g")]
            return real(cmd, **kw)

        pt.run, pt.PLATFORM_OAUTH_CLIENT = run, self.client
        try:
            pt.apply_isolation(self.root, {"app_user": me, "agent_user": me, "group": mine}, self.data_dirs,
                               keep_private=keep_private)
        finally:
            pt.run = real

    def reapply(self, manifest: dict, keep_private: bool = True) -> None:
        """What `provision_tenant.py --upgrade` does to a tenant that already
        has data, as far as the app can tell: the skills config is rendered
        again from the manifest (render_skill_config: people and their
        addresses), the units and the start-up check are rendered again
        (install_units) and ownership is applied again with keep_private
        (apply_isolation). The code swap, the snapshot and the restart are the
        host's and are not here. Layout mode only."""
        if self.sandbox:
            raise NotImplementedError("reapply is for the layout mode")
        self.manifest = self.box.manifest = manifest
        shared = self.box.skills / "_shared"
        for name in ("identity.json", "runtime.json", "channels.json"):
            (shared / name).chmod(0o640)   # this user stands for root, who can write them whatever their mode
        out, sys.stdout = sys.stdout, open(os.devnull, "w")
        try:
            loadout = pt.load_loadout(self.box.skills, manifest.get("skill_loadout") or "base")
            pt.render_skill_config(manifest, pt.posture_rules(manifest), self.root, self.box.skills,
                                   self.box.shipped, loadout, self.root / "hermes")
        finally:
            sys.stdout.close()
            sys.stdout = out
        mapping = pt.common_map(manifest, pt.posture_rules(manifest), "PENDING", "", self.box.shipped)
        self.mapping = {k: str(v).replace(f"/opt/{self.slug}", str(self.root)) for k, v in mapping.items()}
        self.env = {role: self.unit_env(names) for role, names in vdp.ROLES.items()}
        self.script.write_text(pt.fill(pt.read_template("preflight.sh"), self.mapping))
        self.own_as_me(keep_private=keep_private)

    def helper(self, verb: str, cmd=(), env=None, timeout=600):
        self.calls += 1
        path = self.root.parent / f"{self.root.name}.sandbox-{self.calls}.json"
        path.write_text(json.dumps({**self.spec, "env": env or {}}))
        python = [sys.executable, str(SANDBOX), verb, str(path)]
        return subprocess.run([*self.sudo, *python, *(["--", *cmd] if cmd else [])],
                              capture_output=True, text=True, timeout=timeout,
                              check=verb != "run", cwd=str(APP_ROOT))

    def app_env(self, **extra) -> dict:
        """What the app unit's process sees: the unit's Environment= lines and
        the secrets systemd reads from the root-only file."""
        env = {**self.env["app"], **self.secrets,
               "PYTHONPATH": os.pathsep.join(self.pythonpath()), "PYTHONDONTWRITEBYTECODE": "1"}
        env.update({k: v for k, v in extra.items() if v is not None})
        for name in [k for k, v in extra.items() if v is None]:
            env.pop(name, None)
        return env

    def app(self, code: str, *args, **extra):
        """Python as the app unit. A CompletedProcess; nothing is raised."""
        cmd = [sys.executable, "-c", code, *args]
        if self.sandbox:
            return self.helper("run", cmd, self.app_env(**extra))
        return subprocess.run(cmd, env=self.app_env(**extra), cwd=str(APP_ROOT),
                              capture_output=True, text=True, timeout=600)

    def result(self, code: str, *args, **extra) -> dict:
        """The JSON after RESULT on the child's last such line, or what went wrong."""
        done = self.app(code, *args, **extra)
        line = [ln for ln in done.stdout.splitlines() if ln.startswith("RESULT ")]
        if not line:
            return {"error": (done.stderr or done.stdout)[-3000:], "returncode": done.returncode}
        return json.loads(line[-1][7:])

    def seed(self, *args):
        """scripts/seed_demo_tenant.py --inside, as the app unit. (exit code, stdout, stderr)."""
        code = vds.RUNNER.format(root=str(APP_ROOT), seed=str(vds.SEED), patch="")
        done = self.app(code, "--inside", *args)
        return done.returncode, done.stdout, done.stderr

    def close(self) -> None:
        if self.sandbox:
            self.helper("release")
