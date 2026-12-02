# iPhone app without PIN sign-in: findings and plan

Status: **built since, and further than this plan.** This document is the
investigation as it was written, kept as the record. The decisions taken
afterwards differ from it in places:

- PIN sign-in is removed everywhere (iPhone app, web and server), not only
  on the iPhone. `POST /api/login` with a PIN and `POST /api/app/login`
  answer 410.
- A fresh Google or Apple sign-in, with the typed phrase and nonce, replaces
  the PIN on both team deletion and the account deletion request
  (`app/reauth.py`). The server no longer accepts a PIN anywhere.
- The demo reviewer signs in with Google as `appreview@34dev.com`.
- The old PIN columns are dropped by a separate migration that nothing runs
  (`docs/accounts/PIN_COLUMNS_MIGRATION.md`).

What is current: `ios/APP_STORE.md`. No live host was changed by any of it.

As written then: investigation only. No code, manifest or live host was
changed to write it, and nothing was run against a live host.

The direction: the iPhone app offers Sign in with Google and Sign in with
Apple, and no PIN.

Read against the branch `cursor/ios-native-web-parity-84f2` at `aee108a`.
Where a fact is about a live host or a Google or Apple console, it is marked
"not checked", because none of those can be read from the repository.

## Summary

- Take PIN out of the iPhone app and leave it on the server and the web
  (option a below). The server already has both non-PIN ways to sign a phone
  in, so sign-in itself needs almost no server work.
- Three things in the app use a PIN for something other than signing in, or
  depend on it, and each needs a replacement before the PIN goes:
  1. "Delete this team" requires the owner's PIN on the server, with no
     alternative.
  2. "Your sign-in" (the account deletion request) takes a PIN, or an Apple
     proof for people who linked Apple. A person who signs in with Google only
     has neither once the PIN is gone.
  3. The demo tenant for App Review is PIN-only today.
- The replacement for the PIN confirmation is a fresh sign-in with the provider
  the person uses: Apple (the server check exists already) or Google (new).
- No tenant manifest in the repository turns Sign in with Apple on. Without
  it a tenant shows the phone a Google button alone, which is what guideline
  4.8 is about, and a tenant with neither Google nor Apple cannot be reached
  from the phone at all.
- Tenant zero (the live app on port 8700) runs `main`, which has no phone
  sign-in routes. A PIN is the only way the iPhone app signs in there today.

## 1. What removing PIN from the iPhone app touches

### iPhone app (`ios/JarvisApp`)

| File | What is there now |
| --- | --- |
| `Screens/SignInScreen.swift` | The "Sign in with a PIN" link, the list of people, the PIN field and `submit()`. A PIN-only tenant opens straight on this form. |
| `JarvisApp.swift` | `signIn(personKey:pin:)`. |
| `Screens/PhoneSettings.swift` | `PinEntry`; "Your sign-in" asks for "Your PIN", or the Apple Account when the person has no PIN; "Delete this team" asks for "Owner PIN". |
| `Screens/ChatScreen.swift` | The operator notice mentions an owner PIN reset. Wording only. |
| `Preview/Previews.swift`, `Preview/LaunchPreview.swift` | Previews 02 (PIN people) and 03 (PIN entry). |

A new state is needed: a tenant that offers the phone neither Google nor
Apple. Today the app falls back to the PIN form there. Without PIN the screen
has to say that this team has no sign-in the iPhone app can use, and not draw
an empty screen.

### JarvisKit (`ios/JarvisKit`)

| File | What is there now |
| --- | --- |
| `Presentation.swift` | `SignInWording`, `SignInChoices` (`pin`, `pinLink`, `pinOpenAtStart`), `PinFormat`. |
| `Models.swift` | `AuthMethods.pin`, `googleOnly`. |
| `JarvisClient.swift` | `people()`, `login(personKey:pin:)`, `requestAccountDeletion(pin:)`, `deleteTeam(pin:phrase:nonce:)`, `asksForThePIN`. |
| `CookieJar.swift`, `SessionStore.swift` | The cookie session kind. A PIN sign-in on the phone is `POST /api/login`, which gives the 12-hour web cookie. Google and Apple give device tokens. With PIN gone the cookie kind has no user. |
| `PreviewFixtures.swift` | Fixtures for the PIN screens. |

### Server auth endpoints

