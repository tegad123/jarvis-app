/**
 * Shapes returned by the Jarvis app backend.
 *
 * Hand-written on purpose: the FastAPI app is constructed with
 * `openapi_url=None`, so there is no schema to generate from. These types were
 * read off the actual responses and off app/feed.py + app/health.py. If the
 * backend changes shape, this file is the one place to update.
 */

/** One activity-feed event, as written by _shared/notify.build_event(). */
export interface FeedEvent {
  /** UTC ISO-8601 with a +00:00 offset and microseconds — NOT a 'Z' suffix. */
  ts: string
  tenant: string
  /** Skill directory name, or 'unknown' when not inferable. */
  skill: string
  /** Logical destination ('ops' | 'tasks' | 'emails' | ...), never a channel id. */
  destination: string
  /** Open-ended string, NOT an enum. See lib/kinds.ts for the semantic map. */
  kind: string
  /** Legacy free text. Present on every event; the ONLY field old events have. */
  message: string
  /** One plain sentence for the tenant. Absent on pre-2026-08-17 events. */
  headline?: string
  /** Technical specifics, shown on tap-to-expand. */
  detail?: string
  /** Display name only — never an address. */
  person?: string
  subject?: string
  attachments: FeedAttachment[]
}

/**
 * Attachments are heterogeneous and keyed loosely by `type`; the writer imposes
 * no schema, so everything past `type` is optional and unknown-typed.
 */
export interface FeedAttachment {
  type?: string
  [key: string]: unknown
}

export interface FeedResponse {
  events: FeedEvent[]
  count: number
  total: number
  order: 'newest_first'
  feed_path: string
}

/**
 * Today's counts, computed server-side over the WHOLE feed.
 *
 * The hero used to derive this from the 50-event page it rendered, which stopped
 * being "today" the moment the feed grew past 50. Counts are keyed by RAW kind;
 * lib/kinds.ts still owns the kind -> word and kind -> "needs you" mappings.
 */
export interface FeedSummary {
  /** The local date the counts cover, in `timezone`. */
  date: string
  /** The zone actually used — echoes the request, or 'UTC' if it was invalid. */
  timezone: string
  total: number
  counts: Record<string, number>
  /** Every event in the feed, all dates. Useful for "is the feed empty at all". */
  feed_total: number
  generated_at: string
}

export interface SessionResponse {
  ok: boolean
  authenticated: boolean
  issued_at: number
  /** Added in build step 2, sourced from the identity registry owner.
   *  Absent when the registry is unreadable — render "Hi there" then. */
  display_name?: string
  /** Who is signed in. Null on a break-glass operator session. */
  person_key?: string | null
  role?: Role
  /** This person's switches from Settings → Team. The API enforces each one. */
  features?: Partial<Record<Feature, boolean>>
}

export type Feature = 'ask' | 'leads' | 'tasks' | 'send' | 'browser' | 'imessage'

export interface TeamPerson {
  person_key: string
  name: string
  full_name: string
  title: string
  role: 'owner' | 'admin' | 'member'
  email: string | null
  disabled: boolean
  invited: boolean
  has_account: boolean
  last_login: string | null
  features: Record<Feature, boolean>
}

export interface TeamResponse {
  people: TeamPerson[]
  features: Feature[]
  feature_labels: Record<Feature, string>
  can_invite_admins: boolean
  invites_ready: boolean
  member_access?: MemberAccess
}

/** Settings → Team, one switch for the whole team (app/member_access.py). */
export interface MemberAccess {
  members_can_use_email_calendar: boolean
  supported: boolean
  updated_by: string | null
  updated_at: string | null
}

export interface Category {
  category_id: string
  name: string
  position: number
}

/** What a session may do. 'operator' is the shared break-glass passphrase:
 *  it reaches every channel's STRUCTURE and none of its message content. */
export type Role = 'owner' | 'admin' | 'member' | 'operator'

/** GET /api/google/connection: the signed-in person's own Google. Exactly these
 *  keys — never token/refresh/cipher. */
export type GoogleConnectionStatusName = 'connected' | 'needs_reauth' | 'disconnected'

