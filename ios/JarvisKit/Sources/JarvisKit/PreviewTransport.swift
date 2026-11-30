#if DEBUG
import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Answers the client from the invented fixtures, with no network: SwiftUI
/// previews run the real client and the real screens against the same rows
/// the web reference screenshots show (ios/reference/web). Debug builds only.
public final class PreviewTransport: HTTPTransport, @unchecked Sendable {
    public enum Scenario: Sendable {
        case owner
        case member
        /// Signed in, with nothing anywhere: every list and thread is empty.
        case empty
        /// Not signed in: every signed-in route answers 401.
        case signedOut
        /// The owner, with a long name and enough channels to fill the drawer.
        case crowded
    }

    /// The zone every preview renders in, and the zone the web reference
    /// screenshots are taken in (ios/reference/web/capture.mjs).
    public static let timeZone = TimeZone(identifier: "America/Chicago") ?? TimeZone(secondsFromGMT: -6 * 3600)!

    /// Pins the app's clock to `timeZone`, so a preview shows the same times
    /// and the same "today" on any machine. Call it before the first screen.
    public static func pinTimeZone() {
        JarvisFormat.timeZone = timeZone
    }

    private let scenario: Scenario
    private let now: Date

    public init(_ scenario: Scenario = .owner, now: Date = Date()) {
        self.scenario = scenario
        self.now = now
    }

    /// A client already pointed at a made-up address, with Ask allowed.
    public static func client(_ scenario: Scenario = .owner, now: Date = Date()) -> JarvisClient {
        let client = JarvisClient(transport: PreviewTransport(scenario, now: now), aiConsent: true)
        try? client.useOrigin("https://jarvis.example")
        return client
    }

    /// Who is signed in under a scenario, as /api/session answers it.
    public static func session(_ scenario: Scenario = .owner) -> SessionInfo? {
        let source: String?
        switch scenario {
        case .signedOut: source = nil
        case .member: source = PreviewFixtures.member["/api/session"]
        case .owner, .empty: source = PreviewFixtures.owner["/api/session"]
        case .crowded: source = Self.longDisplayName(PreviewFixtures.owner["/api/session"] ?? "")
        }
        return source.flatMap { try? JSONDecoder().decode(SessionInfo.self, from: Data($0.utf8)) }
    }

    public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let method = request.httpMethod ?? "GET"
        let path = request.url?.path ?? "/"
        let key = request.url?.query.map { "\(path)?\($0)" } ?? path