| Endpoint | Used by the phone for | After the change |
| --- | --- | --- |
| `GET /api/auth/methods` | Which buttons to draw (`pin`, `passphrase`, `google`, `apple`) | Unchanged. The phone ignores `pin`. |
| `GET /api/people` | The PIN picker | Not called by the phone. |
| `POST /api/login` | PIN sign-in (cookie) | Not called by the phone. Stays for the web. |
| `POST /api/app/login` | Nothing. It trades a PIN for device tokens, and no iOS code calls it; only verify scripts do. | Refuse it from the public address, or remove it, so "no PIN on the phone" is a server rule and not only a missing button. `verify_app_signin.py`, `verify_apple_signin.py` and `verify_demo_signin.py` use it to get device tokens; keeping it for the host leaves them working. |
| `GET /app/start`, `POST /api/app/exchange` | Google sign-in | Unchanged. |
| `POST /api/app/apple/nonce`, `POST /api/app/apple`, `POST /api/apple/link` | Apple sign-in and linking | Unchanged. |
| `POST /api/account/deletion-request` | "Your sign-in". Takes `pin`, or an Apple identity token and nonce. | Needs a Google proof as a third choice. |
| `POST /api/account/tenant-deletion` | "Delete this team". `pin` is a required field, checked with `auth.verify_pin`. | Needs to accept an Apple or Google proof in place of the PIN. |

Two server messages tell a phone user to use a PIN and would be wrong:
`app_start` in `app/devices.py` ("Sign in with your PIN in the Jarvis app.")
and `_google_off_page` in `app/google_oauth.py`.

### Web sign-in

Nothing has to change. `frontend/src/jm/SignIn/SignIn.tsx`,
`frontend/src/screens/Login.tsx` and `frontend/src/lib/api.ts` already draw
what `/api/auth/methods` reports. The web has no control for either deletion,
so the confirmation change does not reach it.

### Manifests and tenant settings

- `docs/tenants/appreview.yaml` is `google: off` with no `apple_signin` block:
  PIN-only. It has to become Google and Apple (section 4).
- `tega`, `eddie`, `blake`, `martin` and `scripts/templates/selfserve-manifest.yaml`
  have `signin: google` and `oauth_front: https://join.yamin.io`. None has
  `apple_signin`. Each tenant the store app can reach needs
  `apple_signin: {bundle_ids: [com.34dev.jarvis]}`.
- `rehearsal` has no `signin` line, so it is PIN by default, and it has a
  Google redirect registered.
- dev34's manifest is on the host, not in the repository. It was made from
  the self-serve template, so it should be `signin: google`. Not checked.

### Demo seed

`scripts/seed_demo_tenant.py` mints the reviewer's PIN and writes it to
`/root/onboarding/appreview-reviewer-pin.txt`. It should stop, and the
reviewer already seeded on the live demo tenant has a PIN that should be
cleared. `accounts_cli` has `set-pin` and no way to clear one.

The seed's guard (`check_tenant`) refuses a tenant whose people have
addresses outside a reserved domain. So the demo Google address cannot go in
the manifest. It goes on the account row on the host
(`python -m app.accounts_cli set-email reviewer <address>`).

### Tests

- Swift: `AppleSignInTests`, `DemoTenantSignInTests`, `JarvisKitTests`,
  `SessionStoreTests`, `WebParityTests` in JarvisKit, and
  `ios/reference/typecheck/Tests/AppStoreReadinessTests.swift`.
  `DemoTenantSignInTests` asserts today that a PIN-only tenant opens on the
  PIN form; it flips to asserting the "no sign-in for the iPhone app" state.
- Reference pictures `02-signin-pin-people` and `03-signin-pin-entry`,
  `ios/reference/web/routes.mjs`, and the fixture
  `docs/mobile/fixtures/appreview_auth_methods.json`.
- Python: `docs/mobile/verify_demo_signin.py` (asserts PIN is the only way
  in, and that `/api/app/login` works), `verify_demo_seed.py` (asserts the
  PIN file), `verify_apple_signin.py` and `verify_app_signin.py` (use
  `/api/app/login`), `docs/accounts/verify_tenant_delete*.py` and
  `verify_deletion_request.py` (confirm with a PIN).
- Documents: `ios/README.md`, `ios/APP_STORE.md` (reviewer notes and the
  re-apply steps are written for PIN), `site/privacy.md` (lists PIN as a
  sign-in; still true for the web).

## 2. Where else PIN is used

"Phone only" means the item is affected only by taking PIN out of the iPhone
app. "Server and web" means it breaks only if PIN is removed from the server
(option c).

