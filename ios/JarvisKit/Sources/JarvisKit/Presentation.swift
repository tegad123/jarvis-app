import Foundation

// The words the screens print. Each function here is a port of one in the web
// app's frontend/src/lib, named beside it, so the phone and the browser say
// the same thing about the same row.

// MARK: - Time (lib/time.ts)

public enum JarvisTime {
    /// Reads what the server writes: Python's isoformat() on a UTC-aware
    /// datetime ('2026-08-16T15:35:35.051992+00:00'), a trailing Z, or a bare
    /// date. A time with no zone is read in the phone's own zone
    /// (`JarvisFormat.timeZone`), a bare date as UTC midnight, as the browser
    /// reads them.
    public static func parse(_ raw: String?, timeZone: TimeZone = JarvisFormat.timeZone) -> Date? {
        guard let raw else { return nil }
        let text = Array(raw.trimmingCharacters(in: .whitespaces).utf8)
        var at = 0

        func digits(_ count: Int) -> Int? {
            guard at + count <= text.count else { return nil }
            var value = 0
            for byte in text[at..<(at + count)] {
                guard byte >= 0x30, byte <= 0x39 else { return nil }
                value = value * 10 + Int(byte - 0x30)
            }
            at += count
            return value
        }
        func take(_ character: Character) -> Bool {
            guard at < text.count, text[at] == character.asciiValue else { return false }
            at += 1
            return true
        }

        guard let year = digits(4), take("-"), let month = digits(2), take("-"), let day = digits(2) else { return nil }
        var parts = DateComponents()
        parts.year = year
        parts.month = month
        parts.day = day
        var zone = TimeZone(secondsFromGMT: 0)!
        var fraction = 0.0

        if at < text.count {
            guard take("T") || take(" ") || take("t") else { return nil }
            guard let hour = digits(2), take(":"), let minute = digits(2) else { return nil }
            parts.hour = hour
            parts.minute = minute
            if take(":") {
                guard let second = digits(2) else { return nil }
                parts.second = second
                if take(".") || take(",") {
                    var scale = 0.1
                    while at < text.count, text[at] >= 0x30, text[at] <= 0x39 {
                        fraction += Double(text[at] - 0x30) * scale
                        scale /= 10
                        at += 1
                    }
                }
            }
            if at == text.count {
                zone = timeZone
            } else if take("Z") || take("z") {
                guard at == text.count else { return nil }
            } else {
                let sign: Int
                if take("+") { sign = 1 } else if take("-") { sign = -1 } else { return nil }
                guard let offsetHours = digits(2) else { return nil }
                _ = take(":")
                let offsetMinutes = at < text.count ? digits(2) : 0
                guard let offsetMinutes, at == text.count,
                      let fixed = TimeZone(secondsFromGMT: sign * (offsetHours * 3600 + offsetMinutes * 60)) else { return nil }
                zone = fixed
            }
        }

        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        guard (1...12).contains(month), (1...31).contains(day), let date = calendar.date(from: parts) else { return nil }
        return date.addingTimeInterval(fraction)
    }

    /// "just now" / "4m" / "3h" / "2d" / then "Aug 16".
    public static func relative(_ raw: String?, now: Date = Date()) -> String {
        guard let date = parse(raw) else { return "" }
        return relative(date, now: now)
    }

    public static func relative(_ date: Date, now: Date = Date()) -> String {
        let seconds = jsRound(now.timeIntervalSince(date))
        // A future timestamp is clock skew; read it as now.
        if seconds < 45 { return "just now" }
        let minutes = jsRound(Double(seconds) / 60)
        if minutes < 60 { return "\(minutes)m" }
        let hours = jsRound(Double(minutes) / 60)
        if hours < 24 { return "\(hours)h" }
        let days = jsRound(Double(hours) / 24)
        if days < 7 { return "\(days)d" }
        return JarvisFormat.monthDay(date)
    }

    /// "Sat, Aug 16, 3:35 PM", for an accessibility label.
    public static func absolute(_ raw: String?) -> String {
        guard let date = parse(raw) else { return raw ?? "" }
        return JarvisFormat.string(date, template: "EEEMMMdjmm")
    }

    /// "Aug 16, 3:35 PM": the lead timeline's stamp (LeadSheet.tsx `when`).
    public static func stamp(_ raw: String?) -> String {
        guard let date = parse(raw) else { return raw ?? "" }
        return JarvisFormat.string(date, template: "MMMdjmm")
    }

    /// "3:35 PM": until when a pairing code works.
    public static func clock(_ raw: String?) -> String {
        guard let date = parse(raw) else { return raw ?? "" }
        return JarvisFormat.string(date, template: "jmm")
    }

