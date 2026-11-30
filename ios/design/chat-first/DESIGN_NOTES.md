# Yamin iOS — chat-first redesign

Design reference for a SwiftUI (or other native) implementation. All measurements below are **logical CSS pixels** from the mockup source. Screenshots in `screens/` are **2×** (780×1688 PNG) of a 390×844 canvas.

Source: Tega's self-unpacking HTML board, "Yamin iOS: chat-first redesign". Unpacked markup and CSS are in `unpacked/`. These notes resolve every `{{mustache}}` placeholder to the preview data in each screen's `DCLogic.renderVals()`.

Default theme in every mockup is **light**. Dark tokens exist and Settings includes a Light/Dark toggle, but no dark screens are in the board.

---

## Device and chrome

| | |
|---|---|
| Canvas | 390×844 (iPhone 14/15/16 logical size) |
| Root | `box-sizing: border-box; overflow: hidden; display: flex; flex-direction: column` |
| Background | `var(--bg)` |
| Text color | `var(--fg)` |
| Font stack | `-apple-system, "SF Pro Text", Inter, system-ui, sans-serif` |
| Status bar | **Not drawn.** Top content is cleared with **54px** padding (`padding-top: 54px`). No time, signal, or battery. |
| Home indicator | **Not drawn.** Screens with a composer use **30px** bottom padding. Sign in uses **34px**. Other list screens have no extra bottom inset. |
| Tab bar | **None.** Navigation is a left menu drawer plus in-page links. This is a chat-first shell, not a five-tab bar. |

The PNGs are cropped from the board's phone iframes, which apply `border-radius: 44px` and sit on the board background `#f5f4ef`. The **app itself is a sharp 390×844 rectangle**; the rounded cream corners are presentation only. Do not implement a 44px clip in-app.

Board sheet (not in-app): page background `#f5f4ef`, text `#1f1e1d`, 14px/1.4 system UI, 48px page padding and 48px gap, labels 13px/500 `#6b6a68` with 12px margin under the title. Iframe shadow `0 1px 3px rgba(0,0,0,.12)`.

---

## Color tokens

Defined on `.light` / `.dark`. Use the CSS variables; hex values below are the resolved tokens.

| Token | Role | Light | Dark |
|---|---|---|---|
| `--bg` | Canvas | `#FFFFFF` | `#0A0A0A` |
| `--sf` | Surface / well (composer fill, cards, selected nav, chip track, timeline icon wells) | `#F4F4F4` | `#161616` |
| `--rs` | Raised fill (user bubbles, avatars, selected segment, mention chip) | `#E9E9E9` | `#222222` |
| `--bd` | Hairline border | `#E0E0E0` | `#2C2C2C` |
| `--fg` | Primary text / icons | `#0D0D0D` | `#F5F5F5` |
| `--f2` | Secondary text | `#5D5D5D` | `#A6A6A6` |
| `--f3` | Tertiary text, placeholders (`input::placeholder`) | `#6B6B6B` | `#8C8C8C` |
| `--ac` | Accent (pills, badges, primary buttons, unread dots, Yamin avatar) | `#1D4ED8` in the mockup; the app ships navy `#101C38` | `#2563EB` in the mockup; the app ships white |
| `--on` | Text/icons on accent | `#FFFFFF` | `#FFFFFF` in the mockup; the app uses navy `#101C38` on the white accent |
| `--ok` | Success (approved, linked, responded, done check) | `#15803D` | `#4ADE80` |
| `--wn` | Warning (due today, gone quiet, warm lead) | `#B45309` | `#FBBF24` |
| `--dg` | Danger (reject, overdue, delete account) | `#DC2626` | `#F87171` |

Drawer only:

| Token | Light | Dark |
|---|---|---|
| `--scrim` | `rgba(0,0,0,0.35)` | `rgba(0,0,0,0.60)` |

Leads only (temperature):

| Token | Light | Dark |
|---|---|---|
| `--hot` | `#DC2626` | `#F87171` |
| `--warm` | `#B45309` | `#FBBF24` |
| `--cold` | `#1D4ED8` in the mockup; the app uses navy `#101C38` | `#7AA7FF` in the mockup; the app uses slate `#C5D0E6` |

Reset CSS (all screens): `body{margin:0}`; links inherit color, no underline (except Sign in footer links, which set `text-decoration: underline`); buttons `font: inherit; color: inherit; background: none; border: 0; padding: 0`; inputs inherit font.

---

## Type scale

No heading classes — sizes are inline. Weights used: 400 (default), 500, 600, 700 (unread inbox sender only). Letter-spacing appears only on a few titles.