| Area | Depends on PIN? | Affected by |
| --- | --- | --- |
| Mac iMessage helper pairing (`mac-helper/`, `app/imessage.py`, `app/mac_app.py`) | No. It uses its own one-time 8-character code (`mac_pairings`, 10 minutes), minted by any signed-in person, and the Mac then holds its own device token. | Nothing. |
| Phone device tokens (`app/devices.py`: exchange, refresh, sign-out, device list) | No. | Nothing, apart from `/api/app/login` above. |
| iMessage-triggered flows | No. The "pin" pattern in `text_followup` is about one-time codes inside texts. | Nothing. |
| Operator access | No. It is the `APP_PASSPHRASE`, separate from PIN, and it never signs a phone in. | Nothing. |
| Operator support procedure | Yes. Reading a body is done by "an owner PIN reset with consent" (`accounts_cli set-pin`); `Ask.tsx` and `ChatScreen.swift` say so. | Server and web. On the phone, wording only. |
| "Delete this team" | Yes. Owner role, the owner's PIN, the typed phrase, a one-time nonce and a confirm header. The control exists only in the iPhone app. | Phone only, and it is a blocker: with no PIN field the app cannot send what the server requires. It is already unusable for an owner who has no PIN, which is every owner on a Google tenant unless ops minted one. |
| Account deletion request ("Your sign-in") | Partly. PIN, or an Apple proof. The control exists only in the iPhone app. | Phone only. A person who signs in with Google and has not linked Apple is left with no way to confirm. |
| Web sign-in for PIN tenants (rehearsal, tenant zero, any tenant without `signin: google`) | Yes. | Server and web. |
| Spencer's team on dev34 | If dev34 follows the template, its public address is already Google-only and nobody there signs in with a PIN from outside. Not checked. If it was changed to PIN, its people keep PIN on the web under options a and b and lose the iPhone app until they have Google or Apple. | Phone only under a and b. |
| Tenant zero (live, port 8700, `main`) | `main` has no `app/devices.py`, `apple_signin.py` or front door. The iPhone app signs in there by PIN and nothing else. | Phone only: the app stops working against tenant zero until tenant zero runs code with the phone routes. |
| Loopback PIN on Google-only tenants | Yes. The signup worker mints an owner PIN into a root-only file for proofs run on the host. | Server and web. |
| `/api/people` and `/api/team/directory` | `/api/people` lists only people with a PIN. | Server and web. |
| Roles (`accounts.set_role`) | One refusal message says "set a PIN first". | Server and web. |
| Verify scripts and the fixture sandbox | More than 40 scripts under `docs/` sign in with a PIN or mint one, and the verify sandbox, the testco fixtures and PROMPT 1-6 do too. `scripts/RESTORE.md` step 6 is a PIN login. | Server and web. |
| PIN tables | `accounts.pin_hash` and `pin_salt`; lockout and throttle are in memory. | Server and web. Dropping the columns is a schema migration. |

## 3. Scope options

### (a) The iPhone app drops PIN; the server and web keep it

Recommended.

- Meets the direction. The web, the host proofs, the support procedure and
  the whole verify suite are untouched.
- Cost: the two deletion confirmations need a replacement, the app cannot
  reach a tenant that has neither Google nor Apple (tenant zero today), and
  every tenant the app reaches needs `apple_signin` for 4.8.
- `POST /api/app/login` should be refused from the public address (or
  removed), so the server enforces what the screen shows.

### (b) A per-tenant setting to turn PIN off

Most of this exists. `signin: google` already refuses PIN and the passphrase
from the public address and keeps them on the host. tega, eddie, blake,
martin and the self-serve template use it.

- A stricter value (no PIN anywhere, including the host) would be new, and
  it would remove the host proofs and the PIN reset used for support on that
  tenant. There is no need for it to meet the direction.
- On its own, (b) does not meet the direction: a tenant that leaves PIN on
  still shows PIN in the app.
- Use the existing setting together with (a): a tenant that wants no PIN on
  the web either sets `signin: google`.

### (c) Remove PIN entirely

Not recommended.

- Breaks web sign-in on rehearsal, tenant zero and any PIN tenant; the host
  proofs; the support procedure; the fixture sandbox; and more than 40 verify
  scripts, which would all need a new way to get a session.
- Needs a schema migration to drop the columns, and a replacement for
  break-glass recovery when a person loses their Google account.
- Largest change, most live risk, and nothing the direction asks for.

### What replaces the PIN on the two deletions

