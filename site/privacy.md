# Privacy policy: Yamin and Jarvis for Teams

Last updated: 28 November 2026

This policy describes how Yamin, the service operated at yamin.io, handles information, including information received from Google APIs. It is written for tenants, their staff, and Google API verification reviewers.

Contact: support@yamin.io

[Product description](index.md) · [Terms of service](terms.md)

## What this policy covers

Yamin is an AI admin assistant for a real estate team. A tenant connects their own Google account so the app can watch that team's Gmail and calendar, keep a shared task list, track leads, and send mail the tenant has allowed.

The team's staff use it through an app called Jarvis: a web app at the team's own address, and Jarvis for Teams, the iPhone app published on the App Store by 34 DEV, LLC. Both show the same team's records from the same server. [The Jarvis app](#the-jarvis-app-web-and-iphone) below says what they handle.

This policy covers that service, the Jarvis app, and the public pages on yamin.io. It does not cover Google's own handling of Gmail, Calendar, Sheets, or Drive, or Apple's handling of an Apple Account. Their policies apply to those products directly.

## Google user data we access

The tenant grants access by signing in with Google and accepting the OAuth consent screen. Yamin requests only the scopes below. Each scope is tied to a function described on the [product page](index.md).

### Gmail: read and modify (`gmail.modify`)

Full scope: `https://www.googleapis.com/auth/gmail.modify`

**Data accessed.** Message and thread content, headers such as From, To, Cc, Subject, Date, and Message-ID, labels, and mailbox metadata in the connected Gmail account.

**Used for.**

- Detecting important mail that has gone unanswered past the tenant's wait window, so the app can open a tracked task with a deadline.
- Reading ShowingSmart showing requests so a property-info reply can be composed and a calendar event prepared.
- Reading forwarded calendar invites so they can be parsed and placed on the calendar.
- Reading meeting transcripts that arrive by email so action items can become assigned tasks.
- Applying labels or otherwise marking a message the app has already handled, so the same item is not opened as a new task again.

### Gmail: send (`gmail.send`)

Full scope: `https://www.googleapis.com/auth/gmail.send`

**Data accessed.** The app can send email from the connected Gmail account. It reads enough addressing and subject information to send those messages.

**Used for.**

- Sending the daily task digest to the tenant's staff.
- Sending quiet-lead nudges to the tenant's staff.
- Sending a ShowingSmart property-info reply to the requesting agent, using property information the tenant prepared and approved in advance.

Showing-request replies use tenant-pre-approved content and send automatically on a matching request. Other client-facing mail is not sent until a staff member approves the draft. Sends and approval decisions are recorded.

### Calendar events (`calendar.events`)

Full scope: `https://www.googleapis.com/auth/calendar.events`

**Data accessed.** Event titles, times, locations, descriptions, attendee lists, and related event metadata on calendars the connected account can write.

**Used for.**

- Creating a calendar event for a ShowingSmart showing request.
- Placing a forwarded invite on the team's calendar.

### Google Sheets (`spreadsheets`)

Full scope: `https://www.googleapis.com/auth/spreadsheets`

**Data accessed.** Cell values and sheet structure in Google Sheets the tenant connects for lead tracking, including names, contact details, status, last-touch dates, and other columns in that sheet.

**Used for.** Lead tracking and quiet-lead nudges, so the app can see which leads have gone quiet and write status updates the tenant keeps in that sheet.

### Drive file access (`drive.file`)

Full scope: `https://www.googleapis.com/auth/drive.file`

**Data accessed.** Only Google Drive files the tenant creates with Yamin or opens with Yamin. This is not access to the tenant's entire Drive.

**Used for.** Opening and updating the lead spreadsheet the tenant connects. That file lives on Google Drive. This scope is how the app reaches that file without a full Drive grant.

## The Jarvis app (web and iPhone)

A person uses Jarvis only as a member of a team that already has the service. The app has no public sign-up. What it handles is stored on that team's server, apart from the few items listed under "On the iPhone".

### Signing in

- **Google.** The app asks Google for the person's identity only (OpenID: email address and basic profile). The email is matched to a team member. This sign-in grants no mailbox, calendar, or file access; those are the separate scopes described above, which an owner or admin connects.
- **Sign in with Apple** (iPhone). The app asks Apple for the email address only, not the name. The server receives Apple's identifier for the person and, if the person shares it, their email. A verified email that matches exactly one team member signs that member in and links the Apple Account to them. An address hidden by Apple's private relay is not matched; that person links their Apple Account from Settings after signing in with Google. The server keeps Apple's identifier, the email Apple gave, and, where the server has a Sign in with Apple key, an encrypted token from Apple that is used only to tell Apple when the link ends.

Before a person turns off their sign-in or an owner deletes a team, the app asks them to sign in again, with Google or with Apple, to confirm it is them. That sign-in asks for the same identity information and nothing more. The server keeps a hash of the confirmation, which works once and for five minutes.

For each signed-in phone the server keeps the device's name, platform, when it was last used, and a hash of its refresh token.

### What people put into Jarvis

- **Conversations.** Messages a person writes to Jarvis and in team channels, and the replies. Channel messages are visible to that channel's members.
- **Photos and files** a person chooses to attach. The app reads only the items the person picks. Images attached to a message to Jarvis are sent to the language model with that message. Documents are stored and can be downloaded, and are not sent to the model.
- **Leads.** The names, phone numbers, email addresses, status, follow-up dates, and notes that the team enters or imports about its own clients and prospects.
- **Tasks, approvals, and activity.** The team's task list, the decisions people make on drafts that wait for approval, and a record of what Jarvis did.
- **Voice notes** (web app). Audio is transcribed on the team's server and deleted as soon as it is transcribed. It is not sent to an outside transcription service. The iPhone app does not record audio.