| Size | Weight | Line-height | Tracking | Use |
|---|---|---|---|---|
| 40 | 600 | 1.1 | −0.03em | Sign-in wordmark "Yamin" |
| 28 | 600 | 1.15 | −0.02em | Home greeting |
| 22 | 600 | — | — | Activity stat numbers (tabular-nums) |
| 20 | 600 | 1.3 | −0.01em | Activity summary sentence |
| 19 | 600 | — | — | Settings name; Settings avatar initials |
| 17 | 600 | 1.3 when wrapping | −0.01em on Home title "Yamin" only | Nav titles (Home, Approvals, Activity, Settings); approval card titles; lead names; sign-in body and buttons |
| 16 | 600 | 1.4 bubbles, 1.5 assistant, 1.45 channel | — | Drawer rows; section titles "Ask Yamin"; user/assistant message body; task titles (500); inbox sender; composer input (Home/Ask); sign-in is 17 |
| 16 | 500 | 1.35 | — | Task title |
| 16 | 400 | — | — | Drawer listing names when not emphasized; default body |
| 15 | 600 | — | — | Suggestion? No — suggestion rows are 15/400 `--f2`; card titles in draft cards; drawer profile name; approval draft body |
| 15 | 500 | — | — | Home suggestion rows (`--f2`); some meta |
| 15 | 400 | 1.45 | — | Channel body, approval draft, inbox subject, lead property, composer on Channel (15 not 16) |
| 14 | 600 | — | — | Selected segment labels; lead/activity selected chips; settings values |
| 14 | 500 | — | — | Status chips on Home; unselected segments; "Decided · 1"; inbox action line |
| 14 | 400 | 1.4 | — | Secondary copy (Approvals subtitle is 14 `--f2`; To/Subject values; settings email) |
| 13 | 600 | — | — | Badges, drawer section labels (`--f3`), "Review" button, lead status chips, "Gone quiet" / due labels, profile role in drawer |
| 13 | 400 | — | — | Timestamps, filed chips, activity meta, settings role, sign-in footers |
| 12 | 600 | — | — | Drawer section labels are 12/600 `--f3`; avatar initials OH/PS (12/600); "Today" date pill (12/500 `--f2`); nav subtitles (12 `--f2`); inbox account line |
| 10 | 600 | — | — | Task assignee initials in 22px circle |

Numeric timestamps and counts use `font-variant-numeric: tabular-nums` where noted (badges, inbox time, approval age, activity stats).

---

## Shared components

### Navigation bar

Most screens:

- Height is implicit: `padding: 54px 8px 0` (Channel adds `8px` bottom and a `1px solid var(--bd)` hairline).
- Horizontal layout: space-between, items centered.
- Side buttons are **44×44**, icon 22×22 (Ask Yamin sparkle on list screens is 20×20, fill currentColor).
- Left control: hamburger (menu) on Home, Ask, Approvals, Inbox, Leads, Tasks, Activity, Settings. Back chevron on Channel (`aria-label="Back"`, still links to the drawer in the mockup).
- Center: title. Single-line titles are 17px/600 (Home "Yamin" also `letter-spacing: -0.01em`). Two-line titles (Ask, Channel, Inbox, Leads, Tasks) use a column: 16px/600 title + 12px `--f2` subtitle.
- Right control: compose/new-chat pencil (Home, Ask, Drawer), sparkle "Ask Yamin" (Approvals, Inbox, Activity), plus "New lead/task" (Leads, Tasks), people "Members" (Channel), empty 44×44 spacer (Settings).

Hamburger path is **two lines**, the lower one shorter: `M4 8h16M4 16h10`.

### Composer (Home, Ask Yamin, Channel)

Container: `padding: 8px 12px 30px`.

Field:

- Fill `var(--sf)`, border `1px solid var(--bd)`, **radius 28px**, padding 5px, horizontal flex, items centered.
- Leading **44×44** plus button, icon 22, `aria-label="Add attachment"`.
- Input flex 1, height 44, no background/border, text `var(--fg)`, placeholder "Ask anything" (Home/Ask, 16px, `aria-label="Ask Yamin"`) or "Message 128 Alder Ave · @yamin to ask Yamin" (Channel, **15px**, ellipsis, `aria-label="Message"`).
- Trailing send: 44×44 hit target around a **36×36** circle, radius 18, fill `var(--ac)`, color `var(--on)`, **opacity 0.35** (disabled / empty composer). Icon is an up-arrow 18×18, stroke 2.2. No enabled (opacity 1) state is shown in the mockups.

Tasks uses a related but different CTA: a 56px-tall pill (`radius 28`, `sf` fill, `bd` border, 20px horizontal padding) labeled "Ask Yamin to add a task" in 16px `--f3`, with a 18px filled sparkle. It is a link, not a text field.

### Segmented control

Inbox (2 segments) and Tasks (3) share a track:

- Height 44, `box-sizing: border-box`, fill `var(--sf)`, radius 22, padding 4, CSS grid with equal columns.
- Selected: radius 18, fill `var(--rs)`, 14px/600, default `--fg`.
- Unselected: 14px/500 `--f2`.

Settings Light/Dark is the same track (2 columns). Selected background is `var(--rs)` via bound `lightBg` / `darkBg`; unselected is transparent. Both labels stay 14px/600 (weight does not change).