The PIN is there as proof that the person holding the phone is the account's
owner, and not someone with an unlocked phone. The replacement keeps that: a
fresh sign-in with the provider, done at the moment of confirming.

- **Apple.** The app asks for a new Apple identity token bound to a
  server-issued nonce (Face ID or the device passcode on the system sheet).
  `apple_signin.proves()` checks it and already guards the account deletion
  request. Extend it to team deletion.
- **Google.** New. The app opens a Google round trip in the sign-in sheet,
  the server checks that the returned verified email is the caller's own,
  and records a one-time proof that the deletion request then spends. The
  `oauth_states` table can hold it, so no schema change.
  - Google's documented `prompt` values are `none`, `consent` and
    `select_account`; there is no documented way to force the password to be
    typed again. Two things make it a real re-authentication: the app opens
    the sheet as a private session (no saved Google cookies, so the person
    signs in from scratch), and the server asks for the `auth_time` claim and
    refuses an old one. Google's page says `auth_time` "must be enabled in
    settings"; which setting was not established.
- Team deletion keeps the typed phrase, the one-time nonce, the confirm
  header and the owner role. The server goes on accepting a PIN where one
  exists, so nothing that works today stops.
- An owner whose tenant offers neither Apple nor Google cannot confirm from
  the phone. That owner cannot sign in to the phone either, so nothing is
  lost.

## 4. Google and Apple on the demo tenant (appreview.yamin.io)

### Google redirect

Two ways. The first needs no change at Google if the redirect is already
registered, which is how tega and eddie are set up.

1. Through the front door. In the manifest: remove `google: off`, add
   `signin: google` and `oauth_front: https://join.yamin.io`. Google's
   redirect is then `https://join.yamin.io/oauth/callback` for every tenant,
   and the front door forwards the callback to `appreview.yamin.io` by the
   slug in the state. It needs a front-door route for `appreview`
   (`python -m front.cli route appreview 8830 --owner <email>`; check with
   `python -m front.cli routes`). Not checked on the host.
2. Directly. Add `https://appreview.yamin.io/oauth/callback` as an
   authorised redirect on the web client in the Google Cloud project
   `jarvis-platform-507204`, and leave `oauth_front` out.

Keep `operator_access: host`.

### Sign in with Apple

Guideline 4.8 has an exception for a business app that requires an existing
enterprise account. Jarvis might qualify, but its accounts are Google
sign-ins, the case 4.8 names. The plan does not rely on the exception.

- Manifest: `apple_signin: {bundle_ids: [com.34dev.jarvis]}`. The app's
  entitlement is already in the project. The App ID needs the Sign in with
  Apple capability in the developer account (not checked).
- The server creates the `apple_identities` table on first use. That is a
  schema addition on a live tenant.
- **Is a .p8 key needed?** Not to sign in or to link. It is needed for the
  server to revoke the link at Apple when a person unlinks, closes their
  sign-in, or the team is deleted. Without it the server skips the revoke,
  counts it (`apple_revoke_skipped_unconfigured`) and tells the person Apple
  was not told. Apple expects apps with Sign in with Apple to revoke tokens
  when an account is deleted, so the key (with `team_id`, `key_id`,
  `key_file`) should be on the host before submission. The key file never
  goes in the repository.
- A reviewer who taps "Continue with Apple" with their own Apple Account is
  refused ("not on this team yet"), because Apple sign-in only works for a
  member whose Apple Account is linked or whose Apple email matches a
  member's. The notes have to say: sign in with Google first, then link
  Apple in Settings. A reviewer who skips the notes may read the refusal as
  a broken button.

### Can a member be a Google account outside a Workspace the tenant controls?

Yes. Sign-in matches the verified `email` claim to an enabled account's
sign-in address and does not look at the hosted domain. A consumer Gmail
address works if the OAuth consent screen's user type is External.
`docs/platform/decisions.md` records a consumer Gmail address connecting on
rehearsal, which only an External app allows. If the user type were
Internal, an outside account would get `org_internal`.

### The demo Google account as the App Review path: risks

- **New-device challenge.** Google may ask "verify it's you" (a code to a
  recovery phone or address) when a new account is signed in to from an
  unfamiliar device and network. The reviewer cannot answer it, and review
  stops there. This is the main risk and it cannot be ruled out from our
  side. An account in a Workspace that 34 DEV administers is safer than a
  new consumer Gmail: the admin controls 2-step verification and can turn a
  login challenge off for a short time. Sign in to the account from a few
  places before submitting, and keep someone reachable during review.