/** One message in Jarvis's own inbox. A log line, not the full letter. */
export interface InboxMessage {
  id: string
  from: string
  subject: string
  date: string
  unread: boolean
  snippet: string
  /** What Jarvis did with it, once the watcher has handled it. */
  handling?: string
}

export interface InboxResponse {
  status: 'connected' | 'disconnected' | 'needs_reauth' | 'unavailable'
  mailbox: string | null
  unread: number
  messages: InboxMessage[]
  notice: string | null
}

export interface GoogleConnectionStatus {
  status: GoogleConnectionStatusName
  google_email: string | null
  connected_at: string | null
  refreshed_at: string | null
  /** Owner/admin only: the tenant's assistant mailbox, used by background jobs. */
  assistant?: Omit<GoogleConnectionStatus, 'assistant'>
}

export interface LoginResponse {
  ok: boolean
  /** Null for a break-glass operator session. */
  person_key?: string | null
  role?: Role
  session: { iat: number }
  expires_in: number
}

/** /api/health check bodies genuinely vary by branch; only these two are certain. */
export interface HealthCheck {
  status: 'ok' | 'degraded' | 'fail' | 'unknown'
  latency_ms: number
  [key: string]: unknown
}

export interface HealthResponse {
  status: 'ok' | 'degraded' | 'fail' | 'unknown'
  checked_at: string
  checks: Record<string, HealthCheck>
}

/* ---------------------------------------------------------------------------
 * Conversation types — structured with thread_id from day one so the Ask tab
 * can become multi-channel without a data migration.
 *
 * NOTHING implements these yet. The backend exposes no conversation endpoint
 * (spec screen 2 is a later build step). They are declared here so that when
 * /api/chat lands, the client already speaks in threads rather than in a flat
 * message list that would have to be reshaped.
 * ------------------------------------------------------------------------- */

/**
 * A conversation. Implemented in Phase A — this replaces the speculative
 * placeholder shape declared in step 2, and now mirrors app/threads.py exactly.
 */
export interface Thread {
  thread_id: string
  name: string
  /** 'jarvis' channels show the spark mark; 'user' channels do not. */
  created_by: 'user' | 'jarvis'
  created_at: string
  last_message_at: string | null
  archived: boolean
  /** This person's own direct line: unrenamable, unarchivable, unshareable.
   *  Every signed-in person has exactly one; the UI pins it by THIS FLAG and
   *  never by a hardcoded thread id. */
  is_direct: boolean
  /** Last message snippet, supplied by GET /api/threads for the list rows. */
  preview?: string | null
  preview_role?: 'user' | 'assistant' | null
  /** Count chips for the row's badge line ("2 UPDATES"). NO PRODUCER YET —
   *  the backend never sets this, so the badge row collapses in production.
   *  Declared so the design exists and a future unread-counter has a target. */
  badges?: string[]
  /** Something arrived since this person last read the thread, not written
   *  by them (threads.thread_reads). Only threads they are part of count. */
  unread?: boolean
  unread_count?: number
  /** Unread messages that @mention this person by name. */
  mentions?: number
  /** Who wrote the preview line: the viewer themself, or someone by name. */
  preview_mine?: boolean
  preview_author_name?: string | null
  /** Person keys in this channel, from GET /api/threads. Empty for direct
   *  lines — a direct line is not a one-member channel (app/threads.py). */
  members?: string[]
  /** The sidebar section this channel sits in; null is ungrouped. */
  category_id?: string | null
}

export interface ThreadsResponse {
  threads: Thread[]
  count: number
  counts: { active: number; archived: number; channels: number; messages: number }
  /** False for a break-glass operator session: rows and membership are listed,
   *  message content is not. The API enforces this; the UI reflects it. */
  bodies_visible?: boolean
  /** Sidebar sections, in order. Membership still decides which channels show. */
  categories?: Category[]
  /** Settings → Channels: when Jarvis answers in a channel. */
  jarvis_replies?: JarvisReplies
  /** Every name an @ calls the assistant by; ['yamin'] when the tenant answers to Yamin only. */
  call_names?: string[]
}