Leads and Activity use a **horizontal chip row** instead, not a segmented track:

- Row padding ~12px 16px, gap 8, `overflow: hidden` (trailing chips clip — "New" on Leads and "Skill" on Activity are partially cut off in the 390-wide mockup).
- Selected: height 36, padding 0 14, radius 18, fill `var(--ac)`, color `var(--on)`, 14px/600.
- Unselected: same height/padding/radius, fill `var(--sf)`, 14px/500, default `--fg`.

### Cards and lists

- Approval cards, lead cards, activity summary: fill `var(--sf)`, **radius 20**, padding 16px (leads 14×16).
- Draft-preview cards (in Ask and Channel): `1px solid var(--bd)`, **radius 16**, padding 12×14, horizontal flex, gap 12. Trailing "Review" is height 32, padding 0 12, radius 16, fill `--ac`, color `--on`, 13px/600.
- Settings groups and the Sign out group: fill `--sf`, radius 20, horizontal padding 16, no vertical padding (rows supply height).
- Home status chips: height 44, padding 0 14, radius 22, `1px solid var(--bd)`, 14px/500, gap 8. Leading unread dots are **7×7**, radius 4, fill `--ac`. "3 follow-ups" has no dot. At 390 width the three chips wrap the label onto two lines; this is how the mockup renders.
- Unread / mention badges: min-width 22, height 22, padding 0 7, radius 11, fill `--ac`, color `--on`, 12px/600, tabular-nums. The listing "128 Alder Ave" uses the same badge with the text `@1`.
- Unread dot (drawer listing, inbox): **8×8**, radius 4, fill `--ac`.
- Hairlines: `1px solid var(--bd)`.

### Avatars

| | Size | Radius | Fill | Type |
|---|---|---|---|---|
| Channel message | 32 | 16 | `--rs` | 12px/600 initials (OH, PS) |
| Yamin in Channel | 32 | 16 | `--ac` / `--on` | 16px filled sparkle |
| Drawer / task assignee | 36 / 22 | 18 / 11 | `--rs` | 13px/600 DW; 10px/600 on tasks |
| Settings profile | 56 | 28 | `--rs` | 19px/600 DW |

### Icons

Stroke icons: `fill="none"`, `stroke="currentColor"`, **stroke-width 1.8**, round cap and join, viewBox `0 0 24 24`, unless noted. Filled icons use `fill="currentColor"` and no stroke (sparkle mark, some small sparkles in actions).

The markup uses `sc-camel-view-box` (the design-component runtime rewrites this to `viewBox`).

| Name | Path `d` | Typical size | Notes |
|---|---|---|---|
| Sparkle (Yamin mark) | `M12 2c.6 5.2 4.8 9.4 10 10-5.2.6-9.4 4.8-10 10-.6-5.2-4.8-9.4-10-10 5.2-.6 9.4-4.8 10-10z` | 40 Home, 56 Sign in, 20 nav/drawer, 16 in-thread, 15/18 inline | Filled |
| Hamburger | `M4 8h16M4 16h10` | 22 | Two-line, lower shorter |
| Compose / new chat | `M12 20h9M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z` | 22 | Pencil |
| Plus | `M12 5v14M5 12h14` | 22 | Attachment, new lead/task |
| Send | `M12 19V5M5 12l7-7 7 7` | 18, stroke **2.2** | Up arrow |
| Mail | `M3 6h18v12H3zM3 7l9 6 9-6` | 18 / 16 | |
| Calendar | `M4 6h16v14H4zM4 10h16M8 3v4M16 3v4` | 18 / 16 | |
| Search | `M11 19a8 8 0 100-16 8 8 0 000 16zM21 21l-4-4` | 18 | |
| Approvals / check-circle | `M12 21a9 9 0 100-18 9 9 0 000 18zM8 12l3 3 5-6` | 20 drawer, 20 decided | |
| Inbox tray | `M3 13l3-8h12l3 8v6H3zM3 13h5l1 3h6l1-3h5` | 20 | |
| Tasks list | `M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01` | 20 | |
| Person (Leads) | `M12 12a4 4 0 100-8 4 4 0 000 8zM4 21a8 8 0 0116 0` | 20 | |
| Clock (Activity) | `M12 21a9 9 0 100-18 9 9 0 000 18zM12 7v5l3 2` | 20 / 16 | Also used as the "digest" skill icon |
| More | `M5 12h.01M12 12h.01M19 12h.01` | 20, stroke **2.6** | Drawer footer |
| Back | `M15 5l-7 7 7 7` | 22 | |
| Members | `M9 11a3 3 0 100-6 3 3 0 000 6zM3 20a6 6 0 0112 0M17 11a3 3 0 100-6M21 20a6 6 0 00-3-5` | 22 | |
| Copy | `M9 9h11v11H9zM5 15H4V4h11v1` | 17 | |
| Retry | `M20 12a8 8 0 11-2.3-5.7M20 4v5h-5` | 17 | |
| Chevron right | `M9 5l7 7-7 7` | 14, stroke 2 | |
| Chevron down | `M6 9l6 6 6-6` | 16, stroke 2 | |
| Arrow right | `M5 12h14M13 6l6 6-6 6` | 14, stroke 2 | Digest before/after |
| Folder | `M3 6h6l2 2h10v11H3z` | 14 | Filed chip |
| Filters | `M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4` | 20 | |
| Check | `M5 12l5 5L20 7` | 14, stroke 3 | Inside a done checkbox |
| Warning | `M12 4l9 16H3zM12 10v4M12 17h.01` | 16 | Activity "gone quiet" |

