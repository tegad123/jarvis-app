# Yamin

Yamin is an AI team assistant for real-estate teams, made by 34 DEV, LLC. It is an iPhone app and a web app. A team uses it to ask questions, turn email and texts into tasks, track leads, and approve email that Yamin drafts.

This page is the product description for people considering the service and for reviewers of our Google API access.

## What it does

**Ask Yamin.** A person chats with Yamin. When they ask, Yamin can read that person's own Gmail and Google Calendar to answer. It does not browse those accounts on its own in the background for chat.

**Tasks.** Yamin opens tasks from texts and email. Each task has a priority of high, medium, or low. People on the team can assign a task, archive it, or delete it.

**Calendar.** When a task or a message is for a specific time, Yamin can add it to the connected Google Calendar.

**Approvals.** Email that Yamin drafts is not sent until a person on the team approves it. The approval and the send are recorded.

**Leads.** The team tracks leads in the app: name, contact details, status, and follow-up. If the team turns on lead-sheet sync, Yamin can also read and update the Google Sheet the team uses for that list.

**Daily digest.** The team can receive a morning email of open tasks.

**The team's inbox.** Yamin watches the team's jarvis@ mailbox. Mail that arrives there can become a task. That mailbox is connected separately from any one person's Gmail.

## Continue with Google

**Continue with Google** is sign-in. It tells Yamin which person this is. Google is asked only for an identity: OpenID, the email address, and the basic profile (`openid`, `email`, `profile`). Sign-in does not read mail, calendar, or files.

**Connecting Gmail and Calendar** is a second step, after sign-in. In the app, open Settings, then Your Google account, and choose Connect. That grant is what lets Yamin read the person's mail, mark a message read, send mail the person has approved, and add events to their calendar. It can be disconnected later without deleting the account.

**The team's jarvis@ mailbox** is connected by an owner or an admin from the Inbox screen (Connect Yamin's mailbox, or Connect Jarvis's mailbox on the web). That connection is the one the inbox watcher and the daily digest use.

A person can sign in and use tasks and chat without connecting Google. Mail, calendar, and lead-sheet features work only after the relevant account is connected.

## Google data, and why

| Access | Why |
| --- | --- |
| Sign-in (`openid`, `email`, `profile`) | Match the Google account to a person on the team. No mailbox access. |
| Gmail read and modify (`gmail.modify`) | Read mail when someone asks, or when the team's inbox is watched, and mark a handled message read so it is not opened as a new task again. |
| Gmail send (`gmail.send`) | Send the daily digest, and send email a person has approved. |
| Calendar events (`calendar.events`) | Read events when someone asks, and add an event for a timed item. |
| Spreadsheets and one Drive file (`spreadsheets`, `drive.file`) | Only if lead-sheet sync is turned on. Read and update that lead sheet. Not the rest of Drive. |

The full list, with what is stored and for how long, is in the [privacy policy](privacy.md). Use of Yamin is governed by the [terms of service](terms.md). Questions go to [support](support.md).

Questions: support@yamin.io
