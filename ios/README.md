# Jarvis iPhone client

A native SwiftUI app for one tenant's existing Jarvis API. It draws the web
app's screens and copy natively, in the Warm Editorial layout: ivory surfaces,
serif titles, and a bottom pill dock. Accents are the midnight navy
sampled from the app icon (`#101C38`). It is not a web view.
The one thing the server gained for it is Sign in with Apple
(`app/apple_signin.py`); see Sign-in below.

## Layout

| Path | What it holds |
| --- | --- |
| `JarvisKit/` | The API client, models, wording and icon paths. Builds and tests on Linux. |
| `JarvisApp/JarvisApp/Theme/WarmEditorialTheme.swift` | Warm Editorial surfaces, the serif scale, the initials button, and the bottom dock. Accents are the brand blue. |
| `JarvisApp/JarvisApp/Theme/JarvisTheme.swift` | Space, radius, size, type steps and motion, plus the warm palette mapped onto the old `jm` names. |
| `JarvisApp/JarvisApp/Theme/IconView.swift` | Draws the web's own icon paths (`frontend/src/jm/shared/Icon.tsx`). |
| `JarvisApp/JarvisApp/Components/` | Jarvis Mono components (`frontend/src/jm/*`) in SwiftUI. |
| `JarvisApp/JarvisApp/Screens/` | One file per web screen. |
| `JarvisApp/JarvisApp/Platform/Platform.swift` | Everything that needs UIKit: fonts, the system sign-in sheet, Sign in with Apple, pickers, pasteboard. |
| `JarvisApp/Config/Signing.xcconfig` | The Apple team, the bundle id and the entitlements file. The one place they are set for the app. |
| `JarvisApp/Config/ShareExtension.xcconfig` | The same three values for the Share Extension (`com.34dev.jarvis.ShareExtension`). |
| `JarvisApp/Config/JarvisApp.entitlements` | Sign in with Apple, Push Notifications, and the App Group `group.com.34dev.jarvis`. |
| `JarvisApp/ShareExtension/` | The Share Extension: links, text, and photos from other apps, handed to Yamin through the App Group. |
| `JarvisApp/JarvisApp/PrivacyInfo.xcprivacy` | The privacy manifest: no tracking, UserDefaults (CA92.1), and the data the app sends to the team's server. |
| `JarvisApp/JarvisApp/Preview/Previews.swift` | A `#Preview` per reference screenshot, on the same invented rows, with times in America/Chicago whatever the Mac's zone. |
| `JarvisApp/JarvisApp/Preview/LaunchPreview.swift` | Debug builds only: `-JarvisPreview <nn>` opens the app on that preview. |
| `JarvisApp/JarvisApp/Fonts/` | Geist Regular, Medium and SemiBold (SIL Open Font License, `OFL.txt`), the web's typeface. |
| `JarvisApp/JarvisApp/Assets.xcassets` | `AccentColor` (logo navy `#101C38`) and `AppIcon`. |
| `reference/web/` | A stub server and a headless-Chrome capture of every web screen at phone size; `screens/` holds the pictures. |
| `reference/typecheck/` | A Linux type-check of the app's sources against a hand-written copy of the SwiftUI declarations they use, and tests of the app's layout arithmetic. |

