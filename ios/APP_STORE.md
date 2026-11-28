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
| Version / build | 1.0 / 1 (`MARKETING_VERSION`, `CURRENT_PROJECT_VERSION` in the project file) |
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

The sign-in screen offers Google, Apple and PIN, each only when the team's
server has it. Apple sign-in on a server is off until that tenant has

```yaml
apple_signin:
  bundle_ids:
  - com.34dev.jarvis
```

in its manifest (`scripts/provision_tenant.py` turns it into
`APP_APPLE_AUDIENCES`). **Every tenant the store app can reach and that
offers Google sign-in needs this block**, or that tenant shows Google without
Apple. Adding it to an existing tenant is a reconfigure and a restart, which
a person approves and does.

Who an Apple Account is: a linked account signs in as its member; otherwise
a verified, non-relay email that is exactly one enabled member's sign-in
email links and signs in; otherwise it is refused. A member who hides their
email links from Settings → Sign in with Apple after signing in another way.
Nobody joins a team by signing in with Apple.

**Revoking tokens.** Apple expects an app to revoke its tokens when a person
deletes their account. The server does that when a link is removed, a
sign-in is closed or a team is deleted, but only when it has a Sign in with
Apple key:

1. Apple Developer → Certificates, Identifiers & Profiles → Keys → new key,
   enable Sign in with Apple, primary App ID `com.34dev.jarvis`. Download the
   `.p8` once. Note the Key ID.
2. Put the file on the host in the tenant's app-private directory, owned by
   the tenant's app user, mode 600. Never in the repo.
3. Add to the tenant's manifest, next to `bundle_ids`:
   `team_id: HN5S652G6D`, `key_id: <the Key ID>`, `key_file: /opt/<slug>/app-private/AuthKey_<Key ID>.p8`.

Without the key, sign-in still works; removing a link says that Apple was
not told and how to remove Jarvis in the phone's Settings, and the server
counts it (`apple_revoke_skipped_unconfigured`).

The server stores Apple links in a new table, `apple_identities`, in the
tenant's accounts database. It is created the first time a tenant with
`apple_signin` uses it. No migration has been run anywhere.

## Demo tenant for the reviewer

`docs/tenants/appreview.yaml` is an invented brokerage, "Maple Street Realty
(Demo)". Every person in it has a reserved `.invalid` address (mail to one is
never delivered), its writes are blocked, and no Google account is connected,
so it cannot send anything. Stamping and seeding it is done by a person, on
the host:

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
3. Fills it and mints the reviewer's login:

   ```bash
   sudo /opt/jarvis/venv/bin/python /opt/appreview/jarvis-app/scripts/seed_demo_tenant.py
   ```

   This adds three channels with a conversation, eight leads, eight tasks and
   a short Ask exchange, all invented, and one PIN for the person "Alex
   Reviewer" (a member, with iMessage, website logins and sending switched
   off so the phone hides them). The PIN is written to
   `/root/onboarding/appreview-reviewer-pin.txt`, readable by root only. It
   is not printed and is not in the repo. The database keeps only a hash.

The script refuses to run against anything that is not this manifest's
tenant (slug, people, addresses, writes off, no other rows), so it cannot
seed a real team. Running it again adds nothing twice. It mints a new PIN
only when the reviewer has none, which is what happens after a reviewer
tries "Turn off your sign-in"; `--new-pin` forces one. After either, update
the PIN in App Store Connect.

**Reviewer login method: PIN.** No Google account and no Apple Account is
needed.

**The demo addresses must stay `.invalid`.** A tenant's units run a start-up
check (`scripts/templates/preflight.sh`) that refuses to start a blocked or
live tenant with `.example`, `testco` or `FIXTURE-` in its config, because on
a real tenant those are leftovers from a test stamp. The demo tenant gets no
exemption from it. `docs/mobile/verify_demo_preflight.py` stamps the manifest
into a temp directory and runs that check as the app and gateway units do,
before and after the seed.