### Language model

Jarvis writes its replies with Claude, a language model from Anthropic. A message sent to Jarvis goes to the team's server, which sends it to Anthropic together with the parts of the conversation and of the team's records needed to answer it. The iPhone app asks before the first message is sent and the answer can be changed in Settings. Background jobs the team has switched on (unanswered mail, showing requests, transcripts, lead follow-ups, new texts) use the same model in the same way.

### iMessage (optional)

A person can install a small Mac app from Settings and pair it with a one-time code. It reads the Messages database on that Mac and sends recent messages to the team's server. It only reads; nothing sends a text. Those messages are stored encrypted, kept for 30 days, and used by Jarvis for that person only: to answer that person's questions, and, where the team has it switched on, to turn a commitment in a new text into a task or a calendar entry that waits for approval, which sends that text and the recent messages around it to the language model. Other team members and our support staff cannot read them. Disconnecting the Mac in Settings revokes its access and deletes that person's synced messages.

### Website logins (optional)

A person can save a username and password for a website they want Jarvis to use on their behalf. They are stored encrypted on the team's server and typed into that site by the server's own browser. They are not given to the language model and are not shown again in the app.

### On the iPhone

The iPhone app keeps on the phone: the address of the team's server, whether the person agreed to send messages to the language model, the light or dark setting, and, in the iOS Keychain (this device only, not synced), the session that keeps the person signed in.

The iPhone app does not track people across apps or websites, shows no advertising, and contains no analytics or advertising software. It does not ask for location, contacts, the microphone, or the camera. It can add a photo from a conversation to the photo library when the person chooses Save Image.

## Other information we handle

The tenant also has application records that are not Google API payloads: the shared task list, deadlines, digest membership, approval decisions, and configuration. Configuration includes the wait window, connected inbox, digest recipients, and which sheet to use. Those records are stored per tenant.

During onboarding, which lasts about two weeks, and later for support, our staff work with the tenant on that configuration. Staff use tenant information only to provide the service.

The public yamin.io pages do not require a Google sign-in. Ordinary web-server logs on those pages may include IP address, user agent, and time of request.

## How Google user data is used and not used

Google user data is processed per tenant to provide the functions above. The app may send relevant message, transcript, or sheet text to a language-model provider (Anthropic) acting as a processor, solely so the app can classify mail, compose drafts for approval, extract event details, turn transcripts into tasks, and answer a staff member's question in Jarvis.

We do not sell Google user data. We do not share it with other tenants. We do not use it for advertising. We do not use it to build marketing profiles.

The app's use of information received from Google APIs adheres to the Google API Services User Data Policy, including the Limited Use requirements.

## Sharing

We share Google user data, and the other information described in this policy, only as follows.

- **Processors.** Hosting, email delivery through Gmail as the tenant connected it, and the language-model provider mentioned above (Anthropic), each acting on our instructions to run Yamin for that tenant.
- **Google and Apple, for sign-in.** Signing in with Google or Apple is handled by that company. We send Apple a request to revoke its token when a Sign in with Apple link ends.
- **The tenant's own staff.** People on the tenant can see tasks, digests, approvals, and other records for their team.
- **Legal demand.** If we are required by law to disclose information, we will disclose only what that demand covers.

We do not sell information. We do not share it for advertising.

## Retention and deletion

Gmail messages, calendar events, Sheets rows, and Drive files remain in the tenant's Google accounts. Yamin does not become the system of record for that data.

Tasks opened from unanswered mail, digest history, approval decisions, and lead-nudge state are kept in that tenant's isolated store while the tenant uses the service.

To stop Google API access, the tenant can disconnect Yamin under Google Account, Security, Third-party access. The app then cannot call Gmail, Calendar, Sheets, or Drive for that account.

A person can act inside the Jarvis app, in Settings:

- **Unlink Sign in with Apple.** Removes the link between the Apple Account and the team member and, where the server has a Sign in with Apple key, revokes Apple's token. The app says so if Apple could not be told; the person can then remove Jarvis under Settings, Apple Account, Sign in with Apple on the phone.
- **Delete your account** (anyone who is not an owner). Permanently deletes that person's sign-in and the personal data stored for them: the Apple link, their own Google connection, saved website logins, synced texts, their private Ask conversation, and the channel and chat messages they wrote, including files attached to those messages. Leads, tasks, and other people's messages stay with the team. The app asks them to type a phrase and to sign in again. An owner does not get this: they delete the team, or ownership is transferred first and then they can delete their account. Email support@yamin.io if a deletion request from an older version of the app is still pending.
- **Delete this team** (owner only). Deletes what the team's server stores: accounts, leads, tasks, channels and messages, uploaded files, synced iMessages, saved website logins, and the server's copy of Google tokens, and refuses every sign-in afterwards. It does not delete the Gmail mailbox or anything else in the team's Google account, backups, or text already sent to the language-model provider. The app lists anything that could not be deleted.

To delete tenant-side copies another way, or to ask about a deletion request, email support@yamin.io. We delete that tenant's application records when the tenant asks, or when the tenant ends service, except for records we must keep for a limited time to meet a legal obligation such as a billing dispute. Deleting application records does not empty the tenant's Gmail, Calendar, or Sheets. Those remain in the tenant's Google accounts.

## Children

Yamin is for real estate businesses. It is not directed at children under 13, and we do not knowingly collect information from them.

## Changes

If this policy changes, we will update the date at the top of this page. Material changes that affect Google user data will be reflected here before we rely on a new use.

## Contact

support@yamin.io