The web app has no logo or favicon in this repo: its mark is the word
"Jarvis" in Geist SemiBold. The app icon is that wordmark's "J" in the web's
foreground white on its background black (#0A0A0A). It is a placeholder, not
a designed logo; see `APP_STORE.md`.

Getting this app through App Review (bundle id, team, privacy policy,
reviewer login, what a person still has to do) is in `APP_STORE.md`.

## Screen map

Each row is one thing a signed-in team member can see. Compare the SwiftUI
preview named in the last column against the web picture in
`reference/web/screens/`.

| Screen | Web source | SwiftUI source | Web picture | Preview |
| --- | --- | --- | --- | --- |
| Sign in | `frontend/src/screens/Login.tsx`, `jm/SignIn/SignIn.tsx` | `Screens/SignInScreen.swift` | `01-signin` | 01 |
| Ask home, and the initials menu (Members, Inbox, Activity, Settings) | `frontend/src/components/Shell.tsx`, `jm/Sidebar/Sidebar.tsx`, `jm/ConversationRow` | `Screens/ShellView.swift`, `Screens/ChatHome.swift` | `04-home`, `20-home-light`, `23-home-member` | 04, 20, 23 |
| Team channels | `jm/Sidebar/Sidebar.tsx`, `jm/ConversationRow` | `Screens/ChannelsScreen.swift` | none | 12b, 23b |
| New channel, rename channel | `jm/NewChannelSheet/NewChannelSheet.tsx` | `Screens/ShellView.swift` (`NewChannelSheet`) | `05-new-channel-sheet` | 05 |
| New category, rename, move a channel | `frontend/src/components/CategorySheet.tsx` | `Screens/ShellView.swift` (`CategorySheet`) | none | 05b |
| Ask Jarvis and channels | `frontend/src/screens/Ask.tsx`, `jm/MessageBubble`, `jm/Composer`, `jm/StepList`, `jm/SystemLine`, `jm/FileChip` | `Screens/ChatScreen.swift` | `06-ask-direct`, `06b-ask-direct-empty`, `07-channel`, `09-channel-empty`, `21-ask-direct-light` | 06, 06b, 07, 09, 21 |
| Channel members | `jm/MembersSheet/MembersSheet.tsx` | `Screens/ChatScreen.swift` (`MembersSheet`) | `08-channel-members-sheet` | 08 |
| Activity | `frontend/src/screens/Feed.tsx`, `jm/ActivityRow`, `jm/TodaySummary`, `jm/FilterChips` | `Screens/ActivityScreen.swift` | `10-activity` | 10 |
| Approvals | `frontend/src/screens/Approvals.tsx`, `jm/ApprovalCard` | `Screens/ApprovalsScreen.swift` | `11-approvals`, `11-approvals-full` | 11 |
| Inbox (initials menu, owner and admin) | `frontend/src/screens/Inbox.tsx` | `Screens/InboxScreen.swift` | `12-inbox` | 12 |
| Tasks | `frontend/src/screens/Tasks.tsx`, `jm/TaskRow` | `Screens/TasksScreen.swift` | `13-tasks`, `13-tasks-full`, `14-tasks-new` | 13, 14 |
| Leads | `frontend/src/screens/Leads.tsx`, `jm/LeadRow` | `Screens/LeadsScreen.swift` | `15-leads`, `16-leads-new`, `16-leads-new-full`, `22-leads-light` | 15, 16, 22 |
| One lead | `frontend/src/components/LeadSheet.tsx` | `Screens/LeadsScreen.swift` (`LeadSheet`) | `17-lead-sheet`, `17-lead-sheet-p2` | 17 |
| Settings: Google account, website logins, iMessage, team, channels | `frontend/src/screens/Settings.tsx`, `jm/SettingsSection`, `jm/PairingCode` | `Screens/SettingsScreen.swift` | `19-settings`, `19-settings-p2`…`p4`, `19-settings-full`, `22b-settings-light` | 19, 22b |
| Page header, empty, error and loading states | `frontend/src/components/Page.tsx`, `jm/EmptyState`, `jm/ErrorState` | `Components/Blocks.swift` | in every picture | "Empty: …", "Components" |

Calendar has no screen of its own on the web: Jarvis reads and books it from
chat, and the Google account it uses is connected in Settings. "Connected
sites" is Settings → Website logins.

Phone only, with no web twin:

| Screen | Why it exists | SwiftUI source | Preview |
| --- | --- | --- | --- |
| Connect | A browser has an address bar; a phone has to be told which Jarvis. | `Screens/RootView.swift` (`ConnectScreen`) | 00 |
| Before you send | The App Store wants a yes before a message goes to an AI service. | `Screens/ChatScreen.swift` (`ConsentSheet`) | 09b |
| Settings: Ask on this phone, Sign in with Apple, your sign-in, delete this team, this phone | The same consent, linking an Apple Account, in-app account closure, the privacy policy, and the saved address. | `Screens/PhoneSettings.swift` | 19 |

## What is not the same as the web

- **Operator access** and the operator's outbox are not here. The server never
  signs a phone in on the operator passphrase (`app/devices.py`), so the web
  picture `02-signin-operator` has no preview.
- **Voice notes, read-aloud and Jarvis's browser window** (the mic and speaker
  buttons, the take-over card) are not built, and nothing on the phone points
  at them: no button, no icon, no "coming soon"
  (`reference/typecheck/Tests/AppStoreReadinessTests.swift`).
