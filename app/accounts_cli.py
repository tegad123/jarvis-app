"""Operator CLI for per-person accounts. There are no screens for this.

Onboarding is concierge (see ~/ONBOARDING_RUNBOOK.md), so account creation is an
operator action on the box, not a self-serve flow. An account holds no secret:
a person signs in with Google by the address set here, or with an Apple
Account they linked in the iPhone app. Nothing here can sign anyone in.

    python3 -m app.accounts_cli list
    python3 -m app.accounts_cli add      <person-key> [--role owner|admin|member]
    python3 -m app.accounts_cli set-email <person-key> <email>
    python3 -m app.accounts_cli promote  <person-key> --role admin
    python3 -m app.accounts_cli disable  <person-key>
    python3 -m app.accounts_cli enable   <person-key>
"""

import argparse
import sys

from . import accounts


def _apple_linked() -> set:
    """Person keys with an Apple Account linked. Empty when the table was
    never made (no tenant with Apple sign-in has used it)."""
    conn = accounts._ensure()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='apple_identities'").fetchone() is None:
        return set()
    return {r["person_key"] for r in conn.execute("SELECT person_key FROM apple_identities")}


def cmd_list(_args) -> int:
    rows = accounts.roster()
    if not rows:
        print("No people in identity.people.")
        return 0
    apple = _apple_linked()
    print(f"{'PERSON':<12} {'ROLE':<8} {'ACCOUNT':<8} {'EMAIL':<8} {'APPLE':<8} {'STATE':<9} LAST LOGIN")
    able = 0
    for r in rows:
        linked = r["person_key"] in apple
        if r["has_account"] and not r["disabled"] and (r["has_email"] or linked):
            able += 1
        print(f"{r['person_key']:<12} {r['role']:<8} "
              f"{'yes' if r['has_account'] else '—':<8} "
              f"{'set' if r['has_email'] else '—':<8} "
              f"{'linked' if linked else '—':<8} "
              f"{'disabled' if r['disabled'] else 'active':<9} "
              f"{r['last_login'] or 'never'}")
    print(f"\n{able} of {len(rows)} can sign in (an account that is on, with a Google address or an Apple link).")
    return 0


def cmd_add(args) -> int:
    try:
        acct = accounts.add(args.person_key, args.role)
    except accounts.AccountError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    how = "Google sign-in address set" if acct.get("email") else "no sign-in address yet: run set-email"
    print(f"{args.person_key} has an account (role: {acct['role']}; {how}).")
    return 0


def cmd_set_email(args) -> int:
    try:
        accounts.set_email(args.person_key, args.email)
    except accounts.AccountError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"email set for {args.person_key}.")
    return 0


def cmd_role(args) -> int:
    try:
        acct = accounts.set_role(args.person_key, args.role)
    except accounts.AccountError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"{args.person_key} is now {acct['role']}. They must sign in again for it to apply.")
    return 0


def cmd_disable(args) -> int:
    try:
        accounts.set_disabled(args.person_key, True)
    except accounts.AccountError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"{args.person_key} disabled. The next request with an old session is refused, "
          f"and they cannot sign in again.")
    return 0


def cmd_enable(args) -> int:
    try:
        accounts.set_disabled(args.person_key, False)
    except accounts.AccountError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"{args.person_key} enabled.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="app.accounts_cli", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="every registry person and their account state")

    p = sub.add_parser("add", help="give a registry person an account (no secret is made)")
    p.add_argument("person_key")
    p.add_argument("--role", choices=accounts.ROLES, default=None)

    p = sub.add_parser("set-email", help="set the address they sign in with Google by")
    p.add_argument("person_key")
    p.add_argument("email")

    p = sub.add_parser("promote", help="change a person's role")
    p.add_argument("person_key"); p.add_argument("--role", choices=accounts.ROLES, required=True)

    p = sub.add_parser("disable", help="block sign-in"); p.add_argument("person_key")
    p = sub.add_parser("enable", help="allow sign-in again"); p.add_argument("person_key")

    args = ap.parse_args()
    accounts.init()
    return {
        "list": cmd_list, "add": cmd_add, "set-email": cmd_set_email,
        "promote": cmd_role,
        "disable": cmd_disable, "enable": cmd_enable,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
