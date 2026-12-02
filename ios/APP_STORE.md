# Jarvis for Teams (iPhone): App Store submission

What the code already settles, what App Store Connect needs from it, and
what a person still has to do. The app record, listing, privacy labels and
the submission itself are done in App Store Connect, not here.

## Identity

| | |
| --- | --- |
| Seller | 34 DEV, LLC |
| Apple team ID | `HN5S652G6D` |
| Bundle ID | `com.34dev.jarvis` (explicit App ID, Sign in with Apple enabled as primary) |
| App Store name | Jarvis for Teams |
| Name on the home screen | Jarvis (`INFOPLIST_KEY_CFBundleDisplayName`) |
| App Store Connect Apple ID | `6840402671` |
| SKU | `JARVIS-IOS-001` |
| Version / build | 1.0 / 2 (`MARKETING_VERSION`, `CURRENT_PROJECT_VERSION` in the project file) |
| Devices | iPhone only, portrait, iOS 17.0 or later |
| Signing | Automatic. No certificate, key or profile is in the repo, and none may be added. |
| Capabilities | Sign in with Apple. Nothing else: no In-App Purchase code, no push, no background modes, no associated domains. |

**Where the team ID is set:** `ios/JarvisApp/Config/Signing.xcconfig`, one
line, `DEVELOPMENT_TEAM`. The bundle ID is the line under it. The project
file does not repeat either, and a test fails if it ever does
(`reference/typecheck/Tests/AppStoreReadinessTests.swift`).

The App Store Connect record exists, with the values above. The project
says `1.0`, written the way the record writes it, so the uploaded build lands
under that version.

**Each upload needs a new build number.** Raise `CURRENT_PROJECT_VERSION`
(both configurations) before every archive after the first.

### The name

"Jarvis" was taken on the App Store, so the store name is **Jarvis for
Teams**. That is the full product name: use it in the listing, the reviewer
notes and the privacy policy. The name under the icon stays **Jarvis**
(`CFBundleDisplayName`), and the screens inside the app say "Jarvis", as the
web app does.

"Jarvis" is also a Marvel character's name. If App Review raises it
(guideline 5.2.1), the fallback is a store and home-screen name without the
word. Changing the home-screen name is one build setting.

### The icon

`JarvisApp/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png` is a
**placeholder**: a white "J" in Geist SemiBold on #0A0A0A. It is the right
size and format (1024 × 1024, RGB, no alpha; Xcode makes every other size
from it), so it will upload, but it is not a designed logo. Replace that one
file with the real artwork, same size, no transparency, no rounded corners.

## Privacy

**Privacy policy URL:** `https://yamin.io/privacy`

The text is `site/privacy.md` in this repo. It now covers the iPhone app,
Sign in with Apple, Anthropic, the Mac iMessage helper, website logins and
the in-app account controls. **The live page does not have those sections
until yamin.io is republished**, which is a deploy a person does. The app
links to it from the Connect screen, the sign-in screen and Settings → This
phone.

The policy calls the service "Yamin" and says the iPhone app is published by
34 DEV, LLC. Someone who can speak for both should confirm that sentence.

**Privacy labels.** The app's privacy manifest (`PrivacyInfo.xcprivacy`)
declares the following, and the App Store Connect answers should match it.
Everything is linked to the person, nothing is used for tracking, and the
only purpose is App Functionality.

| App Store Connect category | Data type | Why |
| --- | --- | --- |
| Contact Info | Name | The person's name on the team |
| Contact Info | Email Address | Sign-in by Google or Apple |
| Identifiers | User ID | The team member's account, the Apple identifier |
| User Content | Photos or Videos | Attachments the person picks |
| User Content | Other User Content | Messages, tasks, and the leads a team keeps (names, phone numbers, emails, notes about its clients) |

"Data used to track you": none. No third-party SDK, no analytics, no ads.
The lead records hold other people's phone numbers and email addresses. They
are declared as Other User Content, because Apple's Contact Info types are
about the app's user. If the person filling in the labels reads that
differently, add Phone Number under Contact Info; the manifest then needs
`NSPrivacyCollectedDataTypePhoneNumber` too.

