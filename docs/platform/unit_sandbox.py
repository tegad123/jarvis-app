#!/usr/bin/env python3
"""Run a command the way a two-user tenant's app unit runs it. Root only.

A two-user tenant's units (scripts/templates/*.isolation.conf) run as their
own user with ProtectSystem=strict and a short ReadWritePaths list. Two things
follow that a test run by one ordinary user never sees:

  - the tenant's code and config are read-only to the app, by ownership and
    by a read-only mount;
  - each ReadWritePaths entry is its own mount, so a file cannot be renamed
    from one of them into another (EXDEV), even on one disk.

This stands that up for a tenant tree in a temp directory, without systemd
and without creating a user:

    own      the provisioner's own apply_isolation() on the tree, with numeric
             ids standing in for the tenant's users and group
    run      a private mount namespace in which the tree is read-only except
             the unit's ReadWritePaths, then the unit's user, group,
             supplementary group and umask, then the command
    release  the tree back to the user who made it, so they can remove it

Everything it needs is in a JSON spec written by docs/platform/two_user_harness.py.
It touches nothing outside the tree named there and the namespace it makes.
"""
import json
import os
import pathlib
import subprocess
import sys

# Root must leave nothing behind in the repository it is run from.
sys.dont_write_bytecode = True


def sh(*cmd: str) -> None:
    subprocess.run(list(cmd), check=True)


def own(spec: dict) -> None:
    sys.path[:0] = [p for p in spec["pythonpath"] if p]
    from scripts import provision_tenant as pt  # noqa: PLC0415

    pt.log = lambda *a, **k: None
    pt.PLATFORM_OAUTH_CLIENT = pathlib.Path(spec["oauth_client"])
    root = pathlib.Path(spec["root"])
    # The unit's users have to reach the tree; the temp directory above it is the caller's.
    for parent in spec["traverse"]:
        os.chmod(parent, os.stat(parent).st_mode | 0o011)
    pt.apply_isolation(root, spec["names"], [pathlib.Path(d) for d in spec["data_dirs"]])


def run(spec: dict, cmd: list) -> None:
    root = spec["root"]
    os.unshare(os.CLONE_NEWNS)
    sh("mount", "--make-rprivate", "/")
    sh("mount", "--bind", root, root)
    for path in spec["read_write"]:
        sh("mount", "--bind", path, path)
    sh("mount", "-o", "remount,bind,ro", root)
    os.setgroups([int(g) for g in spec["groups"]])
    os.setgid(int(spec["gid"]))
    os.setuid(int(spec["uid"]))
    os.umask(int(spec["umask"], 8))
    os.chdir(spec["cwd"])
    os.execvpe(cmd[0], cmd, spec["env"])


def release(spec: dict) -> None:
    sh("chown", "-R", "-h", f"{spec['invoker_uid']}:{spec['invoker_gid']}", spec["root"])
    sh("chmod", "-R", "u+rwX", spec["root"])


def main() -> int:
    if os.geteuid() != 0:
        sys.exit("unit_sandbox.py: needs root (it changes owners and makes a mount namespace)")
    if len(sys.argv) < 3 or sys.argv[1] not in ("own", "run", "release"):
        sys.exit("usage: unit_sandbox.py own|run|release SPEC.json [-- CMD...]")
    spec = json.loads(pathlib.Path(sys.argv[2]).read_text())
    root = pathlib.Path(spec["root"]).resolve()
    if str(root).startswith(("/opt/", "/root/", "/home/", "/usr/", "/etc/")):
        sys.exit(f"unit_sandbox.py: {root} is not a temp directory; this is never run on a tenant")
    if len(root.parts) < 3 or not (root / "hermes").is_dir() or not (root / f"{spec['slug']}_preflight.sh").is_file():
        sys.exit(f"unit_sandbox.py: {root} is not a stamped tenant tree")
    if sys.argv[1] == "own":
        own(spec)
    elif sys.argv[1] == "release":
        release(spec)
    else:
        run(spec, sys.argv[sys.argv.index("--") + 1:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