        if method == "GET", let body = answer(key: key, path: path, query: request.url?.query) {
            var text = resolve(body)
            if path == "/api/tasks", let status = Self.queryValue("status", query: request.url?.query) {
                text = Self.tasks(text, status: status)
            }
            if scenario == .crowded, path == "/api/session" {
                text = Self.longDisplayName(text)
            }
            if scenario == .crowded, path == "/api/threads" {
                text = Self.extraChannels(text)
            }
            return (Data(text.utf8), response(request, 200))
        }
        if method == "GET", scenario == .signedOut {
            return (Data(#"{"detail":"Not authenticated."}"#.utf8), response(request, 401))
        }
        if method == "POST", path.hasSuffix("/read") {
            return (Data(#"{"ok":true}"#.utf8), response(request, 200))
        }
        if method == "POST", let (status, body) = deletionAnswer(request, path: path) {
            return (Data(body.utf8), response(request, status))
        }
        return (Data(#"{"detail":"The preview has no \#(method) \#(path)."}"#.utf8), response(request, 404))
    }

    public func stream(_ request: URLRequest) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                for line in PreviewFixtures.chat.split(separator: "\n") {
                    try? await Task.sleep(nanoseconds: 150_000_000)
                    if Task.isCancelled { break }
                    continuation.yield(Data((line + "\n").utf8))
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private static let open = ["/api/auth/methods"]

    /// What the signed-out preview offers, read from the fixture with no request.
    func offeredMethods() -> AuthMethods {
        let raw = resolve(PreviewFixtures.owner["/api/auth/methods"] ?? "")
        return (try? JSONDecoder().decode(AuthMethods.self, from: Data(raw.utf8)))
            ?? AuthMethods(passphrase: false, google: true, apple: true)
    }

    private func answer(key: String, path: String, query: String?) -> String? {
        func pick(_ table: [String: String]) -> String? {
            if let exact = table[key] ?? table[path] { return exact }
            // A page adds limit, after, or before. The fixture is keyed by thread.
            if path == "/api/chat/history", let id = Self.queryValue("thread_id", query: query) {
                return table["/api/chat/history?thread_id=\(id)"]
            }
            return nil
        }
        switch scenario {
        case .signedOut:
            return Self.open.contains(path) ? PreviewFixtures.owner[path] : nil
        case .owner, .crowded:
            return pick(PreviewFixtures.owner)
        case .member:
            return pick(PreviewFixtures.member) ?? pick(PreviewFixtures.owner)
        case .empty:
            return Self.empty[path] ?? (path == "/api/chat/history" ? Self.emptyHistory : nil)
                ?? pick(PreviewFixtures.owner)
        }
    }

    /// A name long enough that the drawer footer has to ellipsize it.
    static let longOwnerName = "Spencer Huck of Whitfield Brokerage"

    private static func longDisplayName(_ json: String) -> String {
        json.replacingOccurrences(of: "\"Dana Whitfield\"", with: "\"\(longOwnerName)\"")
    }

    /// Channels past the fold, including the address from the overlap report
    /// and one name longer than the drawer row.
    private static let extraChannelNames = [
        "212 E 24th St",
        "The Whitfield Building at 400 North Michigan Avenue, Chicago",
        "88 Harbor Point",
        "14 Sycamore Court",
        "901 Lake Shore Drive",
        "55 West Elm, Unit 12B",
        "The Alder Annex at 128 Alder Avenue South",
        "3 Marsh Lane",
        "440 North Clark",
        "18 Prairie View",
        "77 East Chestnut",
        "2100 Lincoln Park West",
        "9 Old Orchard",
        "600 West Chicago Avenue, Suite 400",
        "12 Division Street",
        "301 East Erie",
        "48 Astor Street",
        "1500 North State Parkway",
    ]

    private static func extraChannels(_ json: String) -> String {
        guard let data = json.data(using: .utf8),
            var root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            var threads = root["threads"] as? [[String: Any]]
        else { return json }
        for (index, name) in extraChannelNames.enumerated() {
            threads.append([
                "thread_id": "ch-extra-\(index)",
                "name": name,
                "created_by": "user",
                "archived": false,
                "is_direct": false,
                "preview": "",
                "unread": false,
            ])
        }
        root["threads"] = threads
        guard let out = try? JSONSerialization.data(withJSONObject: root),
            let text = String(data: out, encoding: .utf8)
        else { return json }
        return text
    }

    private static func queryValue(_ name: String, query: String?) -> String? {
        guard let query else { return nil }
        for piece in query.split(separator: "&") {
            let parts = piece.split(separator: "=", maxSplits: 1).map(String.init)
            if parts.count == 2, parts[0] == name {
                return parts[1].removingPercentEncoding ?? parts[1]
            }
        }
        return nil
    }

    /// Drops tasks the Open or Done tab did not ask for. The full fixture is
    /// what a request with no status gets.
    private static func tasks(_ json: String, status: String) -> String {
        guard var root = try? JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any],
              let rows = root["tasks"] as? [[String: Any]] else { return json }
        let wanted = Set(status.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) })
        root["tasks"] = rows.filter { wanted.contains($0["status"] as? String ?? "open") }
        guard let data = try? JSONSerialization.data(withJSONObject: root),
              let text = String(data: data, encoding: .utf8) else { return json }
        return text
    }

    // MARK: Deletions

    /// The phrase and nonce the stubbed team deletion asks for.
    static let teamPhrase = "delete whitfield"
    static let teamNonce = "preview-nonce-0001"
    static let selfPhrase = "delete my account"
    static let selfNonce = "preview-self-nonce"

    /// Answers the two deletions, and the two calls that prepare them, in
    /// the server's words (app/main.py, app/reauth.py, app/tenant_delete.py),
    /// so Settings draws its deletion cards as a tenant would. A fresh
    /// sign-in is taken on trust: any Google proof or Apple token in the
    /// body counts. Nothing is kept, so a deletion answered here deleted
    /// nothing. Nil for any other path.
    private func deletionAnswer(_ request: URLRequest, path: String) -> (Int, String)? {
        let paths = [
            "/api/account/confirm/google", "/api/account/deletion-request",
            "/api/account/self-deletion/challenge", "/api/account/self-deletion",
            "/api/account/tenant-deletion/challenge", "/api/account/tenant-deletion",
        ]
        guard paths.contains(path) else { return nil }
        func refuse(_ status: Int, _ sentence: String) -> (Int, String) {
            (status, #"{"detail":"\#(sentence)"}"#)
        }
        if scenario == .signedOut { return refuse(401, "Not authenticated.") }
        let owner = scenario != .member
        let ownerOnly = refuse(403, "Only the account owner can do that.")
        let sent = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        func text(_ key: String) -> String { sent[key] as? String ?? "" }
        var confirmed: String? {
            if !text("apple_identity_token").isEmpty && !text("apple_nonce").isEmpty {
                return #"{"by":"apple","sign_in_time_checked":true}"#
            }
            if !text("google_proof").isEmpty { return #"{"by":"google","sign_in_time_checked":true}"# }
            return nil
        }
        let unconfirmed = refuse(422, "Confirm with Google or with Apple first.")

        switch path {
        case "/api/account/confirm/google":
            guard let purpose = ConfirmationPurpose(rawValue: text("purpose")) else {
                return refuse(422, "purpose must be account-deletion, self-deletion, or team-deletion.")
            }
            if purpose == .teamDeletion && !owner { return ownerOnly }
            if purpose == .selfDeletion && owner {
                return refuse(403, "You own this team, so deleting only your account is refused. Nothing was deleted.")
            }
            let host = request.url?.host ?? "jarvis.example"
            return (200, #"{"start_url":"https://\#(host)\#(GoogleConfirmation.path)?ticket=preview-ticket","expires_in":120}"#)
        case "/api/account/deletion-request":
            guard text("confirm") == AIDisclosure.confirmPhrase else {
                return refuse(422, "Type request-account-deletion to confirm. This turns off sign-in. It does not delete leads, tasks, or messages.")
            }
            guard let confirmed else { return unconfirmed }
            let person = Self.session(scenario)?.personKey ?? "dana"
            return (200, #"{"ok":true,"deleted":false,"deactivated":true,"deletion":"pending","person_key":"\#(person)","request_id":"adr_preview","apple":null,"confirmed_with":\#(confirmed),"detail":"Sign-in is turned off and a deletion request is recorded. Leads, tasks, and messages were not deleted."}"#)
        case "/api/account/self-deletion/challenge":
            if owner {
                return refuse(403, "You own this team, so deleting only your account is refused. Nothing was deleted.")
            }
            return (200, Self.selfDeletion)
        case "/api/account/self-deletion":
            if owner {
                return refuse(403, "You own this team, so deleting only your account is refused. Nothing was deleted.")
            }
            if request.value(forHTTPHeaderField: "X-Jarvis-Confirm") != "delete-my-account" {
                return refuse(403, "Missing confirmation header. Nothing was deleted.")
            }
            if text("confirm") != Self.selfPhrase { return refuse(422, "Type delete my account exactly. Nothing was deleted.") }
            guard let confirmed else { return unconfirmed }
            if text("nonce") != Self.selfNonce {
                return refuse(409, "That confirmation has already been used or has expired. Nothing was deleted.")
            }
            return (200, #"{"ok":true,"action":"account-deleted","deleted":true,"removed":["account","ask_line"],"still_exists":["Leads and tasks stay with the team.","Other people's channel messages stay, including replies to yours."],"apple":null,"confirmed_with":\#(confirmed),"detail":"Your account, the personal data stored for you, and the messages you wrote on this team were deleted. Leads, tasks, and other people's messages were not deleted."}"#)
        case "/api/account/tenant-deletion/challenge":
            return owner ? (200, Self.teamDeletion) : ownerOnly
        default:
            if !owner { return ownerOnly }
            if request.value(forHTTPHeaderField: "X-Jarvis-Confirm") != "delete-tenant" {
                return refuse(403, "Missing confirmation header. Nothing was deleted.")
            }
            if text("confirm") != Self.teamPhrase { return refuse(422, "Type the tenant phrase exactly. Nothing was deleted.") }
            guard let confirmed else { return unconfirmed }
            if text("nonce") != Self.teamNonce {
                return refuse(409, "That confirmation has already been used or has expired. Nothing was deleted.")
            }
            return (200, #"{"ok":true,"action":"team-deleted","deleted_local":true,"sign_in_blocked":true,"removed":["accounts","leads","tasks","threads"],"still_exists":["The Gmail mailbox was not deleted or disconnected at Google. Tokens stored by this app are removed; mail already sent is still in that mailbox.","A closure marker stays so sign-in remains off. It has no leads or messages."],"confirmed_with":\#(confirmed),"detail":"This team's records stored by this Yamin were deleted, and sign-in is off. The list of what still exists is in still_exists. This is not a deletion of the Gmail mailbox, backups, or another tenant."}"#)
        }
    }

    private static let selfDeletion = #"{"action":"delete-my-account","phrase":"\#(selfPhrase)","removes":["Your sign-in on this team","Your Apple link and this app's copy of your own Google connection","Saved website logins, the browser profile, and synced iMessages","Your private Ask conversation and the files attached to it","Channel and chat messages you wrote, and the files attached to them","This phone's saved sign-in for this team"],"not_removed":["Leads and tasks stay with the team.","Other people's channel messages stay, including replies to yours.","The team's shared Google mailbox is not disconnected.","Prompts already sent to the language-model provider are not deleted."],"nonce":"\#(selfNonce)","expires_in":600}"#

    private static let teamDeletion = #"{"action":"delete-team","slug":"whitfield","phrase":"\#(teamPhrase)","removes":["Every person's sign-in on this team","Leads, contact history, and the import send log stored here","Tasks and digest records stored here","Channels, messages, and files stored for this team","This app's copies of Google tokens, saved site logins, and iMessage text","The activity feed and follow-up schedules stored here"],"not_removed":["The Gmail mailbox was not deleted or disconnected at Google. Tokens stored by this app are removed; mail already sent is still in that mailbox.","Backups, host environment files, and prompts already sent to Anthropic are not deleted by this action.","A closure marker stays so sign-in remains off. It has no leads or messages."],"nonce":"\#(teamNonce)","expires_in":600}"#

    private static let emptyHistory = #"{"messages":[],"count":0,"last_id":0,"jarvis_answering":[]}"#

    private static let empty: [String: String] = [
        "/api/threads": #"{"threads":[{"thread_id":"direct-dana","name":"Ask Jarvis","is_direct":true,"archived":false}],"categories":[],"jarvis_replies":"mention","bodies_visible":true}"#,
        "/api/feed": #"{"events":[]}"#,
        "/api/feed/summary": #"{"total":0,"counts":{}}"#,
        "/api/approvals": #"{"approvals":[]}"#,
        "/api/inbox": #"{"status":"connected","mailbox":"yamin@whitfield.example","unread":0,"messages":[]}"#,
        "/api/tasks": #"{"tasks":[],"counts":{"open":0,"in_progress":0,"done":0,"stale":0,"overdue":0},"source":"store","bodies_visible":true}"#,
        "/api/leads": #"{"leads":[],"count":0,"source":"store","tabs":[],"today":"@@DAY:0@@"}"#,
        "/api/google/connection": #"{"status":"disconnected"}"#,
        "/api/browser/logins": #"{"logins":[]}"#,
        "/api/imessage/status": #"{"devices":[],"messages":0,"retention_days":30,"mac_app":true}"#,
    ]

    private func response(_ request: URLRequest, _ status: Int) -> HTTPURLResponse {
        HTTPURLResponse(
            url: request.url ?? URL(string: "https://jarvis.example/")!, statusCode: status,
            httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
    }

    /// Fills in the fixture clock: @@AGO:minutes@@ is an ISO time that long
    /// ago, @@DAY:offset@@ the calendar day that many days from today, and
    /// "@@TS:seconds@@" (with its quotes) a Unix time.
    func resolve(_ text: String) -> String {
        var out = ""
        var rest = Substring(text)
        while let open = rest.range(of: "@@") {
            guard let close = rest[open.upperBound...].range(of: "@@") else { break }
            let token = rest[open.upperBound..<close.lowerBound]
            let pieces = token.split(separator: ":", maxSplits: 1)
            guard pieces.count == 2, let value = Double(pieces[1]) else {
                out += rest[..<open.upperBound]
                rest = rest[open.upperBound...]
                continue
            }
            out += rest[..<open.lowerBound]
            rest = rest[close.upperBound...]
            switch pieces[0] {
            case "AGO":
                out += Self.iso(now.addingTimeInterval(-value * 60))
            case "DAY":
                out += Self.day(Int(value), from: now)
            case "TS":
                if out.hasSuffix("\""), rest.hasPrefix("\"") {
                    out.removeLast()
                    rest = rest.dropFirst()
                }
                out += String(Int(now.timeIntervalSince1970 - value))
            default:
                out += "@@\(token)@@"
            }
        }
        return out + rest
    }

    /// Counted in calendar days, not in 24-hour steps: the day a clock
    /// change makes 23 or 25 hours long is still one day.
    private static func day(_ offset: Int, from now: Date) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = JarvisFormat.timeZone
        return JarvisFormat.dayString(calendar.date(byAdding: .day, value: offset, to: now) ?? now)
    }

    private static func iso(_ date: Date) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let p = calendar.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        return String(
            format: "%04d-%02d-%02dT%02d:%02d:%02d.000000+00:00",
            p.year ?? 0, p.month ?? 0, p.day ?? 0, p.hour ?? 0, p.minute ?? 0, p.second ?? 0)
    }
}
#endif