    /// How long a task has been sitting, in words.
    public static func durationOpen(_ days: Int?) -> String {
        guard let days, days > 0 else { return "open today" }
        if days == 1 { return "open 1 day" }
        if days < 14 { return "open \(days) days" }
        return "open \(jsRound(Double(days) / 7)) weeks"
    }

    /// True when the row's last message is older than two days.
    public static func isQuiet(_ raw: String?, now: Date = Date()) -> Bool {
        guard let date = parse(raw) else { return false }
        return now.timeIntervalSince(date) > 48 * 3600
    }

    /// Math.round: halves go up.
    static func jsRound(_ value: Double) -> Int {
        Int((value + 0.5).rounded(.down))
    }
}

/// Locale-following date text. Every clock time and calendar day the app
/// prints goes through this zone: the phone's own, unless a test or a preview
/// pins it.
public enum JarvisFormat {
    nonisolated(unsafe) public static var locale: Locale = .current
    nonisolated(unsafe) public static var timeZone: TimeZone = .current

    /// A Gregorian calendar in `timeZone`, for a date picker.
    public static var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = locale
        calendar.timeZone = timeZone
        return calendar
    }

    /// One formatter per template, locale, and zone. Building one per row is
    /// what freezes a long list: DateFormatter is expensive, and a task row
    /// used to make one for every date on screen.
    private static let formatterLock = NSLock()
    private static var formatters: [String: DateFormatter] = [:]
    /// How many formatters have been built. Tests assert a long list does not
    /// build one per row.
    static var formatterBuilds = 0

    public static func string(_ date: Date, template: String) -> String {
        let key = "\(template)\u{1f}\(locale.identifier)\u{1f}\(timeZone.identifier)"
        formatterLock.lock()
        defer { formatterLock.unlock() }
        let formatter: DateFormatter
        if let cached = formatters[key] {
            formatter = cached
        } else {
            let made = DateFormatter()
            made.locale = locale
            made.timeZone = timeZone
            made.setLocalizedDateFormatFromTemplate(template)
            formatters[key] = made
            formatterBuilds += 1
            formatter = made
        }
        return formatter.string(from: date)
    }

    /// Drops the cache. A test that changes locale or zone calls this first.
    static func resetFormattersForTests() {
        formatterLock.lock()
        formatters.removeAll()
        formatterBuilds = 0
        formatterLock.unlock()
    }

    public static func monthDay(_ date: Date) -> String {
        string(date, template: "MMMd")
    }

    /// A YYYY-MM-DD calendar day as "Aug 16", read as a local date so it is
    /// never a day off west of Greenwich. Anything else comes back unchanged.
    public static func shortDay(_ day: String) -> String {
        guard let date = localDate(day) else { return day }
        return monthDay(date)
    }

    public static func localDate(_ day: String) -> Date? {
        let pieces = day.trimmingCharacters(in: .whitespaces).split(separator: "-").map { Int($0) }
        guard pieces.count == 3, let year = pieces[0], let month = pieces[1], let dayOfMonth = pieces[2],
              year > 0, month > 0, dayOfMonth > 0 else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        return calendar.date(from: DateComponents(year: year, month: month, day: dayOfMonth, hour: 12))
    }

    /// The YYYY-MM-DD of a date the person picked, on their own calendar.
    public static func dayString(_ date: Date) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }
}

// MARK: - Feed kinds (lib/kinds.ts)

public enum KindSemantic: String, Equatable {
    case info, success, warning, alert, neutral

    /// "A human still has to do something about this."
    public var needsYou: Bool { self == .warning || self == .alert }
}

public struct KindStyle: Equatable {
    public var semantic: KindSemantic
    public var word: String

    private static let exact: [String: KindStyle] = [
        "email.classified": KindStyle(semantic: .info, word: "Email filed"),
        "task.created": KindStyle(semantic: .success, word: "Task created"),
        "task.completed": KindStyle(semantic: .neutral, word: "Done"),
        "task.assigned": KindStyle(semantic: .info, word: "Assigned"),
        "task.stale": KindStyle(semantic: .alert, word: "Going quiet"),
        "lead.quiet": KindStyle(semantic: .alert, word: "Going quiet"),
        "meeting.filed": KindStyle(semantic: .info, word: "Meeting filed"),
        "digest.sent": KindStyle(semantic: .info, word: "Digest sent"),
        "operator.inject": KindStyle(semantic: .info, word: "Test input"),
        "info": KindStyle(semantic: .info, word: "Update"),
        "warning": KindStyle(semantic: .warning, word: "Warning"),
        "alert": KindStyle(semantic: .alert, word: "Alert"),
        "error": KindStyle(semantic: .alert, word: "Alert"),
    ]