/** 'mention': only a message that says @yamin (the older names count unless the tenant is Yamin-only); 'every': every message. */
export type JarvisReplies = 'mention' | 'every'

export interface ChannelSettings {
  jarvis_replies: JarvisReplies
  updated_by: string | null
  updated_at: string | null
  can_change: boolean
}

export interface ThreadMember {
  person_key: string
  added_by: string | null
  added_at: string
}

export interface Message {
  thread_id: string
  message_id: string
  role: 'user' | 'assistant'
  body: string
  created_at: string
}

/* --------------------------------------------------------------------------
 * Chat — implemented as of build step 3.
 * ------------------------------------------------------------------------ */

/** The legacy direct-line id — now just the OWNER's line, kept because its
 *  messages point at it. Every person has their own; the UI finds it by
 *  `is_direct` on the thread list and never assumes this id. */
export const DIRECT_THREAD = 'direct'

/** As stored by the backend's in-memory history and replayed by /api/chat/history. */
export interface ChatMessage {
  /** The stored row's id; absent until the server has saved it. */
  id?: number
  /** This screen's own handle for a message it is still sending or streaming. */
  localId?: string
  thread_id: string
  role: 'user' | 'assistant'
  content: string
  /** Who wrote a 'user' message. Null on Jarvis's replies and on messages
   *  saved before authors were recorded (never guessed). */
  author?: string | null
  author_name?: string | null
  /** Unix seconds from the server; absent on messages created optimistically. */
  ts?: number
  /** True when the turn ended before the model finished. */
  partial?: boolean
  attachments?: Attachment[]
  /** The app's own controls saved under this reply, already re-checked by the server. */
  actions?: SavedChatAction[]
}

export interface SavedChatAction {
  action: string
  label: string
  /** action 'mls': the search whose results card sits under the reply. */
  run_id?: number
  /** action 'email': the held email drawn under the reply with Send and Edit. */
  approval_id?: string
}

/** GET /api/approvals/{id}/email: the email Yamin wrote, as the approval holds it now. */
export interface ApprovalEmail {
  approval_id: string
  status: 'pending' | 'approved' | 'rejected' | 'expired'
  /** Send and Save name this; an edit since makes them 409. */
  rev: number
  to: string
  cc: string
  subject: string
  body: string
  /** It answers an email and stays in that thread. */
  reply: boolean
  can_send: boolean
  can_edit: boolean
  waiting_for_owner: boolean
  sent?: boolean
  outcome?: string
}

/** One MLS listing as the server read it from the person's own Matrix session. */
export interface MlsListing {
  address: string
  status: 'active' | 'pending' | 'sold' | null
  list_price: number | null
  sold_price: number | null
  list_date: string | null
  pending_date: string | null
  sold_date: string | null
  beds: number | null
  baths: number | null
  sqft: number | null
  year_built: number | null
  property_type: string | null
  area: string | null
  zip_code: string | null
  days_on_market: number | null
  mls_number: string | null
  distance_miles: number | null
  price_per_sqft: number | null
}

export interface MlsSummary {
  by_status: Record<string, number>
  median_price?: number
  price_low?: number
  price_high?: number
  median_price_per_sqft?: number
  median_days_on_market?: number
  suggested_low?: number
  suggested_high?: number
  note: string
}

/** GET /api/mls/runs/{id}: the stored run, never the model's words. */
export interface MlsRun {
  run_id: number
  state: 'running' | 'done' | 'needs_person' | 'blocked' | 'unreadable' | 'ambiguous' | 'failed'
  ok: boolean
  page_loads: number
  query: Record<string, unknown>
  count?: number
  truncated?: boolean
  dropped?: number
  unverified?: number
  summary?: MlsSummary
  listings?: MlsListing[]
  expired?: boolean
  detail?: string
  kind?: string
  choices?: string[]
  started_at?: string
  finished_at?: string | null
}

