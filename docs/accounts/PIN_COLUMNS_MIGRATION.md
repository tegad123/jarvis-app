# Dropping the PIN columns

`scripts/migrations/drop_account_pin_columns.py` removes `accounts.pin_hash`
and `accounts.pin_salt` from one tenant's accounts database. Those two
columns are all there ever was: no PIN table exists.

**Not run anywhere. Each tenant needs its own human yes.** Nothing runs it:
not the provisioner, not an upgrade, not the app.

**The code does not need it.** The app without PIN sign-in never reads or
writes these columns and behaves the same with them present, present and
full, or gone (`docs/accounts/verify_pin_columns_migration.py`,
`docs/mobile/verify_demo_signin.py` "as it was"). Deploying the code and
changing a tenant's sign-in do not wait for this. Until it runs, the old
salted PIN hashes stay in the database, unused. That is the only reason to
run it.

**Order.** The other way round does matter: the code *with* PIN sign-in reads
these columns on every sign-in. So:

- apply only after the tenant runs the code without PIN sign-in (the script
  checks the tenant's `app/accounts.py` and refuses otherwise);
- to go back to code with PIN sign-in, run the rollback here first, then
  roll the code back.

## Per tenant

As root on the host. `SLUG` is one of `appreview`, `tega`, `eddie`, `blake`,
`martin`, `dev34`. The app stays up; no restart.

```bash
SLUG=appreview
PY=/opt/jarvis/venv/bin/python
MIG=/opt/$SLUG/jarvis-app/scripts/migrations/drop_account_pin_columns.py
DB=/opt/$SLUG/app-private/jarvis_accounts.db
BK=/root/backups/$SLUG/pin-columns

# 1. What is there. Read-only. Prints counts, never a hash.
$PY $MIG status --db $DB
#    before: "pin_columns": ["pin_hash", "pin_salt"], "can_drop_columns": true

# 2. Backup directory, root only.
install -d -m 700 -o root -g root $BK

# 3. Apply. It first copies the whole database to $BK (mode 600) and writes
#    the rollback file beside it (mode 600; it holds the PIN hashes), then
#    drops the columns in one transaction.
$PY $MIG apply --db $DB --app-root /opt/$SLUG/jarvis-app --backup-dir $BK
#    prints the two file names; keep the "rollback file" path

# 4. After.
$PY $MIG status --db $DB
#    after: "pin_columns": [], "rows_holding_a_pin": 0, same "rows" as step 1
stat -c '%U:%G %a %n' $DB $DB-wal $DB-shm 2>/dev/null
#    each: jarvis-$SLUG:jarvis-$SLUG 600 (or 660 for -wal/-shm, as before)
curl -s http://127.0.0.1:<app port>/api/auth/methods; echo
#    unchanged from before step 3
```

Then a person signs in with Google on that tenant, to see it.

If step 1 says `"can_drop_columns": false`, that Python's SQLite is older
than 3.35 and apply refuses; nothing is changed.

## Rollback

```bash
$PY $MIG rollback --db $DB --rollback-file $BK/pin-columns.<stamp>.json
$PY $MIG status --db $DB
#    "pin_columns": ["pin_hash", "pin_salt"], "rows_holding_a_pin" as in step 1
```

It adds the two columns back and puts back each person's hash and salt.
Rows written since the apply are kept. A person removed since then is named
and skipped. It refuses a rollback file taken from another database, and
refuses to overwrite PIN values that are already there.

The whole-database copy from step 3
(`$BK/jarvis_accounts.db.before-pin-drop.<stamp>`) is the last resort. Putting
it back loses every account change made after the apply, and needs the app
stopped; do not use it unless the rollback above fails.

## Afterwards

The rollback file and the copy hold PIN hashes. Once nobody will go back to
PIN sign-in on that tenant, delete both:

```bash
rm -f $BK/pin-columns.*.json $BK/jarvis_accounts.db.before-pin-drop.*
```

The PIN files minted for owners are dead once a tenant runs the code without
PIN sign-in: `/root/onboarding/<slug>-owner-pin.txt`. Remove them then. The
demo tenant's `/root/onboarding/appreview-reviewer-pin.txt` is removed by
`scripts/seed_demo_tenant.py` itself.

## Proof

```bash
LT_PYTHONPATH=<deps> python3 docs/accounts/verify_pin_columns_migration.py            # 49 checks
LT_PYTHONPATH=<deps> python3 docs/accounts/verify_pin_columns_migration.py --canaries # 5 canaries, each must fire
```

Temp files only. It covers apply, a failure half-way, rollback after rows
changed, each refusal, ownership when root runs it on another user's
database, and the real app signed in across both apply and rollback.