    /// An unknown kind is shown with a readable name, never hidden.
    public static func of(_ rawKind: String?) -> KindStyle {
        let kind = (rawKind ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if kind.isEmpty { return KindStyle(semantic: .info, word: "Update") }
        let lower = kind.lowercased()
        if let known = exact[lower] { return known }
        let word = Wording.prettify(kind, empty: "Update")
        if lower.contains("approval") || lower.contains("needs_") { return KindStyle(semantic: .warning, word: word) }
        if lower.hasSuffix(".failed") || lower.contains("alert") || lower.contains("error") {
            return KindStyle(semantic: .alert, word: word)
        }
        if lower.contains("warning") { return KindStyle(semantic: .warning, word: word) }
        if lower.hasSuffix(".completed") || lower.hasSuffix(".done") { return KindStyle(semantic: .neutral, word: word) }
        if lower.hasSuffix(".created") { return KindStyle(semantic: .success, word: word) }
        return KindStyle(semantic: .info, word: word)
    }
}

// MARK: - Today (lib/summary.ts)

public struct DaySummary: Equatable {
    public var todayCount: Int
    public var needsYouCount: Int
    /// "3 emails filed", most frequent first.
    public var items: [String]

    public init(counts: [String: Int]) {
        var byWord: [String: Int] = [:]
        var needs = 0
        var total = 0
        for (kind, n) in counts {
            let style = KindStyle.of(kind)
            byWord[style.word, default: 0] += n
            if style.semantic.needsYou { needs += n }
            total += n
        }
        todayCount = total
        needsYouCount = needs
        items = byWord
            .sorted { a, b in a.value != b.value ? a.value > b.value : a.key.localizedCompare(b.key) == .orderedAscending }
            .map { "\($0.value) \(DaySummary.pluralise($0.key, $0.value))" }
    }

    static func pluralise(_ word: String, _ n: Int) -> String {
        let lower = word.lowercased()
        if n == 1 || lower == "done" { return lower }
        var words = lower.split(separator: " ", omittingEmptySubsequences: false).map(String.init)
        guard let noun = words.first else { return lower }
        let hissing = ["s", "x", "z", "ch", "sh"].contains { noun.hasSuffix($0) }
        words[0] = noun + (hissing ? "es" : "s")
        return words.joined(separator: " ")
    }
}

// MARK: - Steps (lib/steps.ts)

public enum StepWording {
    public static let thinking = "Thinking…"

    private static let verbs: [String: String] = [
        "terminal": "Running a command",
        "web_search": "Searching the web",
        "web_fetch": "Reading a web page",
        "read_file": "Looking through files",
        "write_file": "Writing a file",
        "edit_file": "Editing a file",
        "search_files": "Looking through files",
        "list_files": "Looking through files",
        "skill_view": "Using a skill",
        "skills_list": "Using a skill",
        "skill_manage": "Using a skill",
        "delegate_task": "Working on a subtask",
        "memory_search": "Checking what it remembers",
        "memory_write": "Making a note",
    ]