**Export compliance:** `ITSAppUsesNonExemptEncryption` is `NO` in the build.
The app uses HTTPS, the Keychain and a SHA-256 hash, all from iOS.

**Third-party AI (guideline 5.1.2(i)):** before the first message to Ask the
app shows "Before you send", which names Anthropic and waits for a yes. The
choice can be changed in Settings → Ask Jarvis on this phone.

**Permission prompts:** the only usage string is for adding a photo to the
library (Save Image in an attachment's share sheet). Picking a photo uses the
system picker, which needs no permission. No camera, microphone, location,
contacts, tracking or Face ID.

## Sign in with Apple (guideline 4.8)

The sign-in screen offers Google and Apple, each only when the team's server
has it. There is no PIN sign-in, in the app, on the web or on the server.
Apple sign-in on a server is off until that tenant has

```yaml
apple_signin:
  bundle_ids:
  - com.34dev.jarvis
```

in its manifest (`scripts/provision_tenant.py` turns it into
`APP_APPLE_AUDIENCES`) **and runs server code that has Sign in with Apple**
(`app/apple_signin.py`, on this branch). **Every tenant the store app can
reach needs both**, or that tenant shows Google without Apple.

The block is in the manifests of `appreview`, `tega`, `eddie`, `blake` and
`martin` and in the self-serve template (`scripts/templates/selfserve-manifest.yaml`).
`dev34`'s manifest is on the host (`/var/lib/jarvis-signup/manifests/dev34.yaml`),
so those three lines are added there by a person. No host was changed: on a
running tenant the block does nothing until a person upgrades it
("Live steps" below).

Who an Apple Account is: a linked account signs in as its member; otherwise
a verified, non-relay email that is exactly one enabled member's sign-in
email links and signs in; otherwise it is refused. A member whose Apple
Account has another address, or hides it, links from Settings → Sign in with
Apple after signing in with Google. Nobody joins a team by signing in with
Apple.

There is no Sign in with Apple on the web. The web app signs people in with
Google only, so no Services ID, return URL or domain verification is needed
at Apple. The phone uses the native sheet, which needs only the App ID
`com.34dev.jarvis` with the Sign in with Apple capability.

**Revoking tokens.** Apple expects an app to revoke its tokens when a person
deletes their account. The server does that when a link is removed, a
sign-in is closed or a team is deleted, but only when it has a Sign in with
Apple key:

1. Apple Developer → Certificates, Identifiers & Profiles → Keys → new key,
   enable Sign in with Apple, primary App ID `com.34dev.jarvis`. Download the
   `.p8` once. Note the Key ID (10 characters). One key serves every tenant.
2. Put a copy on the host for each tenant that offers Apple sign-in, at
   `/opt/<slug>/app-private/AuthKey_<Key ID>.p8`, owner and group
   `jarvis-<slug>`, mode `600`. The tenant's app runs as that user and
   cannot read `/root` or another tenant's directory. Never in the repo.

   ```bash
   install -m 600 -o jarvis-<slug> -g jarvis-<slug> /root/AuthKey_<Key ID>.p8 /opt/<slug>/app-private/AuthKey_<Key ID>.p8
   ```
3. Add to the tenant's manifest, next to `bundle_ids` (all three, or none):

   ```yaml
   apple_signin:
     bundle_ids:
     - com.34dev.jarvis
     team_id: HN5S652G6D
     key_id: <the Key ID>
     key_file: /opt/<slug>/app-private/AuthKey_<Key ID>.p8
   ```

   The provisioner turns them into `APP_APPLE_TEAM_ID`, `APP_APPLE_KEY_ID`
   and `APP_APPLE_KEY_FILE` on the app's unit. The client ID Apple is given
   is the bundle ID from `APP_APPLE_AUDIENCES`; there is no other.
4. Re-apply the manifest (`--reconfigure` once the tenant runs this code;
   it restarts the tenant).

Without the key, sign-in still works; removing a link says that Apple was
not told and how to remove Jarvis in the phone's Settings, and the server
counts it (`apple_revoke_skipped_unconfigured`). A sign-in made before the
key was installed has no stored token, so it cannot be revoked later either;
install the key before people link.

The server stores Apple links in a table, `apple_identities`, in the
tenant's accounts database. It is created the first time a tenant with
`apple_signin` uses it.

## Confirming a deletion

"Turn off your sign-in" and "Delete this team" each ask for a sign-in done
again at that moment, with Google or with Apple, whichever the tenant has.
There is no PIN to type.

- **Apple:** the native sheet, then the identity token goes with the
  request. Works on any tenant with `apple_signin`, for a person whose Apple
  Account is linked.
- **Google:** a browser sheet to Google and back; the server makes a
  one-time proof (five minutes, that person, that purpose) only if the
  Google account is the person's own and Google says they signed in within
  the last five minutes.

**Google says when someone signed in only if "Session age claims" is on for
the OAuth app** (Google Auth Platform, in the Cloud console; not changed
from here). Until it is on, a Google confirmation carries no sign-in time:
the server accepts that for closing one's own sign-in (and counts it,
`google_reauth_undated_accepted`) and **refuses it for deleting a team**
(`google_reauth_undated_refused`). An owner can still delete a team by
confirming with Apple.