- **Sign in with Apple** is on the phone and not on the web. The web has no
  App Store rule to meet.
- **Lead spreadsheet import** and the **Mac app download** stay on the web;
  the iMessage steps say so.
- **Connecting Google** (Settings, the Inbox, and the chat's "Connect your
  Google account") opens the tenant's own page in the browser, where the
  person signs in again. The connect flow is a browser redirect chain that
  ends on a web page.
- **Menus**: the web's hover and right-click menus are a long press; its
  selects are the system menu; its date input is a pill with a calendar under
  it; an attachment opens in Quick Look rather than a new tab.
- **Small drawing differences**: streamed words do not fade in one by one,
  and the mention list completes the @word at the end of the draft rather
  than at the caret.
- **Text selection in a bubble with an @mention.** The web's rounded chip
  needs the message set word by word (`WordFlow`), so in someone else's
  bubble that has a mention the text can't be selected across words. Its
  long-press menu has Copy. Other bubbles select as before.
- **Home on a phone shorter than the reference.** The web pictures are
  393 × 852. An iPhone 17 keeps 778pt between its safe areas, and the web's
  own layout at that height also leaves the last channel row below the fold.
  So that the row is on screen, below 852pt the home list drops the 12pt edge
  padding the safe areas already give, halves the 16pt gaps and drops the 4pt
  under a section heading (`HomeLayout`). Rows, type and icons do not change.
  On a 759pt or 763pt phone (iPhone 16, 16e) up to 5pt of the last row's
  bottom padding still runs off.
- **The session outlives the app**, which a browser tab's does too, but it
  is kept in the Keychain rather than a cookie jar. See Sign-in below.

## What a Mac with Xcode builds

Store uploads need Xcode 26 or later and the iOS 26 SDK (Apple, since 28 April 2026).
The project itself is an Xcode project with deployment target iOS 17.

```bash
cd ios/JarvisApp
xcodebuild -scheme JarvisApp -destination 'platform=iOS Simulator,name=iPhone 17' -configuration Debug build
```

Signing is automatic, as team `HN5S652G6D` (34 DEV, LLC), bundle id
`com.34dev.jarvis`. Both are set in `JarvisApp/Config/Signing.xcconfig` and
nowhere else; the project file does not repeat them. There is no certificate,
key or provisioning profile in this repo, and there must not be: Xcode makes
them for whoever is signed in to that team.

The previews in `Preview/Previews.swift` run without a server. A debug build
opens on any numbered one, to photograph the simulator next to the web
picture of the same number:

```bash
xcrun simctl launch booted com.34dev.jarvis -JarvisPreview 19
```

A name that is no preview shows a screen saying so. Release builds do not
have the argument.

The web pictures come from a stub of the API serving the same rows:

```bash
node ios/reference/web/server.mjs      # the web app and the stub API
node ios/reference/web/capture.mjs     # retake the web pictures
```

The stub has no Google or Apple sign-in for a phone (`/app/start`,
`/api/app/exchange`, `/api/app/apple`), so the app itself, pointed at it,
stops at the sign-in screen. The previews are how the app is seen on those
rows.

`capture.mjs` runs the stub and Chrome in America/Chicago, the zone the
previews use. The leads pictures show follow-up days counted from today, so
those six change with the date; the previews count the same days from the
same fixtures (`@@DAY:n@@` in `PreviewFixtures.swift`).

## What Linux checks

None of these is an Xcode or simulator build.

```bash
cd ios/JarvisKit && swift test         # the client, session store, wording, icons, fixtures
ios/reference/typecheck/check.sh       # the app's sources against the shim, then its logic tests
```

`check.sh` compiles every file under `JarvisApp/JarvisApp` against
`reference/typecheck/Shim`, a hand-written copy of the SwiftUI declarations
the app uses, once as a debug build and once as a release build. It catches
wrong names, labels and types. It cannot catch what the copy gets wrong
about SwiftUI, it does not see the UIKit half of `Platform.swift` or the
`UIColor` branch of the theme, and it draws nothing. It then runs
`reference/typecheck/Tests`: the arithmetic behind the home spacing, the
word-by-word message layout and the settings column, a check that each
`-JarvisPreview` case is its `#Preview`, and the App Store checks that can be
read from files (`AppStoreReadinessTests`): team and bundle id set once, no
signing material in the repo, the entitlement, the privacy manifest against
the required-reason APIs the code names, usage strings, version and build,
the export-compliance flag, the icon's size and missing alpha, that every
sign-in button is behind what the server offers, that a deletion is
confirmed with a fresh sign-in, and that no shipping source shows or sends
a PIN.

The UIKit half of `Platform.swift`, which includes the system sign-in
sheet (and the private one a deletion is confirmed in), the Sign in with
Apple sheet and Apple's button, has never been compiled here. It needs an
Xcode build.

Linux has no Keychain. `KeychainSessionStore` and its one test are inside
`#if canImport(Security)` and have only ever been compiled and run on a Mac;
everything else about keeping a session is tested here against
`MemorySessionStore`.

## Confirming a deletion

Both deletions below ask that whoever holds the phone signs in again at
that moment, with Google or with Apple (`app/reauth.py`). The session the
phone already has is not enough. Settings shows "Confirm with Google" when
the tenant has Google sign-in and "Confirm with Apple" when it has Sign in
with Apple; with neither it shows no button and says so
(`ConfirmChoices`, `ConfirmWording`).

Confirm with Google:

1. The phone posts `{"purpose": "account-deletion"}`,
   `{"purpose": "self-deletion"}`, or `{"purpose": "team-deletion"}` to
   `/api/account/confirm/google` and gets
   back a `start_url` that is good for two minutes.
2. It opens that page only when it is `/app/confirm` on the tenant's own
   origin: the same scheme, host and port, no name in front of the host
   (`GoogleConfirmation.startURL`). Anything else is refused before a sheet
   opens.
3. The page opens in a private sign-in sheet
   (`prefersEphemeralWebBrowserSession`), which holds no Google cookies, so
   the person signs in to Google from nothing.
4. The sheet comes back to `jarvis://auth` with a `proof` and the purpose it
   is for, or with `confirm_error` and the server's sentence
   (`GoogleConfirmation.read`). A proof for another purpose, or a sign-in
   `code`, confirms nothing. Closing the sheet shows nothing.
5. The phone sends the proof as `google_proof` with the deletion. The server
   takes a proof once, within five minutes.

Confirm with Apple runs the Sign in with Apple sheet against a fresh nonce
and sends `apple_identity_token` and `apple_nonce` with the deletion. The
Apple Account has to be the one linked to the person.

A confirmation the server turns away answers 401 with a sentence. On these
two requests a 401 is shown as that sentence and the phone stays signed in;
it is not retried, because a proof and a nonce work once. A 401 anywhere
else still signs the phone out.

## Delete the team

The owner, and only the owner, can `POST /api/account/tenant-deletion`.
It requires the owner's current session, a fresh sign-in by the owner (see
above), the phrase `delete <tenant slug>`, a one-time nonce, and the header
`X-Jarvis-Confirm: delete-tenant`. GET does not delete. A member or admin
receives 403. On the phone the confirm buttons stay off until the phrase is
typed and the nonce is in hand; the fresh sign-in comes first and the
deletion is sent only after it.