    /// A readable name for a running tool. Never blank.
    public static func name(_ tool: String?) -> String {
        let key = (tool ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if key.isEmpty { return thinking }
        return verbs[key] ?? Wording.prettify(key, empty: thinking)
    }

    /// The Ask chip over a reply that ran tools. Nil when there are no steps,
    /// so a plain reply draws nothing there. An email step that names a count
    /// reads "Read 14 emails · 3 steps"; any other run reads "3 steps".
    public static func activityChip(_ steps: [(label: String, detail: String?)]) -> String? {
        let kept = steps.filter { !$0.label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        guard !kept.isEmpty else { return nil }
        let n = kept.count
        let stepWord = n == 1 ? "step" : "steps"
        if let emails = emailCount(kept) {
            let emailWord = emails == 1 ? "email" : "emails"
            return "Read \(emails) \(emailWord) · \(n) \(stepWord)"
        }
        return "\(n) \(stepWord)"
    }

    private static func emailCount(_ steps: [(label: String, detail: String?)]) -> Int? {
        for step in steps {
            let label = step.label.lowercased()
            let detail = (step.detail ?? "").lowercased()
            guard label.contains("email") || detail.contains("email") else { continue }
            if let n = firstCount(step.detail) { return n }
            if let n = firstCount(step.label) { return n }
        }
        return nil
    }

    private static func firstCount(_ text: String?) -> Int? {
        guard let text else { return nil }
        var digits = ""
        for character in text {
            if character.isNumber {
                digits.append(character)
            } else if !digits.isEmpty {
                break
            }
        }
        guard let n = Int(digits), n > 0 else { return nil }
        return n
    }

    /// Labels can be whole shell commands; keep the step to one line.
    public static func truncate(_ label: String?, max: Int = 48) -> String {
        guard let label, !label.isEmpty else { return "" }
        let clean = label.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        return clean.count <= max ? clean : String(clean.prefix(max - 1)) + "…"
    }
}

// MARK: - Roles (lib/roles.ts)

public enum Roles {
    public static func canSeeSettings(_ role: String?) -> Bool {
        role == "owner" || role == "admin" || role == "member"
    }

    public static func canManageTeam(_ role: String?) -> Bool {
        role == "owner" || role == "admin"
    }

    public static func label(_ role: String?) -> String {
        switch role {
        case "owner": return "Owner"
        case "admin": return "Admin"
        case "member": return "Member"
        case "operator": return "Operator access"
        default: return ""
        }
    }
}

// MARK: - Lead dates (lib/leadDates.ts)

public struct DueLabel: Equatable {
    public var text: String
    /// Today or overdue: drawn in the accent colour.
    public var now: Bool
}

public enum LeadDates {
    public static func isDue(next: String?, today: String?, status: String?) -> Bool {
        guard let next, !next.isEmpty, let today, !today.isEmpty, status != "Not Interested" else { return false }
        return String(next.prefix(10)) <= today
    }

    public static func dueLabel(next: String?, today: String?, status: String?) -> DueLabel? {
        guard let next, !next.isEmpty, status != "Not Interested" else { return nil }
        let day = String(next.prefix(10))
        guard let today, !today.isEmpty else {
            return DueLabel(text: "Follow up \(JarvisFormat.shortDay(day))", now: false)
        }
        if day < today { return DueLabel(text: "Overdue · was due \(JarvisFormat.shortDay(day))", now: true) }
        if day == today { return DueLabel(text: "Follow up today", now: true) }
        return DueLabel(text: "Next follow-up · \(JarvisFormat.shortDay(day))", now: false)
    }

    /// The sentence under the quick-add form (Leads.tsx `firstFollowUp`).
    public static func firstFollowUp(_ cadence: LeadCadence?) -> String {
        func day(_ n: Int) -> String {
            n == 1 ? "tomorrow" : n == 2 ? "in two days" : "in \(n) days"
        }
        return "Yamin sets the first follow-up: \(day(cadence?.hot ?? 1)) if hot, \(day(cadence?.warm ?? 2)) if warm, otherwise \(day(cadence?.other ?? 3))."
    }
}

// MARK: - Lead and task rows (jm/LeadRow, jm/TaskRow, LeadSheet.tsx)

public enum LeadWording {
    public static let temperatures = ["Hot", "Warm", "Cold"]
    /// The lead form's closed answers (value, label). The API refuses anything else.
    public static let preApproved = [("yes", "Pre-approved"), ("no", "Not pre-approved")]
    public static let rentOwn = [("rent", "Rents"), ("own", "Owns")]

    /// "Budget $450k · Pre-approved · Timeline 3-6 months · Rents, lease ends 2027-05-31"
    public static func qualifiers(_ lead: LeadItem) -> [String] {
        var out: [String] = []
        if let b = lead.pricePoint, !b.isEmpty { out.append("Budget \(b)") }
        switch lead.preApproved ?? "" {
        case "yes": out.append("Pre-approved")
        case "no": out.append("Not pre-approved")
        default: break
        }
        if let t = lead.timeline, !t.isEmpty { out.append("Timeline \(t)") }
        switch lead.rentOwn ?? "" {
        case "rent":
            let end = lead.leaseExpiration ?? ""
            out.append(end.isEmpty ? "Rents" : "Rents, lease ends \(end)")
        case "own": out.append("Owns")
        default: break
        }
        return out
    }
    public static let temperatureCycle = ["", "Cold", "Warm", "Hot"]
    public static let pipelineCycle = ["New", "Contacted", "Touring", "Offer Made", "Closed", "Lost"]
    public static let statusCycle = ["No Response", "Responded", "Scheduled", "Not Interested", "Closed", "Dead? (confirm)", "Dead", "Won", "Lost"]

    public static let touchKinds: [(id: String, label: String)] = [
        ("call", "Call"), ("text", "Text"), ("email", "Email"), ("met", "Met"), ("showing", "Showing"), ("note", "Note"),
    ]

    private static let kindWords: [String: String] = [
        "call": "Called",
        "text": "Texted",
        "email": "Emailed",
        "met": "Met",
        "showing": "Showed a property",
        "note": "Note",
        "created": "Added",
        "imported": "Imported from the spreadsheet",
    ]

    /// "Called · no answer"
    public static func touchTitle(_ touch: LeadTouchItem) -> String {
        let word = kindWords[touch.kind] ?? touch.kind
        return touch.reached == false ? "\(word) · no answer" : word
    }

    /// The value after `current` in a tap-to-cycle list; the first when the
    /// current value is not in it.
    public static func next(after current: String?, in cycle: [String]) -> String {
        guard let index = cycle.firstIndex(of: current ?? "") else { return cycle.first ?? "" }
        return cycle[(index + 1) % cycle.count]
    }

    /// The pipeline stage a tap moves to. A stage the list does not know
    /// counts as the first, so the tap lands on the second (LeadRow.tsx).
    public static func nextPipeline(after current: String?) -> String {
        let index = pipelineCycle.firstIndex(of: current ?? "") ?? 0
        return pipelineCycle[(index + 1) % pipelineCycle.count]
    }

    /// Bars lit for a temperature: Hot 3, Warm 2, Cold 1.
    public static func bars(_ temperature: String?) -> Int {
        switch temperature {
        case "Hot": return 3
        case "Warm": return 2
        case "Cold": return 1
        default: return 0
        }
    }

    /// The last thing that happened, for the row's meta line.
    public static func activity(_ lead: LeadItem) -> String {
        if let followUp = lead.followUp, !followUp.isEmpty, followUp != lead.pipeline { return followUp }
        if let nudge = lead.lastNudge, !nudge.isEmpty { return "Nudged \(nudge)" }
        return "No activity yet"
    }
}

public enum TaskWording {
    public static let statusCycle = ["open", "in_progress", "done"]

    public static func statusLabel(_ status: String?) -> String {
        switch status {
        case "in_progress": return "In progress"
        case "done": return "Done"
        default: return "Open"
        }
    }

    public static func priorityLabel(_ priority: String?) -> String {
        switch priority {
        case "high": return "High"
        case "low": return "Low"
        default: return "Medium"
        }
    }
}

// MARK: - Settings (screens/Settings.tsx)

public enum StatusTone: Equatable {
    case neutral, done, action, busy
}

public struct StatusCopy: Equatable {
    public var tone: StatusTone
    public var label: String

    public init(tone: StatusTone, label: String) {
        self.tone = tone
        self.label = label
    }
}

public enum SettingsWording {
    /// The Mac syncs every two minutes; well past that, it has stopped.
    static let macStale: TimeInterval = 10 * 60

    public static func macSyncing(_ lastSync: String?, now: Date = Date()) -> Bool {
        guard let date = JarvisTime.parse(lastSync) else { return false }
        return now.timeIntervalSince(date) < macStale
    }

    public static func macStatus(_ devices: [MacDevice], now: Date = Date()) -> StatusCopy {
        if devices.isEmpty { return StatusCopy(tone: .neutral, label: "Not connected") }
        if devices.contains(where: { macSyncing($0.lastSyncAt, now: now) }) { return StatusCopy(tone: .done, label: "Syncing") }
        if devices.allSatisfy({ ($0.lastSyncAt ?? "").isEmpty }) { return StatusCopy(tone: .action, label: "Waiting for the Mac") }
        return StatusCopy(tone: .action, label: "Not syncing")
    }

    public static func macDetail(_ lastSync: String?, now: Date = Date()) -> String {
        guard let lastSync, !lastSync.isEmpty else {
            return "paired, but the Mac hasn’t synced yet: open Yamin on it and turn on Full Disk Access"
        }
        if macSyncing(lastSync, now: now) { return "synced \(JarvisTime.relative(lastSync, now: now))" }
        return "last synced \(JarvisTime.relative(lastSync, now: now)): open Yamin on the Mac to see what’s wrong"
    }

    /// "09:00" → "9 AM", "16:30" → "4:30 PM"
    public static func clockLabel(_ hhmm: String) -> String {
        let parts = hhmm.split(separator: ":").map { Int($0) ?? 0 }
        let hour = parts.first ?? 0
        let minute = parts.count > 1 ? parts[1] : 0
        let shown = hour % 12 == 0 ? 12 : hour % 12
        let minutes = minute == 0 ? "" : String(format: ":%02d", minute)
        return "\(shown)\(minutes) \(hour < 12 ? "AM" : "PM")"
    }

    /// "a", "a and b", "a, b and c"
    public static func listLabel(_ items: [String]) -> String {
        guard items.count > 1, let last = items.last else { return items.joined() }
        return "\(items.dropLast().joined(separator: ", ")) and \(last)"
    }

    public enum GooglePhase: Equatable {
        case idle, disconnecting, disconnected
    }

    public static func googleStatus(_ connection: GoogleConnection?, phase: GooglePhase, now: Date = Date()) -> (status: StatusCopy, time: String?) {
        if phase == .disconnecting { return (StatusCopy(tone: .busy, label: "Disconnecting…"), nil) }
        if phase == .disconnected || connection?.status == "disconnected" {
            return (StatusCopy(tone: .neutral, label: phase == .disconnected ? "Disconnected" : "Never connected"), nil)
        }
        if connection?.status == "needs_reauth" { return (StatusCopy(tone: .action, label: "Needs reauth"), nil) }
        if connection?.status == "connected" {
            let done = StatusCopy(tone: .done, label: "Connected")
            if let refreshed = connection?.refreshedAt, !refreshed.isEmpty {
                return (done, "Last refreshed \(JarvisTime.relative(refreshed, now: now))")
            }
            if let connected = connection?.connectedAt, !connected.isEmpty {
                return (done, "Connected \(JarvisTime.relative(connected, now: now))")
            }
            return (done, nil)
        }
        return (StatusCopy(tone: .neutral, label: "Never connected"), nil)
    }
}

// MARK: - Activity rows (screens/Feed.tsx)

public enum FeedWording {
    private static func attachmentLabel(_ attachment: JSONValue) -> String? {
        for key in ["title", "subject", "task_id", "message_id", "name"] {
            if let value = attachment[key]?.stringValue, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return value
            }
        }
        return attachment["type"]?.stringValue
    }

    /// Attachment labels worth a chip: not ones the headline already says.
    public static func chips(_ event: FeedEvent) -> [String] {
        let headline = event.headline ?? ""
        let body = (headline.isEmpty ? (event.message ?? "") : headline).lowercased()
        let subject = event.subject?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
        return (event.attachments ?? []).compactMap(attachmentLabel).filter { label in
            let text = label.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !headline.isEmpty, !subject.isEmpty, text == subject { return false }
            return !body.contains(String(text.prefix(40)))
        }
    }

    public static func headline(_ event: FeedEvent) -> String {
        if let headline = event.headline, !headline.isEmpty { return headline }
        return event.message ?? ""
    }
}

// MARK: - Approvals (jm/ApprovalCard)

public enum ApprovalWording {
    /// "reply_to" → "Reply to"
    public static func fieldLabel(_ key: String) -> String {
        let spaced = key.replacingOccurrences(of: "_", with: " ")
        return spaced.prefix(1).uppercased() + spaced.dropFirst()
    }