export interface ChatHistoryResponse {
  thread_id: string
  messages: Array<{
    id: number
    role: 'user' | 'assistant'
    content: string
    author?: string | null
    author_name?: string | null
    ts?: number
    partial?: boolean
    attachments?: Attachment[]
    actions?: SavedChatAction[]
  }>
  count: number
  /** The thread's newest message id: where the next poll starts. */
  last_id?: number
  /** Channels: whom Jarvis is answering right now, by name. */
  jarvis_answering?: string[]
}

/* --------------------------------------------------------------- approvals */

export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'expired'

/** v1.1. Absent on every pre-2026-08-18 row, which is why it is optional and
 *  why the UI treats an unknown value as 'action' rather than erroring. */
export type ApprovalKind = 'action' | 'config-change'

/** One key's before/after in a config-change request. `current` is the value
 *  the proposal was written against — the server refuses to apply if it moved. */
export interface ConfigChange {
  key: string
  current: unknown
  proposed: unknown
  /** Plain-language line for the owner, e.g. "Digest times: 5AM & 3PM → 8AM". */
  label?: string
}

export interface Approval {
  id: string
  kind?: ApprovalKind
  /** Recorded now, enforced when per-user auth lands (Workstream 3). */
  requires_role?: string | null
  ts: string
  tenant: string
  skill: string
  summary: string
  /** Free-form per producing skill; rendered as a key/value detail list. */
  payload: Record<string, unknown>
  /** Broker actions: what will happen, in readable fields (to, subject, message; title, starts…). */
  display?: Record<string, string>
  status: ApprovalStatus
  /** A browser approval: the person whose browser it is. Only they can approve it. */
  for_person?: string | null
  /** What this signed-in person may do with a pending request; the server enforces it. */
  can_approve?: boolean
  can_reject?: boolean
  /** Signed answers, one per scope the request offers (e.g. until, always). */
  callbacks?: { reject: string | null; approve: Record<string, string> }
  decided_by?: string
  decided_at?: string
  /** Decided requests: what to show, e.g. "Expired (time passed)". */
  status_label?: string
  /** Why it waits for a person, in words, e.g. "It goes to someone outside the team." */
  held_reason?: string
}

export interface BrowserStatus {
  enabled: boolean
  running?: boolean
  url?: string | null
  title?: string | null
  taken_over?: boolean
  /** Sites with an approved task, and when that access ends. */
  access?: { site: string; until: string | null }[]
  /** Set when Jarvis needs them to take over (no saved login, a code, a check); the card's reason line. */
  needs_you?: string | null
  /** A headed browser: Take over can show the page live (noVNC) instead of stills. */
  live_view?: boolean
}

export interface BrowserScreen {
  running: boolean
  url?: string
  title?: string
  jpeg?: string
  width?: number
  height?: number
  taken_over: boolean
  http_status?: number | null
  /** Set when the page answered 4xx/5xx: the sentence to show instead of a silent blank page. */
  site_refused?: string | null
}

export interface BrowserInput {
  kind: 'click' | 'type' | 'key' | 'open' | 'back' | 'scroll'
  x?: number
  y?: number
  text?: string
  key?: string
  url?: string
}

export interface MacDevice {
  device_id: string
  name: string
  created_at: string
  last_sync_at: string | null
}

export interface MacStatus {
  devices: MacDevice[]
  messages: number
  retention_days: number
  /** The server can hand out Jarvis.app pointed at itself. */
  mac_app?: boolean
  reminder?: ReplyReminder
}

/** The twice-daily email of texts waiting for a reply (app/text_followup.py). */
export interface ReplyReminder {
  enabled: boolean
  times_local: string[]
  older_than_hours: number
  lookback_days: number
  /** 'self': from their own Gmail to it; 'assistant': from Jarvis's mailbox to their address. */
  send_from?: 'self' | 'assistant'
  /** Where the reminder goes; null when it can't go yet. */
  to: string | null
  /** The mailbox it comes from. */
  from?: string | null
  google_status: string
  send_on: boolean
  last: { slot: string; result: string; at: string } | null
}

