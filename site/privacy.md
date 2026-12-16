# Privacy policy

Last updated: 15 December 2026

This policy describes how Yamin handles information, including information received from Google APIs. Yamin is operated by 34 DEV, LLC. The service is the iPhone app and the web app at yamin.io.

Contact: support@yamin.io

## What this policy covers

Yamin is an AI team assistant for a real-estate team. People on the team sign in and, if they choose, connect their own Google account. An owner or admin can also connect the team's jarvis@ mailbox. Yamin uses those connections to answer questions, open tasks, add calendar events, send mail a person has approved, send a daily digest, and, when the team turns it on, sync a lead spreadsheet.

The same team's records are shown in the iPhone app and on the web. This policy covers both, and the public pages on yamin.io. It does not cover Google's own handling of Gmail, Calendar, Sheets, or Drive, or Apple's handling of an Apple Account.

## Google user data we access

A person grants access on Google's consent screen. Yamin requests only the scopes below. Sign-in and mailbox access are separate requests.

### Sign-in: OpenID (`openid`, `email`, `profile`)

**Data accessed.** The Google account's email address, whether Google has verified it, and the basic profile name.

**Used for.** Matching that address to a person who is already on the team. Sign-in does not grant mailbox, calendar, or file access. Nobody joins a team by signing in.

### Gmail: read and modify (`gmail.modify`)

Full scope: `https://www.googleapis.com/auth/gmail.modify`

**Data accessed.** Message and thread content, headers (From, To, Cc, Subject, Date, Message-ID), labels, and mailbox metadata in the connected Gmail account. This includes marking a message read.

**Used for.**

- Answering a question in Ask Yamin when the person asks about their own mail.
- Watching the team's jarvis@ inbox and opening a task from mail that arrives there.
- Marking a message the app has already handled, so the same item is not opened as a new task again.

### Gmail: send (`gmail.send`)

Full scope: `https://www.googleapis.com/auth/gmail.send`

**Data accessed.** The app can send email from the connected Gmail account. It uses the addressing and subject needed to send that message.

**Used for.**

- Sending email that Yamin drafted, only after a person on the team approves that draft. The approval and the send are recorded.
- Sending the daily digest of open tasks to the team.

### Calendar events (`calendar.events`)

Full scope: `https://www.googleapis.com/auth/calendar.events`

**Data accessed.** Event titles, times, locations, descriptions, attendees, and related event fields on calendars the connected account can read or write.

**Used for.**

- Answering a question in Ask Yamin when the person asks about their calendar.
- Adding an event when a task or a message is for a specific time.

### Google Sheets (`spreadsheets`) — only when lead-sheet sync is on

Full scope: `https://www.googleapis.com/auth/spreadsheets`

This scope is not requested for sign-in, for a person's own Gmail and Calendar connection, or for an owner connect while lead-sheet sync is off. It is requested when the team turns lead-sheet sync on (a lead sheet is configured for import, or sheet export is enabled).

**Data accessed.** Cell values and sheet structure in the Google Sheet the team connects for leads, including names, contact details, status, and follow-up dates in that sheet.

**Used for.** Reading leads into the app and writing the columns the app keeps (name, status, temperature, follow-up, next date, email, phone) back to that sheet.

### Drive file access (`drive.file`) — only when lead-sheet sync is on

Full scope: `https://www.googleapis.com/auth/drive.file`

Requested together with the Sheets scope, and only then.

**Data accessed.** Only Google Drive files the team creates with Yamin or opens with Yamin. This is not access to the team's entire Drive.

**Used for.** Opening and updating the lead spreadsheet. That file lives on Google Drive. This scope is how the app reaches that file without a full Drive grant.

## Limited Use

Yamin's use and transfer to any other app of information received from Google APIs will adhere to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements.

Google user data is not used to develop, improve, or train generalized AI or machine-learning models, by 34 DEV, LLC or by Anthropic.

Humans do not read Google user data, except:

- with the user's affirmative consent, for specific messages
- to investigate a security incident or abuse
- to comply with the law
- for internal operations, and then only on aggregated, anonymized data

We do not sell Google user data. We do not use it for advertising, and we do not use it to build advertising profiles. We do not share it with another tenant.

## How an answer is written