    public static func approveLabel(_ approval: ApprovalItem) -> String {
        approval.isBrowserTask ? "Approve for 30 min" : "Approve"
    }

    /// Why a button is missing, when one is.
    public static func note(_ approval: ApprovalItem) -> String? {
        let canApprove = approval.canApprove != false
        let canReject = approval.canReject != false
        if canApprove { return nil }
        if canReject {
            if let person = approval.forPerson, !person.isEmpty {
                return "For \(person)’s browser. Only they can approve it; you can reject it."
            }
            return "Someone else approves this one; you can reject it."
        }
        return "You can’t decide this one."
    }

    public static func decided(_ approval: ApprovalItem, now: Date = Date()) -> String {
        let expired = approval.status == "expired"
        var text = approval.statusLabel.flatMap { $0.isEmpty ? nil : $0 }
            ?? (approval.status == "approved" ? "Approved" : expired ? "Expired" : "Rejected")
        if !expired, let by = approval.decidedBy, !by.isEmpty { text += " by \(by)" }
        let when = JarvisTime.relative(approval.decidedAt, now: now)
        if !when.isEmpty { text += " · \(when)" }
        return text
    }
}

// MARK: - Small things (jm/shared/primitives.tsx, SignIn.tsx, Composer.tsx)

public enum Wording {
    /// 'search_files' → 'Search Files'
    public static func prettify(_ raw: String, empty: String) -> String {
        let words = raw.split(whereSeparator: { $0 == "." || $0 == "_" || $0 == "-" || $0.isWhitespace })
        if words.isEmpty { return empty }
        return words.map { $0.prefix(1).uppercased() + $0.dropFirst().lowercased() }.joined(separator: " ")
    }