## Demo tenant for the reviewer

`docs/tenants/appreview.yaml` is an invented brokerage, "Maple Street Realty
(Demo)". Its writes are blocked and no Google mailbox is connected, so it
cannot send anything. Every person in it has a reserved `.invalid` address
(mail to one is never delivered) except one: the reviewer, "Alex Reviewer",
a member, whose sign-in address is **`appreview@34dev.com`**.

**`appreview@34dev.com` is a real Google Workspace user that a person on the
34 Dev side creates.** Nothing here creates it, and its password is not in
this repo, in any script, or on the host. It goes in App Store Connect's
sign-in fields and nowhere else.

**It is live at `https://appreview.yamin.io`**, stamped by ops from an
earlier commit of this branch, when it signed the reviewer in with a PIN.
"Re-applying the manifest" below moves it to Google and Apple. This is how a
demo tenant is stamped and seeded from nothing, by a person, on the host:

1. Decides the hostname. The phone only talks HTTPS, so the manifest's
   `public_origin` (`https://appreview.yamin.io`) needs its route like any
   tenant's.
2. Stamps it the way any tenant is stamped, from a commit that has this
   branch's server code:

   ```bash
   sudo /opt/jarvis/venv/bin/python scripts/provision_tenant.py --manifest docs/tenants/appreview.yaml
   ```

   The provisioner starts the tenant's app and gateway itself and prints
   the tunnel commands for a person to apply. If an earlier attempt left
   `/opt/appreview` or `appreview-*` units behind, it refuses; remove them
   first with `scripts/provision_tenant.py --teardown appreview --yes`.
3. Fills it and sets up the reviewer's sign-in:

   ```bash
   sudo /opt/jarvis/venv/bin/python /opt/appreview/jarvis-app/scripts/seed_demo_tenant.py
   ```

   This adds three channels with a conversation, eight leads, eight tasks and
   a short Ask exchange, all invented. It gives "Alex Reviewer" an account
   with the address `appreview@34dev.com` (a member, with iMessage, website
   logins and sending switched off so the phone hides them), and turns that
   sign-in back on if a reviewer used "Turn off your sign-in". It makes no
   PIN and no password. On a tenant seeded before PIN sign-in was removed
   it also empties the old PIN hashes and removes
   `/root/onboarding/appreview-reviewer-pin.txt`, and says so.

The script refuses to run against anything that is not this manifest's
tenant (slug, people, addresses, writes off, no other rows), so it cannot
seed a real team. Running it again adds nothing twice. **Run it after every
upgrade of the demo tenant**: the reviewer cannot sign in with Google until
their account row has the address.