/** A site the person signed in to in their own browser. Never a username, password or cookie. */
export interface ConnectedSite {
  site: string
  /** null: only a standing read allowance, never confirmed as signed in. */
  state: 'connected' | 'needs_signin' | null
  connected_at: string | null
  last_used_at: string | null
  read_allowance: boolean
  saved_login: boolean
}

export interface WebsiteLogin {
  site: string
  username: string
  updated_at: string
  last_used_at: string | null
}

export interface ApprovalsResponse {
  approvals: Approval[]
  count: number
  counts: Record<ApprovalStatus, number>
  requests_path: string
  /** Tasks from this person's texts waiting for Keep or Dismiss; null when it couldn't be counted. */
  tasks_to_review?: number | null
}

/* ------------------------------------------------------------------- leads */

export interface Lead {
  lead_id: string
  name: string
  property: string
  price: string
  date: string
  /** 'Hot' | 'Warm' | 'Cold' | '' — blank is common. */
  temperature: string
  /** 3/2/1/0, for the temperature bars. */
  temperature_rank: number
  /** Status Of Lead: No Response, Responded, Scheduled, Not Interested, Closed, Dead? (confirm), Dead, Won, Lost. */
  status: string
  /** Follow-up Status when it is a pipeline stage. Freeform notes stay in follow_up. */
  pipeline?: string
  /** The follow-up cell as written, including 'Emailed 6/15'. Not a stage by itself. */
  follow_up: string
  next_follow_up: string
  /** Sheet Lead ID, when this row was imported. */
  external_ref?: string
  capture_date?: string
  nudge_count?: number | null
  /** '' | 'old' | 'purchased' | 'sold' */
  archive_bucket?: string
  internal_email?: string
  last_nudge: string
  agent: string
  tab: string
  is_new: boolean
  is_hot: boolean
  needs_touch: boolean
  /** App-native only; absent on sheet-backed rows. */
  created_by?: "user" | "jarvis"
  thread_id?: string | null
  archived?: boolean
}

export type TaskStatus = 'open' | 'in_progress' | 'done' | 'archived'
export type TaskPriority = 'high' | 'medium' | 'low'
export type TaskSource = 'manual' | 'chat' | 'email' | 'meeting'

export interface Task {
  task_id: string
  title: string
  /** The body. NULL on an operator session — see TasksResponse.bodies_visible. */
  detail: string | null
  /** A person KEY, or null when nobody has it yet. */
  assignee: string | null
  /** Display name for `assignee`; '' when unassigned. */
  assignee_name: string
  created_by: string
  created_by_name: string
  source: TaskSource
  source_ref: string | null
  priority: TaskPriority
  /** YYYY-MM-DD in the tenant's own zone, or null. */
  deadline: string | null
  status: TaskStatus
  stale: boolean
  /** Server-computed, in the tenant's zone — never recompute these locally. */
  is_overdue: boolean
  days_open: number
  due_label: string
  created_at: string
  updated_at: string
  completed_at: string | null
  /** 1 when the task has its all-day event on its person's calendar (task_board.calendar). */
  calendar_on?: number
  /** The day that event is on now (YYYY-MM-DD), or null. */
  calendar_day?: string | null
  /** Set only on rows from the Recently deleted list. */
  deleted_at?: string | null
  deleted_by?: string | null
  deleted_by_name?: string
}

export interface TasksResponse {
  tasks: Task[]
  count: number
  counts: {
    open: number
    in_progress: number
    done: number
    stale: number
    overdue: number
    archived: number
  }
  /** 'store' accepts writes; 'legacy' means this tenant's tasks live in the
   *  assistant's own list and the screen is a sentence, not a table. */
  source: 'store' | 'legacy'
  /** False on a break-glass operator session: every `detail` is null because
   *  the server withheld it, NOT because nobody wrote one. */
  bodies_visible: boolean
  timezone?: string
  notice?: string
  /** The tenant's task_board settings; the server enforces both. */
  board?: { team_edits: boolean; calendar: boolean }
}