Hit targets are 44×44 for icon buttons. Smaller action rows (Copy / Try again) are 44×36. "Review" is 32px tall. Settings and drawer rows are 46 / 44 / 64 as noted per screen.

---

## Persona and sample data

All mockups share one team:

- **Dana Whitfield** (DW) — Owner, Whitfield Homes, `dana@whitfieldhomes.example`
- **Omar Haddad** (OH)
- **Priya Shah** (PS)
- Listings: **128 Alder Ave** ($585,000), **40 Marsh Lane** ($612,000)
- Buyer channel: **Okafor family**
- Team channel: **Team**
- Inspector: `inspections@harborhome.example`

---

## Screens

Screenshot files are 2× PNGs next to this document in `screens/`.

### 01 — Home · New chat

`screens/01-home-new-chat.png` — Empty / new-chat home. Chat is the primary surface.

**Visible text:** "Yamin" · "Good morning, Dana" · "Two things need you today." · "2 approvals" · "2 unread" · "3 follow-ups" · "Which emails need me today?" · "What's on my calendar this week?" · "Draft a follow-up to my newest lead" · placeholder "Ask anything"

**Layout (column):**

1. Nav: hamburger, title "Yamin" 17/600/−0.01em, compose pencil.
2. Flexible centered hero (`flex: 1`, gap 14, padding 0 24, text-align center):
   - Filled sparkle **40×40**.
   - `h1` "Good morning, Dana" 28/600/1.15/−0.02em, margin 0.
   - Subline 16/400 `--f2` / 1.4: "Two things need you today."
   - Chip row, gap 8, `margin-top: 6`. First two chips have a 7×7 `--ac` dot; the third does not. Links go to Approvals, Inbox, Leads.
3. Suggestion list, `padding: 0 12px 4px`. Each row is a link, min-height 48, padding 0 12, gap 12, 15px `--f2`, top hairline, 18px leading icon (mail, calendar, compose).
4. Composer as specified.

### 02 — Menu drawer

`screens/02-menu-drawer.png` — Left drawer over a scrim.

**Chrome:** Root fill is `--scrim`. A **326×844** panel (`width: 326px`) has `background: var(--bg)`, `border-right: 1px solid var(--bd)`, `padding: 58px 12px 0`, column flex. The remaining width is a tappable "Close menu" hit area (no visible close icon).

**Visible text (resolved):** Search placeholder · Ask Yamin · Approvals **2** · Inbox **2** · Tasks · Leads · Activity · Listings · 128 Alder Ave **@1** · 40 Marsh Lane (unread dot) · Buyers · Okafor family · Quiet · 4d · Channels · Team · 1d · DW · Dana Whitfield · Owner

**Pieces:**