### How the reviewer signs in

The manifest sets:

- `signin: google` and `oauth_front: https://join.yamin.io`. "Continue with
  Google" is offered. Google's redirect is the front door's
  (`https://join.yamin.io/oauth/callback`, already registered for the other
  tenants), which sends the browser on to `appreview.yamin.io` by the slug in
  the state. It needs a front-door route for `appreview` (below). No change
  at Google.
- `apple_signin` with `bundle_ids: [com.34dev.jarvis]`. "Continue with Apple"
  is offered, next to Google, which is what guideline 4.8 asks for.
- `operator_access: host`. The operator passphrase is not offered and not
  accepted from the public address (403, the same answer right or wrong). On
  the host it works as before: `http://127.0.0.1:8830`.
- `preflight_person_addresses: [appreview@34dev.com]`. A tenant's start-up
  check refuses to start with the term `34dev` anywhere in its settings,
  because on any other tenant that is a leftover from another team. This key
  exempts that one exact address of that one person, and nothing else: any
  other `34dev` address, or the bare word, still stops the tenant
  (`docs/mobile/verify_demo_preflight.py`). It is the one loosening of a
  safety check in this change.

Only `appreview@34dev.com` signs in as Alex. Any other Google account is
turned away, because nobody joins a team by signing in.

**The Apple button.** The reviewer's own Apple Account has some other
address, so "Continue with Apple" is refused for it at first, with a
message: people cannot add themselves to a team. To try it, the reviewer
signs in with Google, links their Apple Account in Settings → Sign in with
Apple, signs out, and then uses "Continue with Apple". A member has one
Apple Account at a time: if an earlier reviewer left theirs linked, Settings
shows it and "Unlink" comes first. The notes below say all of this.

The iPhone app draws a button only for a way in the server offers
(`SignInChoices` in JarvisKit). `DemoTenantSignInTests` reads
`docs/mobile/fixtures/appreview_auth_methods.json`, the answer the server's
test requires the stamped demo tenant to give
(`{"pin": false, "passphrase": false, "google": true, "apple": true}`), and
checks the phone shows the two buttons and nothing else. The operator
passphrase is never on the phone, on any tenant.

### Re-applying the manifest to the live demo tenant

Not run from here. A person runs it, after the Google account exists.

`--upgrade`, not `--reconfigure`: the change needs new app code as well as
new unit files and settings. The upgrade keeps `/opt/appreview/app-private`
(the accounts and threads databases), `hermes/state` (leads, tasks, the
feed), `jarvis-app/data` (attachments) and skill data. Before it stops
anything it snapshots `/opt/appreview`, the unit files and the platform
database to `/root/backups/appreview/upgrade-<time>/`, and if the app or
gateway is not healthy within 120 seconds it restores that snapshot and
restarts the old version by itself. There is no Postgres schema change
(`SCHEMA_HEAD` is `0001` before and after), so the upgrade's schema check
passes. No SQLite migration is needed either: the code works with the old
PIN columns still there.