- **2-step verification** must be off for the account, and stay off.
  Google has enrolled consumer accounts in it without being asked.
- **Consent screen, publishing status.** Sign-in asks only for `openid`,
  `email` and `profile`. Google's audience page says that for those scopes a
  user does not have to be a listed test user, sees no warning, and has no
  7-day expiry, even in Testing status. So the 100-test-user limit and the
  unverified-app screen apply to the mailbox connect scopes, not to signing
  in. The reviewer should not be asked to connect a mailbox: the demo tenant
  has `writes_posture: blocked` and the notes should say the connect buttons
  are not part of the review.
- **Brand verification.** In production status the app name and logo may
  not show on Google's screen until the brand is verified. Sign-in still
  works. The project's status was not checked.
- **Shared password.** The account's password goes in App Store Connect,
  typed there by a person, and nowhere in the repository. The account
  should be a member of the demo team only, with no mailbox connected.
- **Fallback if Google blocks the reviewer.** Guideline 2.1 allows a
  built-in demo mode in place of a demo account "with prior approval by
  Apple". A second fallback is a demo-tenant-only rule that signs any Apple
  Account in as the demo member; it removes Google from the reviewer's path
  and opens the demo tenant to anyone who has the app, so it would need its
  own decision.

## 5. Size of the work, and what needs Tega's yes

### Size, for option (a)

| Piece | What changes | How invasive |
| --- | --- | --- |
| iPhone sign-in | One screen, one model method, the JarvisKit sign-in types, two previews and two reference pictures removed, one new "no sign-in for the iPhone app" state. | Small. Mostly deletion. |
| Cookie session kind in JarvisKit | Removed once nothing signs in by cookie. | Small, but it touches the session store, so its tests are rewritten. |
| Deletion confirmations in the app | Two sections in `PhoneSettings.swift` and two client calls. | Medium. New confirm flow for Google. |
| Server: team deletion accepts an Apple proof | One request body and one route, using `proves()`. | Small. |
| Server: Google re-authentication proof | One new start route, one branch in the Google callback, one proof check on both deletion routes. | Medium. It is the only new server logic, it is on the sign-in path, and it needs canaries for a stale proof, a reused proof and another person's proof. |
| Server: `/api/app/login` refused from the public address, two messages reworded | One route and its tests. | Small. Removing the route outright is larger: three verify scripts get their device tokens from it. |
| Demo tenant | Manifest, seed (no PIN), a way to clear a PIN, `APP_STORE.md` and reviewer notes rewritten. | Small in code. The risk is in the live steps and in Google's behaviour. |
| Tenant manifests | `apple_signin` added to five files. | Small in the repository. Each is a live change when applied. |
| Tests | Six Swift test files, about eight Python verify scripts, fixtures and reference pictures. | Medium. `verify_demo_signin.py` and `DemoTenantSignInTests` invert. |

No new dependency. No schema migration in the code change itself. Option (c)
is several times this: every verify script and the fixture sandbox change,
and it needs a migration.

### Needs Tega's yes

Decisions:

1. Scope (a), with the existing `signin: google` for tenants that want no
   PIN on the web.
2. A fresh Apple or Google sign-in replaces the PIN on both deletions, and
   the server accepts a new kind of proof on those routes.
3. Refusing `POST /api/app/login` from the public address.
4. What happens with tenant zero: the app cannot sign in there after this
   until it runs the platform code.
5. The demo account: Workspace or consumer Gmail, and who holds its
   password.

Live changes (none made here):

1. Upgrading and re-applying the demo tenant: manifest, restart, the
   reviewer's sign-in address, clearing the reviewer's PIN, the front-door
   route.
2. `apple_signin` on tega, eddie, blake, martin, dev34 and the self-serve
   template, with restarts, and the `apple_identities` table that appears on
   first use.
3. Google Cloud Console: a redirect address if the front door is not used,
   the consent screen's user type and publishing status.
4. Apple developer account: the Sign in with Apple capability on the App ID,
   and a `.p8` key placed on the hosts.
5. Creating the demo Google account.
6. Any change to tenant zero.

## Sources

- App Review Guidelines 2.1, 4.8 and 5.1.1(v):
  <https://developer.apple.com/app-store/review/guidelines/>
- Google, OpenID Connect (`prompt`, `claims`, `auth_time`, `hd`):
  <https://developers.google.com/identity/openid-connect/openid-connect>
- Google, Manage App Audience (user type, Testing status, the exception for
  sign-in scopes):
  <https://support.google.com/cloud/answer/15549945>