- Search + compose row, gap 8. Search field is flex 1, height 44, radius 22, fill `--sf`, padding 0 14, gap 8, 18px search icon, 16px input, placeholder color `--f3`. Compose is a 44×44 pencil, not inside the field.
- Nav, `margin-top: 12`, column of 44px rows, padding 0 12, radius 12, gap 12, 16px text, 20px icons.
  - **Ask Yamin** is selected: fill `--sf`, 16px/**500**, filled sparkle.
  - Approvals, Inbox, Tasks, Leads, Activity are unselected, 16px/400, stroke icons. Approvals and Inbox show a 22px `--ac` count badge when `count > 0`. Tasks/Leads/Activity have count 0, so no badge.
- Channel lists, `margin-top: 14`, flex 1. Section labels: padding 8 12 4 (first) or 14 12 4 (later), 12px/600 `--f3`.
  - Listing rows: 44px, padding 0 12, radius 12, gap 10, **16px/600**, title ellipsizes. 128 Alder Ave has an `@1` badge (mention). 40 Marsh Lane has an 8px unread dot, `margin-right: 7`.
  - Buyer / generic channel rows use 16px `--f2` (not 600). Trailing meta is 13px `--f3` ("Quiet · 4d", "1d").
- Footer profile, height **64**, `margin-bottom: 26`, padding 0 8, top hairline, gap 12, links to Settings: 36px "DW" avatar, name 15/600, role 13 `--f2`, 20px more-icon (stroke 2.6).

### 03 — Ask Yamin

`screens/03-ask-yamin.png` — Private assistant thread.

**Nav subtitle:** "Your private assistant". Right control is new-chat pencil.

**Thread** (`flex: 1`, padding 16 16 0, gap 18):

1. User bubble, `align-self: flex-end`, max-width **280**, fill `--rs`, radius **22**, padding 11 16, 16px/1.4: "Which emails need me today?"
2. Assistant block, column, gap 10:
   - Process chip (button): "Read 14 emails · 3 steps", 14px `--f2`, min-height 32, gap 8, leading 16px filled sparkle, trailing 14px chevron (stroke 2).
   - Body 16/1.5. "Alder Ave inspection reply" and "Marsh counter-offer" are `strong` / 600. "The rest are filed. I drafted a reply to the inspector and left it in Approvals."
   - Draft card: 36×36 radius-10 `--sf` well with 18px mail icon; title "Reply to the inspector about Thursday" 15/600 ellipsis; subtitle "Draft · waiting for your approval" 13 `--f2`; "Review" pill.
   - Icon actions, `margin-left: -12`, color `--f3`: Copy and Try again, 44×36, icons 17.
3. Second user bubble: "Remind me to call the Okafors tomorrow at 9."
4. Plain assistant reply (no bubble, full width): "Done. It is on your list for tomorrow at 9:00 AM." 16/1.5.

Composer identical to Home.

Assistant messages are **not** in a bubble and have no Yamin avatar on this screen (unlike Channel).

### 04 — Channel

`screens/04-channel.png` — Deal channel "128 Alder Ave".

**Nav:** Back, title "128 Alder Ave" + "3 members", Members button. Bottom hairline. Padding 54 8 **8**.

**Thread** (padding 14 16 0, gap 18):

- Date pill, centered: "Today", 12/500 `--f2`, fill `--sf`, radius 12, padding 4 12.
- **Other member** (Omar Haddad): row gap 10. 32px initials avatar. Name 15/600 + time 12 `--f3` (9:07 AM), baseline aligned, gap 8. Body 16/1.45. Mention `@Dana` is a chip: fill `--rs`, radius 6, padding 1 6, weight 500. Two paragraphs: "@Dana the inspector can do Thursday at 10." / "Seller is fine with the lockbox."
- **Dana's outgoing** message is a bubble (same as Ask user bubble, max 280, `--rs`, radius 22, padding 11 16, 16/1.4). `@yamin` is 600, then "draft a reply confirming Thursday at 10." No avatar on outgoing bubbles.
- **Yamin** (not a bubble): 32px `--ac` avatar with 16px `--on` sparkle, name "Yamin" 15/600, time 9:12 AM. Body: "Drafted. It confirms Thursday at 10 and says the lockbox code goes out that morning." Then a draft card (no leading icon well, unlike Ask): title "Re: Inspection times for 128 Alder Ave" 15/600 ellipsis, "Draft · waiting for Dana" 13 `--f2`, "Review" pill.
- **Priya Shah** (PS), 9:20 AM: "I can meet the inspector there if you are tied up."

Composer: placeholder "Message 128 Alder Ave · @yamin to ask Yamin" at **15px** with ellipsis (it truncates in the mockup).

### 05 — Approvals

`screens/05-approvals.png` — Queue of things that need Dana's say-so.

**Nav:** Menu, "Approvals" 17/600, sparkle "Ask Yamin".

**Body** (padding 8 16 0, gap 12):

- Centered subtitle 14 `--f2`, `margin: 0 0 2px`: "Nothing goes out without your say-so".
- **Email card** (`--sf`, radius 20, padding 16, gap 12):
  - Meta row 13 `--f2`, gap 8: 16px mail icon, flex "email-triage", tabular "8m".
  - Title 17/600/1.3: "Reply to the inspector about Thursday".
  - 2-column grid, 64px label column, 14/1.4, row-gap 6. Labels "To" / "Subject" in `--f2`. Values ellipsize: `inspections@harborhome.example`, "Re: Inspection times for 128 Alder Ave".
  - Draft body in a `--bg` well, radius 12, padding 12 14, 15/1.45, `white-space: pre-line`:
    ```
    Thursday at 10 works for us. The lockbox code will be sent the morning of.

    Thanks,
    Dana
    ```
  - Two buttons, equal grid, gap 8, height 44, radius 22, 15/600. Reject: `1px solid var(--bd)`, color `--dg`. Approve: fill `--ac`, color `--on`.
- **Digest card**, same chrome:
  - Clock icon, skill "digest", "3h".
  - Title: "Move the morning digest to 8 AM".
  - Before/after row, 14px, gap 8, wrap: "5:00 AM, 3:00 PM" in `--f2` with `line-through`, 14px arrow, "8:00 AM, 3:00 PM" 600. Then the same Reject / Approve pair.
- Disclosure "Decided · 1", min-height 44, 14/500 `--f2`, trailing chevron down (16, stroke 2). Shown **collapsed** in the mockup, but the decided item below is visible anyway (see Ambiguities).
- Decided row: 20px `--ok` check-circle, title 15 ellipsis "Add the Marsh Lane walkthrough to your calendar", meta 13 `--f2` "Approved by Dana · 1d".

### 06 — Inbox

`screens/06-inbox.png` — Linked mailbox.

**Nav subtitle:** `dana@whitfieldhomes.example · 2 unread`. Sparkle on the right.

**Segments:** All (selected) / Unread, in the 44px track, padding 12 16 4.

**Rows** (padding 14 0, bottom hairline, gap 10):

- 8px-wide gutter. If unread, an 8×8 `--ac` dot with `padding-top: 7` alignment.
- Sender 16px, weight **700 if unread, 500 if read**, ellipsis. Time 13 `--f3`, tabular.
- Subject 15, one line ellipsis.
- Snippet 14/1.4 `--f2`, **2-line clamp** (`-webkit-line-clamp: 2`).
- If Yamin drafted: link "Drafted a reply…" / "Drafted a counter-offer…", 14/500, 15px filled sparkle, `margin-top: 4`, min-height 32, to Approvals.
- If filed: chip height 28, padding 0 10, radius 14, fill `--sf`, 13 `--f2`, 14px folder icon, `margin-top: 4`.

**Resolved mail (top to bottom):**

1. Harbor Home Inspections · 8m · unread · "Inspection times for 128 Alder Ave" · "We have Thursday at 10 or Friday at 2 open. Let us know which works and how we get in." · "Drafted a reply. It is waiting in Approvals."
2. Lena Brooks · 2h · unread · "Counter-offer on Marsh Lane" · "My clients can come up to 612 if the sellers cover the roof repair. Can you confirm by Friday?" · "Drafted a counter-offer. It is waiting in Approvals."
3. Title Desk · 5h · read · "Closing documents received" · "We have everything we need for 40 Marsh Lane. No action needed on your side." · filed "Filed under 40 Marsh Lane"
4. Okafor family · 1d · read · "Re: Three listings near the school" · "Thank you. We will look at these over the weekend and get back to you." · filed "Filed under Okafor family"

### 07 — Leads

`screens/07-leads.png`

**Nav subtitle:** "4 leads · 3 to follow up today". Right: plus, "New lead".

**Chips:** All (selected, `--ac`) · Today 3 · Needs touch · Hot · New. Row `overflow: hidden`; **New is clipped** on the right edge of the 390 canvas.

**Cards** (`--sf`, radius 20, padding 14 16, gap 6, list gap 10):

- Row: 9×9 temperature dot (radius 5, `aria-label` Hot/Warm/Cold), name 17/600 ellipsis, stage 13 `--f2`.
- Property line 15, ellipsis.
- Status chip: height 26, padding 0 10, radius 13, `1px solid var(--bd)`, 13/600, color from `--dg` / `--wn` / `--ok` / `--f2`. Meta 13 `--f2` ellipsis.

**Resolved leads:**

| Name | Temp / dot | Stage | Property | Status (tone) | Meta |
|---|---|---|---|---|---|
| Marcus Reyes | Hot / `--hot` | Touring | 128 Alder Ave · $585,000 | Overdue · due Nov 28 (`--dg`) | Texted 11/3 · Omar |
| Jill Tanaka | Warm / `--warm` | Contacted | 40 Marsh Lane · $612,000 | Follow up today (`--wn`) | Called 11/24 · Dana |
| Okafor family | Warm / `--warm` | Touring | Three listings near the school | Responded (`--ok`) | Emailed 11/26 · Dana |
| Sam Whitaker | Cold / `--cold` | New | Open house · 128 Alder Ave | No Response (`--f2`) | Texted 11/20 · Priya |

Footer hint, 13 `--f3`, centered: "Swipe a lead to log contact or archive". **No swipe affordance or trailing actions are drawn** — this is copy only.

### 08 — Tasks

`screens/08-tasks.png`

**Nav subtitle:** "3 open · 1 gone quiet". Right: plus, "New task".

**Toolbar:** 3-segment Open (selected) / Done / All, plus a 44×44, radius 22, `--sf` Filters button (20px slider icon).

**Rows** (list padding `0 16px 0 6px` — 6px left so the checkbox sits slightly inset):

- Horizontal flex, gap 2, padding 8 0.
- 44×44 toggle. Circle **24×24**, radius 12, `border: 2px solid var(--f3)` when open, fill transparent. When done: border and fill `--ok`, 14px check stroke 3 in `--on`. `aria-label` is "Mark done: {title}" or "Reopen: {title}". The mockup shows all four tasks **open** (Open filter), even though the fourth is due Friday and the subtitle says "3 open".
- Content column, padding 10 0 12, bottom hairline, gap 6.
  - Title 16/500/1.35. When done: color `--f2` and `line-through`.
  - Meta row, wrap, gap 8, 13 `--f2`: 22px initials avatar, first name, due date 13/600 in `--wn` (today), `--f2` (tomorrow / Friday), or `--dg` (yesterday). Optional "Gone quiet" 13/600 `--wn`.
  - Optional "Draft is in Approvals." link, 14/500, 15px sparkle, min-height 32.

**Resolved tasks:**

1. Send the inspection reply for 128 Alder Ave — DW Dana — Due today (`--wn`) — "Draft is in Approvals."
2. Call the Okafors about the three listings — DW Dana — Due tomorrow (`--f2`)
3. Get roof repair quotes for 40 Marsh Lane — OH Omar — Due yesterday (`--dg`) — **Gone quiet**
4. Upload the open house sign-in sheet — PS Priya — Due Friday (`--f2`)

Bottom CTA: "Ask Yamin to add a task" (see Composer).

### 09 — Activity

`screens/09-activity.png`

**Nav:** "Activity" 17/600, sparkle.

**Today card** (`--sf`, radius 20, padding 16, gap 12, in padding 12 16 0):

- "Today" 13/600 `--f2`.
- "Yamin handled 9 things. 2 are waiting on you." 20/600/1.3/−0.01em.
- 3-column stats: 22/600 tabular numbers (14, 2, 3) + 13 `--f2` labels "emails read", "drafts made", "tasks created".

**Chips:** All (selected) · Needs you · Email · Tasks · Skill. "Skill" clips at the right edge.

**Timeline** (padding 8 16 0). Each row is a 30×30 `--sf` icon well (radius 15) with a 16px stroke icon in `r.tone`, a 1px `--bd` vertical rule under the well, then text 15/1.4 and meta 13 `--f2`. Content padding 4 0 16, gap 3, row gap 12.

**Resolved rows:**

| Icon / tone | Text | Meta |
|---|---|---|
| Check-circle / `--fg` | Asked you to approve a reply to the inspector | Approval requested · email-triage · 8m |
| Mail / `--f2` | Filed the title company email under 40 Marsh Lane | Email filed · email-triage · 5h |
| List / `--ok` | Created a task: Call the Okafors about the three listings | Task created · reminders · 6h |
| Warning / `--wn` | Roof repair quotes for 40 Marsh Lane have gone quiet | Going quiet · tasks · 7h |
| Check-circle / `--ok` | Sent the morning digest | Done · digest · 5:00 AM |
| Calendar / `--f2` | Added the Marsh Lane walkthrough to your calendar | Done · calendar · Yesterday |

The last row still draws a stem under its icon (the rule is `flex: 1` in the icon column), so the line continues to the bottom of the row, not the bottom of the screen.

### 10 — Settings

`screens/10-settings.png`

**Nav:** Menu, "Settings" 17/600, empty 44×44 spacer on the right (keeps the title centered).

**Profile:** gap 14, padding 4 4 8. 56px "DW" avatar, name 19/600, email 14 `--f2` ellipsis, "Owner · Whitfield Homes" 13 `--f2`.

**Theme segment:** Light (selected, `--rs` fill) / Dark.

**Grouped rows:** each group is `--sf`, radius 20, padding 0 16. Rows are **46px** tall, 16px left-aligned text, gap 10, hairline on all but the first row (`border-top: none` vs `1px solid var(--bd)`). Trailing value 14px (default `--f2`, or `--ok` for "Linked"), then 14px `--f3` chevron.

**Resolved groups:**

1. Google — Linked (`--ok`) · Mac Messages — Not linked · Website logins — 2
2. Team — 3 members · Channels — Only when someone types @yamin
3. Sign in with Apple — Linked (`--ok`) · Ask Yamin on this phone — On · Use a different address · Privacy policy

**Ambiguity (visible in the PNG):** the Channels label plus the long value do not fit. The label ellipsizes to **"Chan…"** and the value stays on one line. A native implementation should wrap, use a subtitle, or shorten the copy rather than clip the section name.

**Account group** (same card chrome, no chevrons): "Sign out" 16 `--fg`; "Delete your account" 16 `--dg`, top hairline.

### 11 — Sign in

`screens/11-sign-in.png`

Root padding **54 24 34**, column.

**Hero** (flex 1, centered, gap 18, text-align center): 56px filled sparkle (`aria-label="Yamin"`), `h1` "Yamin" 40/600/1.1/−0.03em, tagline max-width 280, 17/1.45 `--f2`: "The AI admin for your real-estate team. It drafts, you approve."

**Actions**, gap 10:

- "Continue with Apple" — height 52, radius 26, fill `--ac`, color `--on`, 17/600.
- "Continue with Google" — height 52, radius 26, `1px solid var(--bd)`, fill `--sf`, 17/600, default `--fg`.
- Helper 13 `--f2`, centered, `margin: 6 0 0`: "You'll choose which Google account to use."
- Footer row, centered, gap 4, 13 `--f2`: "Use a different address" and "Privacy policy" as underlined links (`min-height: 44`, padding 0 8), separated by a middot `·`.

There is no "Continue with email" primary field. Apple and Google are the only buttons. This screen does not include `--ok` / `--wn` / `--dg` tokens (they are omitted from its CSS).

---

## Interaction notes for implementation

- Default theme is light (`props.light ?? true`). Settings can flip Light/Dark; it updates `theme` on the root class.
- Tasks checkboxes are the only other interactive state in the mock logic (`done` map). Approvals Reject/Approve, filters, and mail Unread are not wired to change the preview.
- In-mock links use Design Component names (`Drawer.dc.html`, `Ask.dc.html`, `Main.dc.html`, `Channel.dc.html`, `Approvals.dc.html`, `Settings.dc.html`). Treat these as navigation intents, not URLs.
- `@yamin` in a channel message is how a member asks the assistant in-thread. The Channel placeholder says so explicitly.
- Ask Yamin is described as "Your private assistant" (not a team channel).
- Nothing in Approvals "goes out without your say-so."
- Composer send is visually disabled (0.35 opacity) in every mockup.

---

## Ambiguities and gaps

1. **No status bar or home indicator** is drawn. Use the 54 / 30 (or 34) paddings as safe-area stand-ins. Do not invent a time/battery bar from these mockups.
2. **No tab bar.** Earlier product UI had five tabs; this redesign is chat-first with a left drawer. Do not add a tab bar unless a later spec says so.
3. **Screenshot corners** are the board's 44px phone mask on `#f5f4ef`, not an in-app clip.
4. **Fonts:** Mockups load Inter 400/500/600/700 (Google Fonts v20; the latin slice was originally bundled as a woff2 and has been pointed at the public latin URL in `unpacked/`). The stack puts `-apple-system` / `"SF Pro Text"` first, so a real iPhone will render SF Pro. Match SF Pro Text / SF Pro Display, not Inter, on device.
5. **Home chips wrap** ("2 approvals", "2 unread", "3 follow-ups" become two-line labels) at 390 width. That is what the CSS produces. Consider a slightly tighter pad, a wrapping chip group, or shorter copy if this looks wrong in SwiftUI.
6. **Leads and Activity chip rows clip** ("New", "Skill") because the row is `overflow: hidden` with no scroll. A horizontal scroll view is the obvious native fix; it is not specified.
7. **Settings "Channels"** label truncates to "Chan…". Fix typography/layout rather than copying the clip.
8. **Approvals "Decided · 1"** is a disclosure with a down chevron, but the decided row is visible beneath it with no hide/show behavior in the preview.
9. **Tasks subtitle "3 open · 1 gone quiet"** while four open tasks are listed (including the Friday one). The "Open" filter is selected and does not hide any row. Unclear whether "open" excludes something, or the subtitle is stale.
10. **Swipe on Leads** is mentioned in helper copy only. No action labels, thresholds, or icons are specified.
11. **Dark mode** tokens and a toggle exist; there are no dark mockups to pixel-match. Use the dark token table. Drawer scrim and lead temperature colors differ by theme.
12. **Send enabled state**, attachment sheet, New lead/task flows, Members, Filters, search, and Reject/Approve confirmation are not in the board.
13. **Outgoing vs incoming:** Dana's messages are right-aligned `--rs` bubbles with no avatar. Teammates are left-aligned with initials avatars. Yamin is left-aligned with a blue sparkle avatar in Channel, but unbubbled and un-avatar'd in Ask Yamin.
14. **"@1" badge** on 128 Alder Ave is a mention count, not a numeric unread count (unread otherwise uses a bare 8px dot).
15. Channel composer is 15px; Home/Ask composer is 16px.
16. Unread inbox senders are weight **700**; nothing else in the kit uses 700 except that state.
17. Dates in the sample data are late November (Nov 28 overdue, 11/3, 11/24, 11/26, 11/20) — treat as fixture text, not "today."

---

## File map

```
ios/design/chat-first/
  DESIGN_NOTES.md          this file
  screens/                 11 PNGs, 780×1688 (2×)
    01-home-new-chat.png
    02-menu-drawer.png
    03-ask-yamin.png
    04-channel.png
    05-approvals.png
    06-inbox.png
    07-leads.png
    08-tasks.png
    09-activity.png
    10-settings.png
    11-sign-in.png
  unpacked/
    index.html             board that iframes the screens
    css/board.css          board sheet styles
    css/tokens.css         shared light/dark tokens
    css/01-…11-*.css       per-screen CSS (Inter @font-face + tokens)
    screens/01-…11-*.html  per-screen markup (inline styles + x-dc data)
```

Unpacked HTML still contains `<sc-for>` / `<sc-if>` and `{{placeholders}}`. The resolved preview data lives in the trailing `class Component extends DCLogic { renderVals() { … } }` script on each page. JS runtimes were unpacked locally but are not part of this reference commit; you do not need them to implement native UI.