    /// First letters of the first two words. "J" for nobody.
    public static func initials(_ name: String?) -> String {
        let words = (name ?? "").split(whereSeparator: { $0.isWhitespace })
        let letters = words.prefix(2).compactMap(\.first).map { String($0).uppercased() }.joined()
        return letters.isEmpty ? "Y" : letters
    }

    public static func firstName(_ name: String) -> String {
        name.split(whereSeparator: { $0.isWhitespace }).first.map(String.init) ?? name
    }

    public static func humanSize(_ bytes: Int) -> String {
        if bytes >= 1024 * 1024 { return String(format: "%.1f MB", Double(bytes) / (1024 * 1024)) }
        return "\(max(1, JarvisTime.jsRound(Double(bytes) / 1024))) KB"
    }
}

/// Words for the Sign in with Apple card and for closing a sign-in.
public enum AppleWording {
    public static let removeOnPhone = "To finish, open Settings on this iPhone, tap your name, Sign in with Apple, Yamin, then Stop Using Apple Account."

    public static func description(linked: Bool) -> String {
        linked
            ? "Your Apple Account signs you in to Yamin. Unlinking does not sign this phone out."
            : "Link your Apple Account to sign in to Yamin with it. Hide My Email works here."
    }

    public static func account(_ email: String?) -> String {
        guard let email, !email.isEmpty else { return "Apple Account" }
        return email
    }