Ask Yamin and the background jobs (the inbox watcher, task drafting, lead follow-up) use Claude, a language model from Anthropic. The team's server sends Anthropic the parts of the conversation and of the team's records needed to answer, which can include text from Gmail or Calendar when that is what the request is about. The iPhone app asks before the first message is sent to the model. That choice can be changed in Settings.

Anthropic acts as a processor for that request. The Google user data in the request is not used to train generalized models, by us or by Anthropic.

## The app (web and iPhone)

A person uses Yamin only as a member of a team that already has the service. There is no public sign-up.

### Signing in

- **Continue with Google.** Identity only, as described above.
- **Continue with Apple** (iPhone). The app asks Apple for the email address only, not the name. The server receives Apple's identifier and, if the person shares it, their email. A verified email that matches exactly one team member signs that member in and links the Apple Account. An address hidden by Apple's private relay is not matched; that person links their Apple Account from Settings after signing in with Google. Where the server has a Sign in with Apple key, it keeps an encrypted token from Apple used only to tell Apple when the link ends.

Before a person deletes their account, or an owner deletes a team, the app asks them to sign in again, with Google or with Apple. That confirmation asks for the same identity information and nothing more. The server keeps a hash of the confirmation. It works once and expires after 5 minutes (`PROOF_SECONDS` is 300). The ticket that starts the confirmation expires after 2 minutes.

For each signed-in phone the server keeps the device's name, platform, when it was last used, and a hash of its refresh token, not the token itself. The phone's access token lasts 1 hour. A phone unused for 60 days has to sign in again.

The web session cookie lasts 12 hours.

### What people put into Yamin

- **Conversations.** Messages a person writes to Yamin and in team channels, and the replies. Channel messages are visible to that channel's members.
- **Photos and files** a person chooses to attach. The app reads only the items the person picks. Images attached to a message to Yamin are sent to the language model with that message. Documents are stored and can be downloaded, and are not sent to the model.
- **Leads.** Names, phone numbers, email addresses, status, follow-up dates, and notes the team enters or imports.
- **Tasks and approvals.** The team's task list (including high, medium, and low priority), the decisions people make on drafts, and a record of what Yamin did.
- **Voice notes** (web app). Audio is transcribed on the team's server and deleted before the response is returned, whether transcription succeeds or fails. It is not sent to an outside transcription service. The iPhone app does not record audio.

### iMessage (optional)

A person can install a small Mac app from Settings and pair it with a one-time code. The code expires after 10 minutes. The Mac app reads the Messages database on that Mac and sends recent messages to the team's server. It only reads; nothing sends a text. The message text is encrypted at rest with the same key as the Google tokens, kept for 30 days, and then deleted. It is used for that person only: to answer that person's questions, and, where the team has it switched on, to turn a commitment in a new text into a task or a calendar entry that waits for approval. Other team members cannot read those messages. Disconnecting the Mac in Settings revokes its access and deletes that person's synced messages.

### Website logins (optional)

A person can save a username and password for a website they want Yamin to use on their behalf. The password is encrypted on the team's server and typed into that site by the server's own browser. It is not given to the language model and is not shown again in the app.

### On the iPhone

The iPhone app keeps on the phone: the address of the team's server, whether the person agreed to send messages to the language model, the light or dark setting, and, in the iOS Keychain (this device only, not synced), the session that keeps the person signed in.

The iPhone app does not track people across apps or websites, shows no advertising, and contains no analytics or advertising software. It does not ask for location, contacts, the microphone, or the camera. It can add a photo from a conversation to the photo library when the person chooses Save Image.

## Other information we handle

The tenant also has application records that are not Google API payloads: the task list, approval decisions, lead records, and configuration such as whether lead-sheet sync is on. Those records are stored per tenant.

The public yamin.io pages do not require a Google sign-in. Ordinary web-server logs on those pages may include IP address, user agent, and the time of the request.

Model usage is stored as counts: the day, the model name, the purpose, token counts, and a cost. The text of the prompt is not stored in that table.

## Sharing

We share Google user data, and the other information described in this policy, only as follows.

- **Processors.** The hosting that runs the team's server, email delivery through the Gmail account the team connected, and Anthropic, each acting on our instructions to run Yamin for that tenant.
- **Google and Apple, for sign-in.** Signing in is handled by that company. We send Apple a request to revoke its token when a Sign in with Apple link ends.
- **The team's own staff.** People on the tenant can see tasks, leads, digests, approvals, and other records for their team. A person's synced texts are not visible to the rest of the team.
- **The law.** If we are required by law to disclose information, we disclose only what that demand covers.