**Sign in with Apple is off on the demo tenant** (the manifest has no
`apple_signin` block), so a reviewer sees the PIN sign-in only. It can be
turned on without the `.p8` key: the block with `bundle_ids` alone is enough
to sign in and to link from Settings; the key only adds revocation at Apple.
Decide which before submitting, because the reviewer notes below have a
paragraph for each case. If the reviewer should be able to see the Apple
button, turn it on.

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
```

Run all three after any change to the manifest or the seed, before stamping.

### Reviewer notes template

Paste into App Review Information → Notes, and put the address and PIN in
the sign-in fields. Replace the three bracketed values and keep one of the
two Sign in with Apple paragraphs.

```text
Jarvis for Teams is the iPhone app for teams that already use the Jarvis
service (https://yamin.io). The name under the icon is "Jarvis". There is
no public sign-up: a team's owner adds its members, and each team has its
own server address. We have set up a demo team with sample data for review.

HOW TO SIGN IN
1. Open the app. On the first screen enter this address and tap Continue:
   [https://appreview.yamin.io]
2. Tap "Sign in with PIN", choose "Alex", and enter this PIN (letters and
   digits, the dashes are added for you):
   [PIN]
No Google or Apple account is needed.

SIGN IN WITH APPLE
[Keep one of these two paragraphs.]
[Demo tenant with apple_signin on:] "Continue with Apple" signs in an
existing team member. To try it: sign in with the PIN, open Settings → Sign
in with Apple and link your Apple Account, sign out, then use Continue with
Apple. An Apple Account that is not linked to a team member is refused with
a message, because people cannot add themselves to a team.
[Demo tenant as the manifest is now, apple_signin off:] The sign-in screen
shows the methods the team's server offers. A team that offers Google also
offers Sign in with Apple. The demo team offers neither, only a PIN, so no
Apple or Google button appears.

WHAT TO LOOK AT
- Home: the demo team's channels and "Ask Jarvis".
- Ask Jarvis: an AI assistant. Before the first message the app asks for
  consent to send it to our AI provider (Anthropic).
- Leads, Tasks and Activity: the demo team's sample records. All names,
  phone numbers and addresses are fictional. Approvals is empty: nothing is
  waiting for this person.

ACCOUNT DELETION
Settings → "Your sign-in" turns off the signed-in person's access at once,
removes their PIN and Apple link, and files a deletion request. Records
shared with the team (tasks, leads, messages) belong to the team, so they
are removed by the team's owner: Settings → "Delete this team" (owner only)
deletes the whole team's data. The demo login is a team member, not the
owner. If you use "Your sign-in", the demo PIN stops working; contact us at
[contact email or phone] and we will issue a new one.

NOT IN THIS APP
Connecting a Google mailbox or a Mac for iMessage is optional, is done by a
team on its own accounts, and is switched off for the demo login.
```

## What still needs a person

1. **An Xcode build.** Nothing here has been compiled by Xcode since Sign in
   with Apple was added. The UIKit half of `Platform.swift` (the Apple sheet
   and Apple's button) has only been read, never compiled. Build for a
   simulator and a device first.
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
7. **Republish yamin.io** so the privacy page has the new sections.
8. **The Sign in with Apple key** (`.p8`) on the host, and `apple_signin` in
   the manifest of every tenant the app is used with.
9. **Provision and seed the demo tenant** (above), on a host a person
   chooses, and put its address and PIN in App Store Connect.
10. **Deploy this branch's server code** to the tenants the app will reach.
    An older server has no `/api/app/apple`; the app then shows no Apple
    button there, which fails 4.8 wherever Google is offered.

## Risks App Review may raise

- **Account deletion (5.1.1(v)).** A member's in-app control turns off the
  sign-in and files a deletion request; it does not delete the account
  record or the team's shared records. Only the owner's "Delete this team"
  deletes data. Apple asks for deletion, not deactivation. The notes above
  explain why; if that is not accepted, the server needs a way to complete a
  member's deletion request, which is not built.
- **Team deletion needs the owner's PIN.** An owner who only ever signed in
  with Google or Apple has no PIN to type and cannot delete the team from
  the phone.
- **The word "Jarvis"** (above). The store name is settled; 5.2.1 is the open part.
- **Business app with no public sign-up.** The reason the demo tenant
  exists; the notes say so up front.
- **The first screen asks for a server address.** A reviewer with no notes
  cannot get past it, so the address must be in the sign-in fields as well
  as the notes.

## Checks

```bash
cd ios/JarvisKit && swift test                               # the client, incl. Sign in with Apple
ios/reference/typecheck/check.sh                             # the app's sources, and AppStoreReadinessTests
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_apple_signin.py   # the server's Apple sign-in, against a stand-in Apple
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_seed.py      # the demo tenant and its seed
LT_PYTHONPATH=<deps> python3 docs/mobile/verify_demo_preflight.py --skills <skills clone>   # the tenant start-up check on the demo manifest
```

None of these is an Xcode build, a run against Apple, or a run on a
provisioned tenant.