As root on the host, in a checkout of this branch at the commit the PR names
(the unit templates and the provisioner come from the checkout; the app tree
is cloned at the manifest's `app_origin_sha`):

```bash
# 0. The front door must know the tenant, or Google's answer has nowhere to go.
front() { systemd-run --quiet --wait --pipe --collect -p User=jarvis-front -p Group=jarvis-front \
  -p EnvironmentFile=/etc/jarvis/front.env -p WorkingDirectory=/opt/jarvis-front/app \
  --setenv=FRONT_DB=/var/lib/jarvis-front/front.db /opt/jarvis/venv/bin/python -m front.cli "$@"; }
front routes
#    wanted: a line with 'slug': 'appreview', 'port': 8830, 'status': 'ready'
#    only if there is none:
front route appreview 8830

# 1. Before: what is there. Read-only; prints no PIN and no hash.
/opt/jarvis/venv/bin/python docs/mobile/demo_tenant_ledger.py > /root/appreview-before.json
curl -s https://appreview.yamin.io/api/auth/methods; echo

# 2. Re-apply. Takes its own snapshot first and prints where.
/opt/jarvis/venv/bin/python scripts/provision_tenant.py --manifest docs/tenants/appreview.yaml --upgrade
#    ends with "upgraded appreview to app <sha>, skills <sha>; app and gateway healthy; snapshot kept in ..."

# 3. The reviewer's account: the address, no PIN.
/opt/jarvis/venv/bin/python /opt/appreview/jarvis-app/scripts/seed_demo_tenant.py
#    says: "reviewer signs in with Google as appreview@34dev.com ...",
#          "emptied N PIN hashes left from before PIN sign-in was removed",
#          "removed /root/onboarding/appreview-reviewer-pin.txt: ..."

# 4. After.
/opt/jarvis/venv/bin/python docs/mobile/demo_tenant_ledger.py > /root/appreview-after.json
diff /root/appreview-before.json /root/appreview-after.json
#    expected to differ in exactly: reviewer.signin_address (now appreview@34dev.com),
#    old_pins.held (now 0), pin_file.exists (now false). Nothing under "rows".
curl -s https://appreview.yamin.io/api/auth/methods; echo
#    expected: {"pin":false,"passphrase":false,"google":true,"apple":true}
curl -s http://127.0.0.1:8830/api/auth/methods; echo
#    expected, on the host only: {"pin":false,"passphrase":true,"google":true,"apple":true}
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' https://appreview.yamin.io/api/auth/google/start
#    expected: 302 to accounts.google.com, with redirect_uri=https%3A%2F%2Fjoin.yamin.io%2Foauth%2Fcallback
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://appreview.yamin.io/api/app/login \
  -H 'content-type: application/json' -d '{"person_key":"reviewer","pin":"x"}'
#    expected: 410
systemctl show appreview-app.service -p Environment | tr ' ' '\n' | grep -E '^(APP_SIGNIN|APP_OAUTH_FRONT|APP_APPLE_AUDIENCES|APP_OPERATOR_ACCESS)='
#    expected: APP_SIGNIN=google, APP_OAUTH_FRONT=https://join.yamin.io,
#              APP_APPLE_AUDIENCES=com.34dev.jarvis, APP_OPERATOR_ACCESS=host
journalctl -u appreview-app.service --since '-10min' | grep 'sign-in:'
#    expected: "sign-in: google on, apple on, operator passphrase host only"
```

Then a person signs in on a phone as `appreview@34dev.com`, to see it with
their own eyes, sends one message to Ask, and tries the Apple link.

To go back: the snapshot directory the upgrade printed has `opt.tar`,
`units.tar` and `platform.dump`; restoring it puts back the old code, the
old units and the databases as they were, PIN hashes included. The removed
PIN file is not in it; the old reviewer PIN is then unknown and a new one
would have to be minted with the old code's `--new-pin`. To remove a
front-door route added in step 0, nothing is needed: it only points at the
tenant's port.

None of this was run against the host from here. What was run is
`docs/mobile/verify_demo_signin.py`: a tenant stamped and seeded with a PIN
as ops found it, then given the manifest as it is now the way the upgrade
re-renders it, then seeded. The code swap, snapshot, restart and the real
Google are the host's part.

**Every demo address but the reviewer's must stay `.invalid`.** A tenant's
units run a start-up check (`scripts/templates/preflight.sh`) that refuses
to start a blocked or live tenant with `.example`, `testco` or `FIXTURE-` in
its config, because on a real tenant those are leftovers from a test stamp.
`docs/mobile/verify_demo_preflight.py` stamps the manifest into a temp
directory and runs that check as the app and gateway units do, before and
after the seed.

For Ask to answer, the demo tenant needs what every tenant needs: its
gateway running and the platform's model key. Send one message as the
reviewer before submitting. The seeded Ask exchange is there so the screen
is not empty; it was written by hand, not by the model.

Check the seed and the start-up check without a host (`<deps>` is a
site-packages directory with the server's dependencies; `<skills clone>` is a
clone of the skills repository that has the commit the manifest pins):

```bash
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_seed.py
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_seed.py --skills <skills clone>
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_preflight.py --skills <skills clone>
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_signin.py --skills <skills clone>
```

Run all four after any change to the manifest or the seed, before stamping
or upgrading. The manifest's `app_origin_sha` must name a commit with the
same seed, the same sign-in settings and the same web bundle;
`verify_demo_seed.py` checks that.

### Reviewer notes template

Paste into App Review Information → Notes. In the sign-in fields put the
user name `appreview@34dev.com` and that Google account's password. **The
password is typed there by a person and is nowhere in this repo.** One
bracketed value is left for a person: the contact.

```text
Jarvis for Teams is the iPhone app for teams that already use the Jarvis
service (https://yamin.io). The name under the icon is "Jarvis". There is
no public sign-up: a team's owner adds its members, and each team has its
own server address. We have set up a demo team with sample data for review.

HOW TO SIGN IN
1. Open the app. On the first screen enter the team address and tap Continue:
   https://appreview.yamin.io
2. Tap "Continue with Google". Sign in to Google with the user name and
   password in the Sign-In Information fields of this submission:
   appreview@34dev.com
   This account is a member of the demo team. Any other Google account is
   turned away, because people cannot add themselves to a team.

SIGN IN WITH APPLE
"Continue with Apple" is on the same screen. It signs in an existing team
member, so an Apple Account that is not yet linked to a member is refused
with a message. To try it:
1. Sign in with Google as above.
2. Open Settings → Sign in with Apple and link your Apple Account. If it
   shows an Apple Account already linked, tap Unlink first.
3. Sign out, then tap "Continue with Apple".

WHAT TO LOOK AT
- Home: the demo team's channels and "Ask Jarvis".
- Ask Jarvis: an AI assistant. Before the first message the app asks for
  consent to send it to our AI provider (Anthropic).
- Leads, Tasks and Activity: the demo team's sample records. All names,
  phone numbers and addresses are fictional. Approvals is empty: nothing is
  waiting for this person.

ACCOUNT DELETION
Settings → "Your sign-in" turns off the signed-in person's access at once,
removes their Apple link, and files a deletion request. The app asks you to
sign in again, with Google or Apple, to confirm it is you. Records shared
with the team (tasks, leads, messages) belong to the team, so they are
removed by the team's owner: Settings → "Delete this team" (owner only)
deletes the team's messages, leads, tasks, files and every member's sign-in,
and closes the team. The demo login is a team member, not the owner, so
"Delete this team" is not shown to it. If you use "Your sign-in", the demo
login stops working; contact us at [contact email or phone] and we will
turn it back on.

NOT IN THIS APP
Connecting a Google mailbox or a Mac for iMessage is optional and is done by
a team on its own accounts. The demo team has neither.
```

Turning the demo login back on after a reviewer closes it is the seed again
(step 3 above); nothing else changes and the password stays the same.

## Live steps for the other tenants

Not run from here; each is a person's step with its own yes.

The manifests of `tega`, `eddie`, `blake` and `martin` pin app `ff895c1`,
which has no Sign in with Apple and still has PIN sign-in. The `apple_signin`
block in their manifests does nothing until each is upgraded to this
branch's code, so each needs a code deploy first. The same upgrade removes
PIN sign-in on that tenant. `dev34`'s manifest is on the host; unless its
`app_origin_sha` already names a commit of this branch, the same holds for
it.

**Before upgrading a tenant, check each person has a Google sign-in
address.** These four are `signin: google` already, so from their public
address a PIN is refused today and nothing changes there. What the upgrade
removes is the PIN on the host itself (`http://127.0.0.1:<port>`), which is
the last way in for a person whose account has no Google address. The
manifests of `eddie`, `blake` and `martin` give their owners `.invalid`
placeholder addresses; the address that signs in is the one on the account
row, set on the host. Look, and set one where it is missing:

```bash
SLUG=eddie; OPT=/opt/$SLUG
cli() { (cd $OPT/jarvis-app && runuser -u jarvis-$SLUG -- env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
  HOME=$OPT/app-private JARVIS_ACCOUNTS_DB=$OPT/app-private/jarvis_accounts.db HERMES_HOME=$OPT/hermes \
  JARVIS_SKILLS_ROOT=$OPT/skills/openclaw-imports \
  JARVIS_IDENTITY_CONFIG=$OPT/skills/openclaw-imports/_shared/identity.json \
  JARVIS_RUNTIME_CONFIG=$OPT/skills/openclaw-imports/_shared/runtime.json \
  /opt/jarvis/venv/bin/python -m app.accounts_cli "$@"); }
cli list                                          # each person, role, and sign-in address; no secret
cli set-email owner <the owner's Google address>  # a human decision: it is who may sign in
```

(The same invocation `scripts/signup_worker.py` uses.) Then have the owner
sign in with Google once at the public address, on the old code, before the
upgrade: if that works today it works after.

Then, per tenant, as root, under the agent lock, in a checkout of the merged
commit:

```bash
# 1. In docs/tenants/<slug>.yaml set app_origin_sha to the merged commit
#    (apple_signin is already there). dev34: edit its manifest on the host
#    and add the three apple_signin lines too.
# 2. Upgrade. Snapshots to /root/backups/<slug>/upgrade-<time>/ first; restores it by itself if unhealthy.
/opt/jarvis/venv/bin/python scripts/provision_tenant.py --manifest docs/tenants/<slug>.yaml --upgrade
#    A tenant with a Google mailbox connected (tega has one) stops here and asks for
#    --restart-approved; that is a human yes.
# 3. Check.
curl -s http://127.0.0.1:<app port>/api/auth/methods; echo
#    expected: "pin": false, "google": true, "apple": true
journalctl -u <slug>-app.service --since '-10min' | grep 'sign-in:'
#    expected: "sign-in: google on, apple on, ..."
/opt/jarvis/venv/bin/python scripts/prove_isolation.py --slug <slug>
```

Rollback: the snapshot the upgrade printed (`opt.tar`, `units.tar`,
`platform.dump`), which puts back the old code with PIN sign-in and the
databases as they were. Once a tenant is on this code, later changes to its
`apple_signin` block (adding the `.p8` key) are a `--reconfigure`.

The host proofs that used an owner PIN file (`docs/model/verify_tenant_chat.py`
and the others under `docs/model/` and `docs/channels/verify_tenant_channel.py`)
now take `--session-file`: a chmod-600 file with the `jarvis_session` cookie
from that person's own Google sign-in.

Dropping the old PIN columns is separate and later, per tenant, with its own
yes: `docs/accounts/PIN_COLUMNS_MIGRATION.md`.

## What still needs a person

1. **An Xcode build.** Nothing here has been compiled by Xcode since Sign in
   with Apple was added. The UIKit half of `Platform.swift` (the Apple sheet,
   Apple's button and the Google confirmation sheet) has only been read,
   never compiled. Build for a simulator and a device first.
2. **Signing.** Open the project signed in to team `HN5S652G6D`; Xcode
   creates the certificate and profile.
3. **Try Sign in with Apple on a real device** against a tenant with
   `apple_signin` on. The simulator can show the sheet but is not a test of
   the whole flow.
4. **Screenshots** on a Mac: 6.9-inch (iPhone 17 Pro Max class) at least.
   Debug builds open on any reference screen with
   `xcrun simctl launch booted com.34dev.jarvis -JarvisPreview <nn>`
   (`README.md`); those screens use invented rows.
5. **The real icon** (above).
6. **Archive and upload** (Product → Archive, a Release build).
7. **Republish yamin.io** so the privacy page matches `site/privacy.md`.
8. **Create `appreview@34dev.com`** in Google Workspace, with 2-Step
   Verification off for it. Sign in once with it from a new browser to see
   what a stranger sees.
9. **The Sign in with Apple key** (`.p8`) on the host for each tenant, and
   its three lines in each manifest (above).
10. **Re-apply the demo manifest** to the live demo tenant (above), then put
    `https://appreview.yamin.io` in the notes and the Google user name and
    password in App Store Connect's sign-in fields.
11. **Turn on "Session age claims"** for the Google OAuth app, if an owner
    should be able to delete a team by confirming with Google.
12. **Deploy this branch's server code** to the tenants the app will reach
    (above). An older server has no `/api/app/apple`; the app then shows no
    Apple button there, which fails 4.8 wherever Google is offered.

## Risks App Review may raise

- **A Google sign-in a reviewer cannot finish.** Google may ask a sign-in
  from a new device or country to prove who it is (a code to a phone, a
  recovery address). A reviewer cannot pass that. Keep 2-Step Verification
  off for `appreview@34dev.com`, and if a review is rejected at sign-in,
  check the Workspace admin console's sign-in log for that user first.
- **Account deletion (5.1.1(v)).** A member's in-app control turns off the
  sign-in and files a deletion request; it does not delete the account
  record or the team's shared records. Only the owner's "Delete this team"
  deletes data. Apple asks for deletion, not deactivation. The notes above
  explain why; if that is not accepted, the server needs a way to complete a
  member's deletion request, which is not built.
- **Team deletion with Google needs "Session age claims".** Until it is on
  for the OAuth app, an owner confirms team deletion with Apple, or not at
  all from the phone ("Confirming a deletion" above).
- **What "Delete this team" leaves on a provisioned tenant**, and says it
  leaves, before the owner confirms and in the result: the team's settings
  files on the host (people's names and email addresses; the app's unit
  cannot write them) and the rows of the platform tables in Postgres (the
  app's database role cannot delete). A person with root finishes with
  `provision_tenant.py --teardown <slug> --yes`. Until then the tenant's
  units keep running with sign-in off.
- **The demo login cannot show "Delete this team".** Alex is a member. Only
  the owner (Morgan) sees it, and Morgan's address is a `.invalid` one that
  no Google account has, so nobody can sign in as the owner. If App Review
  asks to see team deletion work, that needs a second real Google account
  as the demo owner, and using it deletes the demo team: it has to be torn
  down, stamped and seeded again.
- **The word "Jarvis"** (above). The store name is settled; 5.2.1 is the open part.
- **Business app with no public sign-up.** The reason the demo tenant
  exists; the notes say so up front.
- **The first screen asks for a server address.** A reviewer with no notes
  cannot get past it, so the address must be in the notes.

## Checks

```bash
cd ios/JarvisKit && swift test                               # the client, incl. Sign in with Apple and the deletion confirmations
ios/reference/typecheck/check.sh                             # the app's sources, and AppStoreReadinessTests
LT_PYTHONPATH=<deps> python3 docs/accounts/verify_reauth.py       # the fresh Google sign-in that confirms a deletion
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_apple_signin.py   # the server's Apple sign-in, against a stand-in Apple
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_app_signin.py     # phone sign-in; the old PIN route answers 410
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_seed.py      # the demo tenant and its seed
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_preflight.py --skills <skills clone>   # the tenant start-up check on the demo manifest
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_signin.py --skills <skills clone>      # the demo tenant offers Google and Apple; re-applying keeps its data and clears the PIN
LT_PYTHONPATH=<deps> python3 docs/accounts/verify_tenant_delete_two_user.py --skills <skills clone>   # team deletion on the two-user layout
LT_PYTHONPATH=<deps> python3 docs/accounts/verify_pin_columns_migration.py                  # the migration that drops the PIN columns, and its rollback
node docs/frontend/verify_signin_methods.mjs --node-modules frontend/node_modules               # the web sign-in screen draws only what is offered
```

Three of these stamp a two-user tenant in a temp directory. Two of them also
run the app as the unit's own user under the unit's mounts, which needs root
or passwordless sudo; without it those parts fail rather than skip.

None of these is an Xcode build, a run against Apple or Google, or a run on
a provisioned tenant.