    /// What the sign-in screen shows after a sign-in is turned off: the
    /// server's sentence, and what is left to do when Apple was not told.
    public static func closed(_ receipt: DeletionReceipt) -> String {
        guard let apple = receipt.apple, apple.unlinked, !apple.revokedAtApple else { return receipt.detail }
        return receipt.detail + " Apple was not told. " + removeOnPhone
    }
}

/// The name on the icon and in the app. The server, the web app and the Mac
/// helper still say Jarvis; a private line named "Ask Jarvis" is shown as
/// "Ask Yamin" until that server string changes.
public enum ProductName {
    public static let name = "Yamin"

    public static func conversationTitle(_ name: String, direct: Bool) -> String {
        if direct && name == "Ask Jarvis" { return "Ask Yamin" }
        return name
    }
}

/// The line under "Yamin" on the sign-in screen: only the ways in that this
/// server offers the phone.
public enum SignInWording {
    /// Shown alone, with no button, when the server offers neither Google
    /// nor Apple.
    public static let none = "This server has no sign-in for the iPhone app."

    public static func subtitle(_ methods: AuthMethods) -> String {
        var services: [String] = []
        if methods.google { services.append("Google") }
        if methods.apple { services.append("Apple") }
        if services.isEmpty { return none }
        return "Continue with " + services.joined(separator: " or ") + "."
    }
}

/// What the sign-in screen draws for what a Jarvis offers. The screen reads
/// this and nothing else, so a way in the server does not offer has no
/// button. The operator passphrase is never here: the server does not sign
/// a phone in on it (app/devices.py).
public struct SignInChoices: Equatable {
    public var google: Bool
    public var apple: Bool

    public init(_ methods: AuthMethods) {
        google = methods.google
        apple = methods.apple
    }

    /// The titles of the sign-in buttons, top to bottom. Empty when this
    /// Jarvis offers the phone no way in: the screen then shows
    /// `SignInWording.none` and no button.
    public var controls: [String] {
        var out: [String] = []
        if google { out.append("Continue with Google") }
        if apple { out.append("Continue with Apple") }
        return out
    }
}

/// Words for confirming a deletion with a fresh sign-in.
public enum ConfirmWording {
    public static let google = "Confirm with Google"
    public static let apple = "Confirm with Apple"

    /// Under the confirm buttons: what a tap does, in order.
    public static func explanation(_ purpose: ConfirmationPurpose) -> String {
        let first = "You sign in again to confirm it is you. Nothing is changed until you do. "
        switch purpose {
        case .accountDeletion: return first + "Once you have, your sign-in is turned off."
        case .selfDeletion: return first + "Once you have, your account is deleted and the messages you wrote are deleted. The team’s leads, tasks, and other people’s messages stay."
        case .teamDeletion: return first + "Once you have, the team is deleted."
        }
    }

    /// In place of the buttons when this Jarvis has neither sign-in. The
    /// server takes no other confirmation.
    public static let none = "This server has no Google or Apple sign-in to confirm with, so this is not available."

    /// The sheet came back with nothing the app can use. The server's own
    /// sentence for the same thing (app/reauth.py).
    public static let googleFailed = "Google did not confirm it was you. Nothing was changed. Try again."

    /// The server named a confirmation page that is not on its own address.
    public static let notThisJarvis = "This server sent a confirmation page that is not its own. Nothing was opened and nothing was changed."
}

/// Which fresh sign-ins a deletion can be confirmed with: the ones this
/// Jarvis has. The settings cards read this and nothing else, so a
/// confirmation the server would turn away has no button.
public struct ConfirmChoices: Equatable {
    public var google: Bool
    public var apple: Bool

    /// `googleOffered` is `AuthMethods.google`; `link` is the person's
    /// `AppleLink`, whose `enabled` says the server has Sign in with Apple.
    /// Whether an Apple Account is linked is not read: the server refuses an
    /// Apple Account that is not the person's, in its own words.
    public init(googleOffered: Bool, apple link: AppleLink) {
        google = googleOffered
        apple = link.enabled
    }

    /// The titles of the confirm buttons, top to bottom.
    public var controls: [String] {
        var out: [String] = []
        if google { out.append(ConfirmWording.google) }
        if apple { out.append(ConfirmWording.apple) }
        return out
    }
}

/// A run of message text: plain words, or an @mention.
public struct MentionRun: Equatable {
    public var text: String
    public var isMention: Bool
    /// The mention names the person reading.
    public var isSelf: Bool
}

/// One unbreakable word of a message: its pieces (plain text and mentions,
/// with nothing between them), and what separated it from the word before.
public struct MentionWord: Equatable, Identifiable {
    public var id: Int
    public var pieces: [MentionRun]
    /// Blanks before it on its own line. A tab counts as four.
    public var spacesBefore: Int
    /// Line breaks before it: 0 on the same line, 1 on the next, 2 after
    /// one empty line.
    public var breaksBefore: Int