That removes the records this process stores: accounts, leads, tasks,
channels and messages, local files under the tenant home, and this app's
copy of Google tokens. It then refuses every sign-in. It does not delete
the Gmail mailbox, backups, host environment files, or prompts Anthropic
already has. If the Postgres role cannot delete the append-only audit log,
those rows stay and the response says so. The per-person request below is
unchanged and is not this action.

## Delete your own account

A member or an admin deletes their own account with
`POST /api/account/self-deletion`. It takes a fresh sign-in (see above), the
typed phrase `delete my account`, a one-time nonce from
`POST /api/account/self-deletion/challenge`, and the header
`X-Jarvis-Confirm: delete-my-account`. The account row goes, and so do the
Apple link, the personal Google token, the browser profile, synced
iMessages, the private Ask line, and every channel or chat message that
person wrote. Leads, tasks, and other people's messages stay. The response
lists what stayed.
An owner is refused: they delete the team, or ownership is transferred on
the host and then they use this route.

`POST /api/account/deletion-request` is unchanged. It still only turns a
sign-in off and writes a pending `deletion_requests` row. The phone does
not call it for the signed-in person.

Either way the Apple link is removed and, when the server has a Sign in
with Apple key, the token Apple issued is revoked. The response's `apple`
field says which of the two happened, and `confirmed_with` says whether
Google or Apple confirmed it.