export interface LeadsResponse {
  leads: Lead[]
  count: number
  /** Which store answered. 'sheet' is read-only; only 'store' accepts writes,
   *  so the UI shows editing controls solely when this says 'store'. */
  source?: "sheet" | "store"
  tabs: string[]
  sheet_id: string
  sheet_title: string
  counts: { all: number; needs_touch: number; hot: number; new: number }
  /** YYYY-MM-DD in the tenant's zone (store only): what "due today" means. */
  today?: string
  /** In-app follow-up schedule (store only). Not read from a spreadsheet. */
  cadence?: { hot: number; warm: number; other: number; later: number[] }
}

export type LeadTouchKind = 'call' | 'text' | 'email' | 'met' | 'showing' | 'note'

export interface LeadTouch {
  touch_id: string
  lead_id: string
  at: string
  by_person: string | null
  by_name: string
  kind: LeadTouchKind | 'created' | 'imported'
  /** Null on an operator session: the server withheld it. */
  note: string | null
  reached: boolean | null
  next_touch_at: string | null
}

export interface LeadImportPreview {
  token: string
  leads: number
  new: number
  already_imported: number
  due_now: number
  bad_dates: number
  co_listed: number
  tabs: { tab: string; leads: number; skipped?: string; unmatched_headers?: string[] }[]
  /** One per agent name in the file; person_key null = the team list can't place it. */
  agents: { name: string; leads: number; person_key: string | null }[]
  collisions: { ref: string; first: string; second: string }[]
}

export interface LeadDetailResponse {
  lead: Lead & {
    email: string
    phone: string
    source: string
    owner_person: string
    /** Detailed notes. */
    notes: string
    /** Budget. */
    price_point: string
    pre_approved: '' | 'yes' | 'no'
    timeline: string
    rent_own: '' | 'rent' | 'own'
    lease_expiration: string
  }
  timeline: LeadTouch[]
  today: string
}

/** 503 body when the sheet cannot be read. */
export interface LeadsError {
  error: string
  detail?: string
  leads: []
  count: 0
}

/** A stored attachment, as returned by the upload and history endpoints. */
export interface Attachment {
  id: string
  thread_id: string
  filename: string
  mime: string
  size: number
  size_human: string
  ts: string
  is_image: boolean
  /** False for documents: stored and downloadable, but the model never sees
   *  them. The UI renders that as "saved, not readable yet". */
  readable: boolean
  url: string
}

/** NDJSON events emitted by POST /api/chat. */
export type ChatStreamEvent =
  | { type: 'delta'; text: string }
  | {
      type: 'tool'
      status: 'running' | 'completed'
      tool?: string
      /** Only present on 'running' — cache it for the matching 'completed'. */
      label?: string
      toolCallId?: string
    }
  | { type: 'done'; finish_reason: string; usage?: Record<string, number> }
  | { type: 'error'; message: string; detail?: string; partial?: boolean }
  /** Something was deliberately withheld from the model (e.g. a document). */
  | { type: 'notice'; message: string }
  /**
   * The turn checked itself against the store. `ok: true` is a receipt built
   * from the saved row; `ok: false` means the reply claimed a task and none
   * was written. Generated by the server, never by the model.
   */
  | { type: 'verified'; ok: boolean; message: string; task_ids?: string[] }
  /** One of the app's own controls, asked for by the agent and drawn by the app. */
  | { type: 'action'; action: string; label?: string }
  /** An MLS search ran this turn; the app draws its results card from the stored run. */
  | { type: 'mls'; run_id: number }
  /** An email was held this turn; the app draws it with Send and Edit. */
  | { type: 'email'; approval_id: string }
  /** Channels: the person's message is saved (first line, always), and
   *  whether Jarvis is answering it. */
  | { type: 'posted'; message: ChatHistoryResponse['messages'][number]; jarvis: boolean }
  /** Channels: the rows this turn wrote (Jarvis's reply and any receipt). */
  | { type: 'saved'; ids: number[] }

/** GET /api/ui-prefs: how the app looks for the signed-in person. */
export interface UiPrefs {
  /** Sidebar section ids folded shut; "_channels" is the ungrouped list. */
  'sidebar.collapsed': string[]
}