    public var hasMention: Bool { pieces.contains { $0.isMention } }
}

public enum Mentions {
    /// Splits text on @Name for the names given. A name only counts when it
    /// is not part of an address or a longer word, as on the web.
    public static func runs(_ text: String, names: [String], selfNames: [String] = []) -> [MentionRun] {
        let wanted = Array(Set(names.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }))
            .sorted { $0.count > $1.count }
        guard !wanted.isEmpty, text.contains("@") else { return [MentionRun(text: text, isMention: false, isSelf: false)] }
        let alternatives = wanted.map(NSRegularExpression.escapedPattern(for:)).joined(separator: "|")
        guard let pattern = try? NSRegularExpression(
            pattern: "(?<![\\w@.])@(\(alternatives))(?![\\w-])", options: [.caseInsensitive]) else {
            return [MentionRun(text: text, isMention: false, isSelf: false)]
        }
        let own = Set(selfNames.map { $0.lowercased() })
        let whole = text as NSString
        var runs: [MentionRun] = []
        var at = 0
        for match in pattern.matches(in: text, range: NSRange(location: 0, length: whole.length)) {
            if match.range.location > at {
                runs.append(MentionRun(
                    text: whole.substring(with: NSRange(location: at, length: match.range.location - at)),
                    isMention: false, isSelf: false))
            }
            let name = whole.substring(with: match.range(at: 1)).lowercased()
            runs.append(MentionRun(text: whole.substring(with: match.range), isMention: true, isSelf: own.contains(name)))
            at = match.range.location + match.range.length
        }
        if at < whole.length {
            runs.append(MentionRun(text: whole.substring(from: at), isMention: false, isSelf: false))
        }
        return runs
    }

    /// The same text cut into words, for a bubble that draws each @mention
    /// as a chip and so has to lay the words out itself. A word is whatever
    /// stands between blanks, and is never broken: "@Dana," is one word of
    /// two pieces, the mention and the comma. Each word carries the blanks
    /// and line breaks that came before it, so the bubble can keep them the
    /// way the web's `white-space: pre-wrap` does.
    public static func words(_ text: String, names: [String], selfNames: [String] = []) -> [MentionWord] {
        var words: [MentionWord] = []
        var pieces: [MentionRun] = []
        var plain = ""
        var spaces = 0
        var breaks = 0

        func endPiece() {
            guard !plain.isEmpty else { return }
            pieces.append(MentionRun(text: plain, isMention: false, isSelf: false))
            plain = ""
        }
        func endWord() {
            endPiece()
            guard !pieces.isEmpty else { return }
            words.append(MentionWord(id: words.count, pieces: pieces, spacesBefore: spaces, breaksBefore: breaks))
            pieces = []
            spaces = 0
            breaks = 0
        }

        for run in runs(text, names: names, selfNames: selfNames) {
            if run.isMention {
                endPiece()
                pieces.append(run)
                continue
            }
            for character in run.text {
                if character.isNewline {
                    endWord()
                    breaks += 1
                    spaces = 0
                } else if character == "\t" {
                    endWord()
                    spaces += 4
                } else if character.isWhitespace {
                    endWord()
                    spaces += 1
                } else {
                    plain.append(character)
                }
            }
        }
        endWord()
        return words
    }

    /// The @word being typed at the end of the draft, if there is one:
    /// "ask @da" → "da". Nil when the draft does not end in a mention.
    public static func query(in draft: String) -> String? {
        guard let at = draft.lastIndex(of: "@") else { return nil }
        let word = draft[draft.index(after: at)...]
        if word.contains(where: { $0.isWhitespace || $0 == "@" }) { return nil }
        if at != draft.startIndex {
            let before = draft[draft.index(before: at)]
            guard before.isWhitespace || before == "(" else { return nil }
        }
        return String(word)
    }

    /// The draft with the @word being typed replaced by "@Name ".
    public static func complete(_ draft: String, with name: String) -> String {
        guard query(in: draft) != nil, let at = draft.lastIndex(of: "@") else { return draft }
        return String(draft[..<at]) + "@\(name) "
    }

    /// Up to six names any of whose words starts with the query.
    public static func matches<T>(_ query: String, in people: [T], name: (T) -> String) -> [T] {
        let wanted = query.lowercased()
        return Array(people.filter { person in
            let full = name(person).lowercased()
            if wanted.isEmpty { return true }
            return full.hasPrefix(wanted) || full.split(whereSeparator: { $0.isWhitespace }).contains { $0.hasPrefix(wanted) }
        }.prefix(6))
    }
}