## Privacy policy

`https://yamin.io/privacy`, written in `site/privacy.md`. The phone links to
it from the Connect screen, the sign-in screen and Settings → This phone
(`AppLinks.privacyPolicy` in JarvisKit). It opens in the browser. Publishing
a change to that page is a deploy of the yamin.io site, which this repo's
agents do not do.

## Sign-in

The sign-in screen has two buttons and nothing to type into: Continue with
Google and Continue with Apple. Each is drawn only when the tenant offers
it (`/api/auth/methods`), so a tenant with no Google client shows no Google
button. A tenant that offers neither shows no button and one sentence:
"This server has no sign-in for the iPhone app." (`SignInChoices`,
`SignInWording`). Google runs in the system sign-in sheet against the
tenant's own `/app/start` page and comes back with a one-time code that the
app trades for this phone's tokens (`app/devices.py`).

Sign in with Apple (guideline 4.8) is `app/apple_signin.py`. The phone asks
the server for a one-time nonce, hands Apple its SHA-256, and posts the
identity token, the raw nonce and the authorization code to `/api/app/apple`.
The server checks the token's signature against Apple's published keys, its
issuer, audience (`APP_APPLE_AUDIENCES`, the bundle id), expiry and nonce,
and then decides who it is:

1. an Apple Account already linked to a team member signs that member in;
2. otherwise a verified email that is the person's own (not Apple's private
   relay) and is exactly one enabled member's sign-in email links and signs
   in;
3. otherwise it is refused. Nobody joins a team by signing in.

A member whose Apple email is hidden or different links from a signed-in
session instead: Settings → Sign in with Apple. Unlinking is there too. The
app asks Apple for the email only, never the name. It is off unless the
tenant sets `APP_APPLE_AUDIENCES`; the manifest block is `apple_signin` in
`scripts/provision_tenant.py`. `docs/mobile/verify_apple_signin.py` runs all
of it against a stand-in Apple.

The session is kept in the Keychain: one `kSecClassGenericPassword` item
under the service `<bundle id>.session`, readable after the first unlock,
this device only, not synced. It holds the tenant host and the phone's
tokens. The client (`JarvisClient`, `SessionStore.swift`) writes it when
either changes, including each time the server rotates the tokens, and
restores it at launch, when the app asks `/api/session` before showing
anything. It is deleted on sign-out (also when the server can't be
reached), when the address changes, when the account or team is deleted,
and on any 401 other than a deletion confirmation the server turned away.
A saved record with no tokens in it, which is what a session kept as a web
cookie looks like to this build, is deleted at launch and the sign-in
screen shows. If the server can't be reached at launch the saved tokens
stay, and the shell opens on who those tokens name; a 401 is what signs
the phone out. Launch and a return to the front share one session check,
and overlapping token refreshes share one trade, so a spent refresh token
is never offered twice.

How long that lasts is the server's rule: a sign-in lasts as long as the
server keeps accepting the device's refresh token (`app/devices.py`).

A Keychain call that fails is not silent: the client counts it
(`sessionStoreFailures`), keeps the reason (`sessionStoreError`: the
operation and status, never a credential) and logs that line. The person
stays signed in for that run and signs in again next launch.