We do not sell information. We do not share it for advertising.

## Retention and deletion

Gmail messages, calendar events, Sheets rows, and Drive files remain in the Google account. Yamin does not become the system of record for that data. Deleting data in Yamin does not empty the Google account.

**Google tokens.** The refresh token and access token, for the team's mailbox and for each person's own Google connection, are encrypted at rest before they are written. Encryption is Fernet (AES-128 in CBC mode with HMAC-SHA256), using the app's token key (`APP_GOOGLE_TOKEN_KEY`). The key is not stored in the database. The row is kept until someone disconnects that Google account, or until the account or the team is deleted. On disconnect the app revokes the token at Google (best effort) and then deletes the row. An access token carries Google's expiry, which is about one hour, and is refreshed; the refresh token stays until disconnect or deletion. An in-progress sign-in (the OAuth state) expires after 10 minutes and can be used once.

**Inbox log.** The watcher keeps a row per handled message: the Gmail message id, thread id, sender (up to 200 characters), subject (up to 300 characters), a status, and a short note (up to 500 characters). It does not store the message body. The application does not expire this log on a timer, and team deletion does not currently name this file. Email support@yamin.io to have that log removed. The tasks opened from mail are in the task database, which team deletion does remove.

**Tasks, leads, chat, and approvals.** Kept while the team uses the service. A person's own messages are removed when that person deletes their account. The team's tasks, leads, and messages are removed when an owner deletes the team.

**Synced iMessages.** Encrypted at rest, kept for 30 days, deleted sooner if the Mac is disconnected.

**Voice notes.** Deleted before the transcription response is returned. Not retained.

**Website passwords.** Encrypted at rest. Removed when the person deletes the login, deletes their account, or an owner deletes the team.

**Phone session.** The refresh token is stored only as a hash. The access token lasts 1 hour. A phone unused for 60 days must sign in again. Revoking the phone, deleting the account, or deleting the team removes it.

**Usage counts and operational counters.** Usage counts (tokens and cost, not prompt text) are removed when the team is deleted. Operational counters are kept for 180 days by default.

**What is not encrypted by the application.** The inbox log, tasks, leads, and chat messages are stored in the team's databases without a separate application encryption layer. Google tokens, synced iMessage text, saved website passwords, and the Sign in with Apple token are encrypted as described above.

## How to disconnect Google

- **Your own Gmail and Calendar.** In the iPhone app or on the web, open Settings, then Your Google account, choose Disconnect, then Confirm disconnect. The app revokes the token at Google and deletes its copy.
- **The team's jarvis@ mailbox.** An owner or an admin disconnects it. The same revocation and deletion apply to that stored token. If you do not see the control, email support@yamin.io.
- **At Google.** You can remove Yamin's access at any time at [Google Account permissions](https://myaccount.google.com/permissions). That stops Yamin from calling Google for that account even before the in-app copy is deleted.

## How to delete an account

In the iPhone app, open Settings.

- **Delete your account** (anyone who is not an owner). Permanently deletes that person's sign-in and the personal data stored for them: the Apple link, their own Google connection, saved website logins, synced texts, their private Ask conversation, and the channel and chat messages they wrote, including files attached to those messages. Leads, tasks, and other people's messages stay with the team. The app asks them to type a phrase and to sign in again. The deletion challenge expires after 10 minutes and works once. An owner does not get this control: they delete the team, or ownership is transferred first and then they can delete their account.
- **Delete this team** (owner only). Deletes what the team's server stores: accounts, leads, tasks, channels and messages, uploaded files, synced iMessages, saved website logins, and the server's copy of Google tokens, and refuses every sign-in afterwards. It does not delete the Gmail mailbox or anything else in the Google account. It does not delete backups, or text already sent to Anthropic. The app lists anything that could not be deleted.

To ask for a deletion another way, email support@yamin.io. We delete that tenant's application records when the tenant asks, or when the tenant ends service, except for records we must keep for a limited time to meet a legal obligation such as a billing dispute.

## Children

Yamin is for real-estate businesses and their staff. It is not directed at children under 13, and we do not knowingly collect information from them.

## Changes

If this policy changes, we will update the date at the top of this page. A material change that affects Google user data will be reflected here before we rely on a new use.

## Contact

34 DEV, LLC  
support@yamin.io
