import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Whether a Google sign-in will show the account chooser. The sheet has to
/// be private, Google has to be asked for `select_account`, and the request
/// must not name an address. A cookie for one Gmail account is not a choice.
public enum GoogleAccountChoice {
    public static func willAsk(ephemeral: Bool, prompt: String?, loginHint: String?) -> Bool {
        guard ephemeral else { return false }
        if let loginHint, !loginHint.isEmpty { return false }
        return (prompt ?? "").split(separator: " ").contains("select_account")
    }
}

public protocol HTTPTransport {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
    func stream(_ request: URLRequest) -> AsyncThrowingStream<Data, Error>
}

public extension HTTPTransport {
    func stream(_ request: URLRequest) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (data, response) = try await send(request)
                    guard (200..<300).contains(response.statusCode) else {
                        continuation.finish(throwing: JarvisError.http(response.statusCode, APIDecoding.message(from: data, status: response.statusCode)))
                        return
                    }
                    continuation.yield(data)
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}

public final class URLSessionTransport: HTTPTransport {
    private let session: URLSession

    public init() {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieAcceptPolicy = .never
        config.timeoutIntervalForRequest = 60
        session = URLSession(configuration: config)
    }

    public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw JarvisError.badResponse }
        return (data, http)
    }

    public func stream(_ request: URLRequest) -> AsyncThrowingStream<Data, Error> {
        #if os(Linux)
        // FoundationNetworking on Linux has no URLSession.bytes. The iOS build
        // yields each NDJSON line as it arrives. Tests feed the parser chunks.
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (data, response) = try await send(request)
                    guard (200..<300).contains(response.statusCode) else {
                        continuation.finish(throwing: JarvisError.http(response.statusCode, APIDecoding.message(from: data, status: response.statusCode)))
                        return
                    }
                    continuation.yield(data)
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
        #else
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, response) = try await session.bytes(for: request)
                    guard let http = response as? HTTPURLResponse else {
                        continuation.finish(throwing: JarvisError.badResponse)
                        return
                    }
                    if !(200..<300).contains(http.statusCode) {
                        var collected = Data()
                        for try await byte in bytes { collected.append(byte) }
                        continuation.finish(throwing: JarvisError.http(http.statusCode, APIDecoding.message(from: collected, status: http.statusCode)))
                        return
                    }
                    var chunk = Data()
                    for try await byte in bytes {
                        try Task.checkCancellation()
                        chunk.append(byte)
                        if byte == 10 {
                            continuation.yield(chunk)
                            chunk.removeAll(keepingCapacity: true)
                        }
                    }
                    if !chunk.isEmpty { continuation.yield(chunk) }
                    continuation.finish()
                } catch is CancellationError {
                    continuation.finish(throwing: CancellationError())
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
        #endif
    }
}

enum APIDecoding {
    static func message(from data: Data, status: Int) -> String {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return "The server answered \(status)."
        }
        if let text = obj["detail"] as? String, !text.isEmpty { return text }
        if let rows = obj["detail"] as? [[String: Any]] {
            let msgs = rows.compactMap { $0["msg"] as? String }
            if let first = msgs.first { return first }
        }
        if let text = obj["error"] as? String, !text.isEmpty { return text }
        return "The server answered \(status)."
    }

    static func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        do { return try JSONDecoder().decode(T.self, from: data) }
        catch { throw JarvisError.badResponse }
    }
}

struct NDJSONParser {
    private var buffer = ""

    mutating func feed(_ data: Data) -> [ChatEvent] {
        buffer += String(decoding: data, as: UTF8.self)
        var events: [ChatEvent] = []
        while let range = buffer.range(of: "\n") {
            let line = String(buffer[..<range.lowerBound])
            buffer.removeSubrange(..<range.upperBound)
            if let event = ChatEvent.parse(line) { events.append(event) }
        }
        return events
    }

    mutating func finish() -> [ChatEvent] {
        let rest = buffer
        buffer = ""
        if let event = ChatEvent.parse(rest) { return [event] }
        return []
    }
}

/// Talks to one tenant.
///
/// The session is the phone's bearer tokens (app/devices.py), which a
/// person gets by signing in with Google through the system sign-in sheet
/// or with Apple.
///
/// Given a `SessionStore`, the client keeps the session there: it saves on
/// sign-in and whenever the server rotates the tokens, `restoreSession()`
/// puts it back on the next launch, and it is removed on sign-out, when the
/// address changes, and the moment the server answers 401. Without a store
/// the session lasts as long as the process.
///
/// Refresh is serialised: the server spends a refresh token once, so two
/// overlapping launch checks must share one trade rather than racing and
/// signing the phone out.
public final class JarvisClient {
    /// Where /app/start sends the one-time code. The server's default
    /// APP_MOBILE_REDIRECTS, and the app's URL scheme.
    public static let appRedirect = "jarvis://auth"
    public static let appCallbackScheme = "jarvis"

    private let transport: HTTPTransport
    private var tokens: AppTokens?
    private var tokensExpire: Date?
    private let store: SessionStore?
    private let refreshSerializer = RefreshSerializer()
    /// What the store holds, as far as this client knows, so an answer that
    /// changes nothing is not written again.
    private var stored: SavedSession?
    public private(set) var origin: TenantOrigin?
    public var aiConsent: Bool

    /// Set when the store refused a read, a save or a delete: the session
    /// then lives in memory only (or, after a failed delete, may still be
    /// in the store). Names the operation and the status, never a credential.
    public private(set) var sessionStoreError: String?
    /// How many times the store has refused. A canary for the line above.
    public private(set) var sessionStoreFailures = 0

    public init(transport: HTTPTransport, aiConsent: Bool = false, sessionStore: SessionStore? = nil) {
        self.transport = transport
        self.aiConsent = aiConsent
        self.store = sessionStore
    }

    public func useOrigin(_ raw: String) throws {
        switch TenantOrigin.parse(raw) {
        case .failure(let error):
            throw error
        case .success(let next):
            if let origin, origin.host != next.host {
                // Another tenant: nothing issued by the old one goes with us,
                // in memory or in the store.
                endSession()
            }
            origin = next
        }
    }

    public func clearOrigin() {
        endSession()
        origin = nil
    }

    /// True when the client holds tokens to sign requests with. Whether
    /// the server still honours them is only known by asking (`session()`).
    public var hasSession: Bool { tokens != nil }

    /// Who the restored tokens say is signed in, before `/api/session`
    /// answers. Used when launch cannot reach the server: the shell can
    /// open on this rather than treating a network failure as a sign-out.
    public func restoredSession() -> SessionInfo? {
        guard let tokens else { return nil }
        return SessionInfo(
            ok: true, authenticated: true, personKey: tokens.personKey,
            role: tokens.role, displayName: nil, features: nil)
    }

    // MARK: Staying signed in

    /// Puts back the session the store kept, if it belongs to this address.
    /// One kept for another address, or one that holds no tokens, is
    /// deleted, not used. Call it once the address is known, then ask
    /// `session()` whether the server still honours it. Returns whether
    /// there is now a session to try.
    @discardableResult
    public func restoreSession() -> Bool {
        guard let store, !hasSession else { return hasSession }
        let saved: SavedSession?
        do {
            saved = try store.load()
        } catch {
            storeFailed(error)
            // Unreadable data cannot sign a request, and must not be read
            // again. A Keychain read that failed for another reason (the
            // item was briefly unavailable) leaves the saved session alone
            // so the next launch can try it.
            if (error as? SessionStoreError) == .unreadable {
                do { try store.clear() } catch { storeFailed(error) }
            }
            return false
        }
        guard let saved else { return false }
        guard saved.host == origin?.host, !saved.isEmpty else {
            do { try store.clear() } catch { storeFailed(error) }
            return false
        }
        tokens = saved.tokens
        tokensExpire = saved.tokensExpire ?? .distantPast
        stored = saved
        return true
    }

    /// Forgets the session here and in the store, without telling the
    /// server. What sign-out, a 401 and a change of address all end in.
    public func endSession() {
        tokens = nil
        tokensExpire = nil
        stored = nil
        guard let store else { return }
        do { try store.clear() } catch { storeFailed(error) }
    }

    /// Writes the session as it now stands to the store.
    private func persist() {
        guard let store, let host = origin?.host else { return }
        let next = SavedSession(host: host, tokens: tokens, tokensExpire: tokensExpire)
        guard next != stored else { return }
        do {
            if next.isEmpty {
                try store.clear()
                stored = nil
            } else {
                try store.save(next)
                stored = next
            }
        } catch {
            storeFailed(error)
        }
    }

    private func storeFailed(_ error: Error) {
        sessionStoreFailures += 1
        sessionStoreError = (error as? SessionStoreError)?.description ?? "The session store failed"
        NSLog("JarvisKit: %@ (failure %d)", sessionStoreError ?? "", sessionStoreFailures)
    }

    // MARK: Sign-in

    #if DEBUG
    /// The sign-in methods the preview fixture answers, without a request.
    /// Nil for a live client. The signed-out preview draws from this so the
    /// screen is not blank while a task is still starting.
    public func previewAuthMethods() -> AuthMethods? {
        (transport as? PreviewTransport)?.offeredMethods()
    }
    #endif

    /// What this address offers the phone. When the answer cannot be read,
    /// the Google button is shown and the Apple one is not.
    public func authMethods() async -> AuthMethods {
        guard let data = try? await send(method: "GET", path: "/api/auth/methods"),
              let methods = try? APIDecoding.decode(AuthMethods.self, from: data) else {
            return AuthMethods()
        }
        return methods
    }

    /// The page to open in the system sign-in sheet. It sends the person to
    /// Google to choose an account and comes back to `appRedirect` with a
    /// one-time code. A cookie left in the sheet from last time is not a
    /// sign-in.
    public func appStartURL(challenge: String) throws -> URL {
        guard let origin else { throw JarvisError.noOrigin }
        return origin.endpoint("/app/start", query: [
            URLQueryItem(name: "challenge", value: challenge),
            URLQueryItem(name: "redirect", value: Self.appRedirect),
        ])
    }

    /// Trades the one-time code for this phone's tokens. The code only trades
    /// with the verifier whose challenge started the sign-in, and only once.
    public func exchange(code: String, verifier: String, deviceName: String) async throws {
        let body = try Self.json([
            "code": code,
            "verifier": verifier,
            "device_name": deviceName.isEmpty ? "iPhone" : deviceName,
            "platform": "ios",
        ])
        let data = try await send(method: "POST", path: "/api/app/exchange", body: body)
        adopt(try APIDecoding.decode(AppTokens.self, from: data))
    }

    // MARK: Sign in with Apple

    /// A one-time nonce for one Apple sign-in. Ask for a new one each time.
    public func appleNonce() async throws -> AppleNonce {
        let data = try await send(method: "POST", path: "/api/app/apple/nonce")
        struct Box: Decodable { var nonce: String }
        return AppleNonce(nonce: try APIDecoding.decode(Box.self, from: data).nonce)
    }

    private static func appleBody(_ credential: AppleCredential, _ nonce: AppleNonce) -> [String: Any] {
        var body: [String: Any] = ["identity_token": credential.identityToken, "nonce": nonce.nonce]
        if let code = credential.authorizationCode, !code.isEmpty { body["authorization_code"] = code }
        return body
    }

    /// Trades Apple's identity token for this phone's tokens. The server
    /// checks the token with Apple's keys and decides who it is.
    public func signInWithApple(_ credential: AppleCredential, nonce: AppleNonce, deviceName: String) async throws {
        var body = Self.appleBody(credential, nonce)
        body["device_name"] = deviceName.isEmpty ? "iPhone" : deviceName
        body["platform"] = "ios"
        let data = try await send(method: "POST", path: "/api/app/apple", body: try Self.json(body))
        adopt(try APIDecoding.decode(AppTokens.self, from: data))
    }

    public func appleLink() async throws -> AppleLink {
        let data = try await send(method: "GET", path: "/api/apple/link")
        return try APIDecoding.decode(AppleLink.self, from: data)
    }

    /// Links this Apple Account to the signed-in person.
    public func linkApple(_ credential: AppleCredential, nonce: AppleNonce) async throws -> AppleLink {
        let data = try await send(method: "POST", path: "/api/apple/link", body: try Self.json(Self.appleBody(credential, nonce)))
        return try APIDecoding.decode(AppleLink.self, from: data)
    }

    public func unlinkApple() async throws -> AppleUnlink {
        let data = try await send(method: "DELETE", path: "/api/apple/link")
        return try APIDecoding.decode(AppleUnlink.self, from: data)
    }

    /// Tells the server to forget this phone, then forgets the session
    /// here whether or not the server could be reached.
    public func logout() async {
        if tokens != nil {
            _ = try? await send(method: "POST", path: "/api/app/signout", acceptError: true)
        }
        endSession()
    }

    public func session() async throws -> SessionInfo {
        let data = try await send(method: "GET", path: "/api/session")
        return try APIDecoding.decode(SessionInfo.self, from: data)
    }

    // MARK: Account

    /// The tenant's page that confirms `purpose` with a fresh Google
    /// sign-in, to open in a private sign-in sheet. Asking for it changes
    /// nothing. The server names the page; it is used only when it is
    /// `GoogleConfirmation.path` on this tenant's own origin, and anything
    /// else is refused here, before a sheet opens.
    public func googleConfirmation(for purpose: ConfirmationPurpose) async throws -> URL {
        let body = try Self.json(["purpose": purpose.rawValue])
        let data = try await send(method: "POST", path: "/api/account/confirm/google", body: body)
        struct Box: Decodable {
            var startURL: String
            enum CodingKeys: String, CodingKey { case startURL = "start_url" }
        }
        let named = try APIDecoding.decode(Box.self, from: data).startURL
        guard let origin, let start = GoogleConfirmation.startURL(named, on: origin) else {
            throw JarvisError.http(502, ConfirmWording.notThisJarvis)
        }
        return start
    }

    /// Turns off this person's sign-in and records a pending deletion
    /// request, confirmed with the proof a fresh Google sign-in came back
    /// with. Refuses a body that claims the account was deleted.
    public func requestAccountDeletion(google proof: GoogleProof) async throws -> DeletionReceipt {
        try await requestAccountDeletion(body: ["confirm": AIDisclosure.confirmPhrase, "google_proof": proof.proof])
    }

    /// The same request, confirmed with a fresh Apple sign-in by the Apple
    /// Account linked to the person.
    public func requestAccountDeletion(apple credential: AppleCredential, nonce: AppleNonce) async throws -> DeletionReceipt {
        try await requestAccountDeletion(body: [
            "confirm": AIDisclosure.confirmPhrase,
            "apple_identity_token": credential.identityToken,
            "apple_nonce": nonce.nonce,
        ])
    }

    private func requestAccountDeletion(body fields: [String: Any]) async throws -> DeletionReceipt {
        let body = try Self.json(fields)
        let data = try await send(method: "POST", path: "/api/account/deletion-request", body: body)
        let receipt = try APIDecoding.decode(DeletionReceipt.self, from: data)
        if receipt.deleted || receipt.deletion != "pending" || !receipt.deactivated {
            throw JarvisError.http(502, "The server's reply did not match a pending request. Nothing here was treated as deleted.")
        }
        endSession()
        return receipt
    }

    /// What permanently deleting this person's own account would remove, and
    /// a one-time nonce. Does not delete anything. Owner sessions are refused.
    public func selfDeletionChallenge() async throws -> SelfDeletionImpact {
        let data = try await send(
            method: "POST", path: "/api/account/self-deletion/challenge", body: Data("{}".utf8),
            headers: ["X-Jarvis-Confirm": "delete-my-account"])
        return try APIDecoding.decode(SelfDeletionImpact.self, from: data)
    }

    /// Deletes the signed-in person's own account and personal data, confirmed
    /// with a fresh Google sign-in. `nonce` is from `selfDeletionChallenge()`.
    /// Refuses a reply that does not say the account was deleted.
    public func deleteOwnAccount(google proof: GoogleProof, phrase: String, nonce: String) async throws -> SelfDeletionReceipt {
        try await deleteOwnAccount(body: ["confirm": phrase, "nonce": nonce, "google_proof": proof.proof])
    }

    /// The same deletion, confirmed with a fresh Apple sign-in.
    public func deleteOwnAccount(
        apple credential: AppleCredential, appleNonce: AppleNonce, phrase: String, nonce: String
    ) async throws -> SelfDeletionReceipt {
        try await deleteOwnAccount(body: [
            "confirm": phrase,
            "nonce": nonce,
            "apple_identity_token": credential.identityToken,
            "apple_nonce": appleNonce.nonce,
        ])
    }

    private func deleteOwnAccount(body fields: [String: Any]) async throws -> SelfDeletionReceipt {
        let body = try Self.json(fields)
        let data = try await send(
            method: "POST", path: "/api/account/self-deletion", body: body,
            headers: ["X-Jarvis-Confirm": "delete-my-account"])
        let receipt = try APIDecoding.decode(SelfDeletionReceipt.self, from: data)
        if receipt.action != "account-deleted" || !receipt.deleted {
            throw JarvisError.http(502, "The server did not confirm that this account was deleted.")
        }
        endSession()
        return receipt
    }

    /// Owner-only. Describes full team deletion and does not perform it.
    public func teamDeletionImpact() async throws -> TeamDeletionImpact {
        let data = try await send(method: "GET", path: "/api/account/tenant-deletion")
        return try APIDecoding.decode(TeamDeletionImpact.self, from: data)
    }

    /// Owner-only one-time nonce. Does not delete anything.
    public func teamDeletionChallenge() async throws -> TeamDeletionImpact {
        let data = try await send(
            method: "POST", path: "/api/account/tenant-deletion/challenge", body: Data("{}".utf8),
            headers: ["X-Jarvis-Confirm": "delete-tenant"])
        return try APIDecoding.decode(TeamDeletionImpact.self, from: data)
    }

    /// Deletes this tenant's local records, confirmed with the proof a fresh
    /// Google sign-in came back with. `nonce` is the one-time nonce of
    /// `teamDeletionChallenge()`. Refuses a reply that does not say the local
    /// data is gone and sign-in is blocked, and keeps `stillExists` for the
    /// screen to show.
    public func deleteTeam(google proof: GoogleProof, phrase: String, nonce: String) async throws -> TeamDeletionReceipt {
        try await deleteTeam(body: ["confirm": phrase, "nonce": nonce, "google_proof": proof.proof])
    }

    /// The same deletion, confirmed with a fresh Apple sign-in by the Apple
    /// Account linked to the owner. `appleNonce` is the one Apple signed
    /// into the identity token; `nonce` is the deletion's own.
    public func deleteTeam(
        apple credential: AppleCredential, appleNonce: AppleNonce, phrase: String, nonce: String
    ) async throws -> TeamDeletionReceipt {
        try await deleteTeam(body: [
            "confirm": phrase,
            "nonce": nonce,
            "apple_identity_token": credential.identityToken,
            "apple_nonce": appleNonce.nonce,
        ])
    }

    private func deleteTeam(body fields: [String: Any]) async throws -> TeamDeletionReceipt {
        let body = try Self.json(fields)
        let data = try await send(
            method: "POST", path: "/api/account/tenant-deletion", body: body,
            headers: ["X-Jarvis-Confirm": "delete-tenant"])
        let receipt = try APIDecoding.decode(TeamDeletionReceipt.self, from: data)
        if receipt.action != "team-deleted" || !receipt.deletedLocal || !receipt.signInBlocked {
            throw JarvisError.http(502, "The server did not confirm that this team's local records were removed.")
        }
        endSession()
        return receipt
    }

    // MARK: Conversations

    public func threads() async throws -> ThreadsResponse {
        let data = try await send(method: "GET", path: "/api/threads")
        return try APIDecoding.decode(ThreadsResponse.self, from: data)
    }

    public func createThread(name: String, categoryID: String?) async throws -> ThreadItem {
        let body = try Self.json(["name": name, "category_id": categoryID ?? NSNull()])
        let data = try await send(method: "POST", path: "/api/threads", body: body)
        return try Self.boxed(ThreadItem.self, "thread", from: data)
    }

    public func renameThread(id: String, name: String) async throws {
        _ = try await send(method: "PATCH", path: "/api/threads/\(Self.seg(id))", body: try Self.json(["name": name]))
    }

    public func archiveThread(id: String) async throws {
        _ = try await send(
            method: "POST", path: "/api/threads/\(Self.seg(id))/archive",
            query: [URLQueryItem(name: "archived", value: "true")])
    }

    public func setThreadCategory(id: String, categoryID: String?) async throws {
        let body = try Self.json(["category_id": categoryID ?? NSNull()])
        _ = try await send(method: "PUT", path: "/api/threads/\(Self.seg(id))/category", body: body)
    }

    public func createCategory(name: String) async throws {
        _ = try await send(method: "POST", path: "/api/categories", body: try Self.json(["name": name]))
    }

    public func renameCategory(id: String, name: String) async throws {
        _ = try await send(method: "PATCH", path: "/api/categories/\(Self.seg(id))", body: try Self.json(["name": name]))
    }

    public func deleteCategory(id: String) async throws {
        _ = try await send(method: "DELETE", path: "/api/categories/\(Self.seg(id))")
    }

    public func threadMembers(id: String) async throws -> [ThreadMember] {
        let data = try await send(method: "GET", path: "/api/threads/\(Self.seg(id))/members")
        return try Self.boxed([ThreadMember].self, "members", from: data)
    }

    public func addThreadMember(id: String, personKey: String) async throws -> [ThreadMember] {
        let data = try await send(
            method: "POST", path: "/api/threads/\(Self.seg(id))/members",
            body: try Self.json(["person_key": personKey]))
        return try Self.boxed([ThreadMember].self, "members", from: data)
    }

    public func removeThreadMember(id: String, personKey: String) async throws -> [ThreadMember] {
        let data = try await send(method: "DELETE", path: "/api/threads/\(Self.seg(id))/members/\(Self.seg(personKey))")
        return try Self.boxed([ThreadMember].self, "members", from: data)
    }

    /// Everyone on the team, for names in channels and the members sheet.
    public func directory() async throws -> [PersonChoice] {
        let data = try await send(method: "GET", path: "/api/team/directory")
        return try Self.boxed([PersonChoice].self, "people", from: data)
    }

    // MARK: Chat

    /// `after` is the newest id already on screen: only later rows come back.
    /// `before` plus `limit` is the page older than that id. `limit` alone is
    /// the newest page, so opening a long channel does not download all of it.
    public func chatHistory(threadID: String, after: Int = 0, before: Int = 0, limit: Int = 0) async throws -> ChatHistory {
        var query = [URLQueryItem(name: "thread_id", value: threadID)]
        if after > 0 { query.append(URLQueryItem(name: "after", value: String(after))) }
        if before > 0 { query.append(URLQueryItem(name: "before", value: String(before))) }
        if limit > 0 { query.append(URLQueryItem(name: "limit", value: String(limit))) }
        let data = try await send(method: "GET", path: "/api/chat/history", query: query)
        return try APIDecoding.decode(ChatHistory.self, from: data)
    }

    /// Moves this person's read position forward; the home screen's dot goes out.
    public func markThreadRead(id: String, lastID: Int) async throws {
        _ = try await send(
            method: "POST", path: "/api/threads/\(Self.seg(id))/read",
            body: try Self.json(["last_id": lastID]))
    }

    /// Uploads one file to a thread, to be sent with the next message.
    public func uploadAttachment(threadID: String, filename: String, mime: String, data file: Data) async throws -> AttachmentItem {
        let boundary = "jarvis-\(UUID().uuidString)"
        let safeName = filename.replacingOccurrences(of: "\"", with: "'").replacingOccurrences(of: "\r", with: " ").replacingOccurrences(of: "\n", with: " ")
        var body = Data()
        body.append(Data("--\(boundary)\r\n".utf8))
        body.append(Data("Content-Disposition: form-data; name=\"file\"; filename=\"\(safeName)\"\r\n".utf8))
        body.append(Data("Content-Type: \(mime)\r\n\r\n".utf8))
        body.append(file)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))
        let data = try await send(
            method: "POST", path: "/api/threads/\(Self.seg(threadID))/attachments", body: body,
            contentType: "multipart/form-data; boundary=\(boundary)")
        return try Self.boxed(AttachmentItem.self, "attachment", from: data)
    }

    /// The bytes of a stored attachment, read with this session: a thumbnail
    /// or a document to open. The server checks the reader is in the thread.
    public func attachmentData(id: String) async throws -> Data {
        try await send(method: "GET", path: "/api/attachments/\(Self.seg(id))")
    }

    /// One chat turn, as it streams. Refuses before any network call when
    /// consent is off.
    public func streamChat(threadID: String, message: String, attachmentIDs: [String] = []) -> AsyncThrowingStream<ChatEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    guard self.aiConsent else { throw JarvisError.consentRequired }
                    var payload: [String: Any] = ["thread_id": threadID, "message": message]
                    if !attachmentIDs.isEmpty { payload["attachments"] = attachmentIDs }
                    let body = try Self.json(payload)
                    try await self.refreshIfStale()
                    var request = try self.makeRequest(method: "POST", path: "/api/chat", body: body)
                    request.setValue("application/x-ndjson", forHTTPHeaderField: "Accept")
                    var parser = NDJSONParser()
                    for try await chunk in self.transport.stream(request) {
                        try Task.checkCancellation()
                        for event in parser.feed(chunk) { continuation.yield(event) }
                    }
                    for event in parser.finish() { continuation.yield(event) }
                    continuation.finish()
                } catch is CancellationError {
                    continuation.finish(throwing: JarvisError.cancelled)
                } catch {
                    if (error as? JarvisError)?.isUnauthorized == true { self.endSession() }
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    /// The direct line, as plain text lines. Kept for callers that only want
    /// the words.
    public func sendChat(message: String, threadID: String = "direct") -> AsyncThrowingStream<ChatLine, Error> {
        let events = streamChat(threadID: threadID, message: message)
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    for try await event in events {
                        switch event {
                        case .delta(let text): continuation.yield(ChatLine(kind: .delta, text: text))
                        case .error(let message, _): continuation.yield(ChatLine(kind: .error, text: message))
                        case .done: continuation.yield(ChatLine(kind: .done, text: ""))
                        case .tool: continuation.yield(ChatLine(kind: .other, text: "tool"))
                        case .notice: continuation.yield(ChatLine(kind: .other, text: "notice"))
                        case .verified: continuation.yield(ChatLine(kind: .other, text: "verified"))
                        case .action: continuation.yield(ChatLine(kind: .other, text: "action"))
                        case .email: continuation.yield(ChatLine(kind: .other, text: "email"))
                        case .posted: continuation.yield(ChatLine(kind: .other, text: "posted"))
                        case .saved: continuation.yield(ChatLine(kind: .other, text: "saved"))
                        case .other(let type): continuation.yield(ChatLine(kind: .other, text: type))
                        }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: Activity, approvals, inbox

    public func feed(limit: Int = 50, before: String? = nil) async throws -> [FeedEvent] {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let before, !before.isEmpty { query.append(URLQueryItem(name: "before", value: before)) }
        let data = try await send(method: "GET", path: "/api/feed", query: query)
        return try Self.boxed([FeedEvent].self, "events", from: data)
    }

    /// Today's counts. "Today" needs a zone, and the phone holding the app is
    /// the best authority on what day it is for the person reading.
    public func feedSummary(timeZone: String?) async throws -> FeedSummary {
        var query: [URLQueryItem] = []
        if let timeZone, !timeZone.isEmpty { query.append(URLQueryItem(name: "tz", value: timeZone)) }
        let data = try await send(method: "GET", path: "/api/feed/summary", query: query)
        return try APIDecoding.decode(FeedSummary.self, from: data)
    }

    /// The Approvals queue: owner and admins only; the server refuses members.
    public func approvals() async throws -> [ApprovalItem] {
        let data = try await send(method: "GET", path: "/api/approvals")
        guard let rows = try JSONValue.parse(data)["approvals"]?.arrayValue else { throw JarvisError.badResponse }
        return rows.compactMap(ApprovalItem.init(json:))
    }

    /// Records a decision and returns the request as the server now has it,
    /// when it sent it back.
    @discardableResult
    public func decide(approvalID: String, approve: Bool) async throws -> ApprovalItem? {
        let word = approve ? "approved" : "rejected"
        let body = try Self.json(["decision": word])
        let data = try await send(method: "POST", path: "/api/approvals/\(Self.seg(approvalID))", body: body)
        return (try? JSONValue.parse(data))?["approval"].flatMap(ApprovalItem.init(json:))
    }

    public func inbox() async throws -> InboxResponse {
        let data = try await send(method: "GET", path: "/api/inbox")
        return try APIDecoding.decode(InboxResponse.self, from: data)
    }

    // MARK: Tasks

    public func tasks() async throws -> [TaskItem] {
        try await tasksResponse().tasks
    }

    /// One page. Filters run on the server, over the tasks this person may see.
    /// Omit `cursor` for the first page.
    public func tasksResponse(
        limit: Int? = nil, cursor: String? = nil, status: String? = nil,
        priority: String? = nil, assignee: String? = nil, stale: Bool? = nil
    ) async throws -> TasksResponse {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: String(limit))) }
        if let cursor, !cursor.isEmpty { query.append(URLQueryItem(name: "cursor", value: cursor)) }
        if let status, !status.isEmpty { query.append(URLQueryItem(name: "status", value: status)) }
        if let priority, !priority.isEmpty { query.append(URLQueryItem(name: "priority", value: priority)) }
        if let assignee, !assignee.isEmpty { query.append(URLQueryItem(name: "assignee", value: assignee)) }
        if let stale { query.append(URLQueryItem(name: "stale", value: stale ? "true" : "false")) }
        let data = try await send(method: "GET", path: "/api/tasks", query: query)
        return try APIDecoding.decode(TasksResponse.self, from: data)
    }

    public func createTask(title: String, assignee: String?, priority: String, deadline: String?) async throws {
        let body = try Self.json([
            "title": title,
            "assignee": assignee ?? NSNull(),
            "priority": priority,
            "deadline": deadline ?? NSNull(),
        ])
        _ = try await send(method: "POST", path: "/api/tasks", body: body)
    }

    public func setTaskStatus(id: String, status: String) async throws {
        _ = try await send(method: "POST", path: "/api/tasks/\(Self.seg(id))/status", body: try Self.json(["status": status]))
    }

    public func assignTask(id: String, assignee: String?) async throws {
        _ = try await send(
            method: "POST", path: "/api/tasks/\(Self.seg(id))/assign",
            body: try Self.json(["assignee": assignee ?? NSNull()]))
    }

    public func setTaskPriority(id: String, priority: String) async throws {
        _ = try await send(method: "PATCH", path: "/api/tasks/\(Self.seg(id))", body: try Self.json(["priority": priority]))
    }

    /// The task's all-day event on its person's own calendar.
    public func setTaskCalendar(id: String, on: Bool) async throws {
        _ = try await send(method: "POST", path: "/api/tasks/\(Self.seg(id))/calendar", body: try Self.json(["on": on]))
    }

    public func archiveTask(id: String) async throws {
        _ = try await send(method: "POST", path: "/api/tasks/\(Self.seg(id))/archive")
    }

    /// Soft delete: off every list, the digest and the calendar; restorable.
    public func deleteTask(id: String) async throws {
        _ = try await send(method: "DELETE", path: "/api/tasks/\(Self.seg(id))")
    }

    /// Recently deleted: all of them for the owner and admins, a member's own deletions otherwise.
    public func deletedTasks() async throws -> [TaskItem] {
        struct Page: Decodable { var tasks: [TaskItem] }
        let data = try await send(method: "GET", path: "/api/tasks/deleted")
        return try APIDecoding.decode(Page.self, from: data).tasks
    }

    public func restoreTask(id: String) async throws {
        _ = try await send(method: "POST", path: "/api/tasks/\(Self.seg(id))/restore")
    }

    /// Tasks read from this person's texts, waiting for Keep or Dismiss.
    public func tasksToReview() async throws -> [TaskItem] {
        struct Page: Decodable { var tasks: [TaskItem] }
        let data = try await send(method: "GET", path: "/api/tasks/review")
        return try APIDecoding.decode(Page.self, from: data).tasks
    }

    /// Keep puts it on the list; dismiss archives it.
    public func reviewTask(id: String, keep: Bool) async throws {
        _ = try await send(
            method: "POST", path: "/api/tasks/\(Self.seg(id))/review",
            body: try Self.json(["decision": keep ? "keep" : "dismiss"]))
    }

    /// The email under a reply in Ask Yamin; nil when this person may not see it.
    public func approvalEmail(id: String) async throws -> ApprovalEmail? {
        do {
            let data = try await send(method: "GET", path: "/api/approvals/\(Self.seg(id))/email")
            return try APIDecoding.decode(ApprovalEmail.self, from: data)
        } catch JarvisError.http(404, _) {
            return nil
        }
    }

    public func editApprovalEmail(id: String, rev: Int, to: String, cc: String, subject: String,
                                  body: String) async throws -> ApprovalEmail {
        let data = try await send(
            method: "PATCH", path: "/api/approvals/\(Self.seg(id))/email",
            body: try Self.json(["rev": rev, "to": to, "cc": cc, "subject": subject, "body": body]))
        return try APIDecoding.decode(ApprovalEmail.self, from: data)
    }

    /// Send is Approve for this one email, bound to the revision on screen.
    public func sendApprovalEmail(id: String, rev: Int) async throws -> ApprovalEmail {
        let data = try await send(
            method: "POST", path: "/api/approvals/\(Self.seg(id))/email/send",
            body: try Self.json(["rev": rev]))
        return try APIDecoding.decode(ApprovalEmail.self, from: data)
    }

    // MARK: Leads

    public func leads() async throws -> [LeadItem] {
        try await leadsResponse().leads
    }

    /// One page of the leads this person may see. `show` is due, needs_touch, hot, or new.
    public func leadsResponse(limit: Int? = nil, offset: Int = 0, show: String? = nil, agent: String? = nil) async throws -> LeadsResponse {
        var query: [URLQueryItem] = []
        if let limit { query.append(URLQueryItem(name: "limit", value: String(limit))) }
        if offset > 0 { query.append(URLQueryItem(name: "offset", value: String(offset))) }
        if let show, !show.isEmpty, show != "all" { query.append(URLQueryItem(name: "show", value: show)) }
        if let agent, !agent.isEmpty { query.append(URLQueryItem(name: "agent", value: agent)) }
        let data = try await send(method: "GET", path: "/api/leads", query: query)
        return try APIDecoding.decode(LeadsResponse.self, from: data)
    }

    public func lead(id: String) async throws -> LeadDetail {
        let data = try await send(method: "GET", path: "/api/leads/\(Self.seg(id))")
        return try APIDecoding.decode(LeadDetail.self, from: data)
    }

    public func createLead(_ draft: LeadDraft, includeOwner: Bool) async throws {
        var payload: [String: Any] = ["name": draft.name.trimmingCharacters(in: .whitespaces), "source": "Open house"]
        func put(_ key: String, _ value: String) {
            let trimmed = value.trimmingCharacters(in: .whitespaces)
            if !trimmed.isEmpty { payload[key] = trimmed }
        }
        put("phone", draft.phone)
        put("email", draft.email)
        put("property", draft.property)
        put("temperature", draft.temperature)
        put("notes", draft.notes)
        put("price_point", draft.budget)
        put("pre_approved", draft.preApproved)
        put("timeline", draft.timeline)
        put("rent_own", draft.rentOwn)
        if draft.rentOwn == "rent" { put("lease_expiration", draft.leaseExpiration) }
        if includeOwner { put("owner_person", draft.owner) }
        _ = try await send(method: "POST", path: "/api/leads", body: try Self.json(payload))
    }

    /// One field per tap: temperature, status or pipeline.
    public func patchLead(id: String, fields: [String: String]) async throws {
        _ = try await send(method: "PATCH", path: "/api/leads/\(Self.seg(id))", body: try Self.json(fields))
    }

    public func archiveLead(id: String) async throws {
        _ = try await send(method: "POST", path: "/api/leads/\(Self.seg(id))/archive")
    }

    public func logContact(leadID: String, kind: String, note: String?, reached: Bool?, nextDate: String?) async throws -> LeadDetail {
        var payload: [String: Any] = ["kind": kind]
        if let note, !note.isEmpty { payload["note"] = note }
        if kind != "note", let reached { payload["reached"] = reached }
        if let nextDate, !nextDate.isEmpty { payload["next_touch_at"] = nextDate }
        _ = try await send(method: "POST", path: "/api/leads/\(Self.seg(leadID))/touches", body: try Self.json(payload))
        return try await lead(id: leadID)
    }

    // MARK: Settings

    public func googleConnection() async throws -> GoogleConnection {
        let data = try await send(method: "GET", path: "/api/google/connection")
        return try APIDecoding.decode(GoogleConnection.self, from: data)
    }

    public func disconnectGoogle() async throws {
        _ = try await send(method: "POST", path: "/api/google/connection/disconnect")
    }

    /// Whether Jarvis's browser is switched on for this person.
    public func browserEnabled() async throws -> Bool {
        let data = try await send(method: "GET", path: "/api/browser/status")
        struct Box: Decodable { var enabled: Bool }
        return try APIDecoding.decode(Box.self, from: data).enabled
    }

    public func websiteLogins() async throws -> [WebsiteLogin] {
        let data = try await send(method: "GET", path: "/api/browser/logins")
        return try Self.boxed([WebsiteLogin].self, "logins", from: data)
    }

    /// The password goes to the server once and is never returned.
    public func saveWebsiteLogin(site: String, username: String, password: String) async throws {
        let body = try Self.json(["site": site, "username": username, "password": password])
        _ = try await send(method: "POST", path: "/api/browser/logins", body: body)
    }

    public func deleteWebsiteLogin(site: String) async throws {
        _ = try await send(method: "DELETE", path: "/api/browser/logins/\(Self.seg(site))")
    }

    public func macStatus() async throws -> MacStatus {
        let data = try await send(method: "GET", path: "/api/imessage/status")
        return try APIDecoding.decode(MacStatus.self, from: data)
    }

    public func newMacCode() async throws -> PairingCodeInfo {
        let data = try await send(method: "POST", path: "/api/imessage/pair")
        return try APIDecoding.decode(PairingCodeInfo.self, from: data)
    }

    public func disconnectMac(deviceID: String) async throws {
        _ = try await send(method: "DELETE", path: "/api/imessage/devices/\(Self.seg(deviceID))")
    }

    /// Emails the texts still waiting for a reply. Returns how many.
    public func sendReplyReminder() async throws -> Int {
        let data = try await send(method: "POST", path: "/api/imessage/reminder/email")
        struct Box: Decodable { var waiting: Int? }
        return try APIDecoding.decode(Box.self, from: data).waiting ?? 0
    }

    public func team() async throws -> TeamResponse {
        let data = try await send(method: "GET", path: "/api/team")
        return try APIDecoding.decode(TeamResponse.self, from: data)
    }

    public func invite(name: String, email: String, role: String) async throws -> InviteResult {
        let body = try Self.json(["name": name, "email": email, "role": role])
        let data = try await send(method: "POST", path: "/api/team/invite", body: body)
        struct Box: Decodable {
            var person: TeamPerson
            var emailed: Bool?
            var emailError: String?
            enum CodingKeys: String, CodingKey {
                case person, emailed
                case emailError = "email_error"
            }
        }
        let box = try APIDecoding.decode(Box.self, from: data)
        return InviteResult(person: box.person, emailed: box.emailed == true, emailError: box.emailError)
    }

    /// `patch` holds any of role, disabled and features.
    public func patchPerson(key: String, role: String? = nil, disabled: Bool? = nil, features: [String: Bool]? = nil) async throws -> TeamPerson {
        var payload: [String: Any] = [:]
        if let role { payload["role"] = role }
        if let disabled { payload["disabled"] = disabled }
        if let features { payload["features"] = features }
        let data = try await send(method: "PATCH", path: "/api/team/\(Self.seg(key))", body: try Self.json(payload))
        return try Self.boxed(TeamPerson.self, "person", from: data)
    }

    public func channelSettings() async throws -> ChannelSettings {
        let data = try await send(method: "GET", path: "/api/channels/settings")
        return try APIDecoding.decode(ChannelSettings.self, from: data)
    }

    /// The signed-in person's own look of the app (app/ui_prefs.py).
    public func uiPrefs() async throws -> UiPrefs {
        let data = try await send(method: "GET", path: "/api/ui-prefs")
        return try Self.boxed(UiPrefs.self, "prefs", from: data)
    }

    public func setSidebarCollapsed(_ ids: [String]) async throws -> UiPrefs {
        let data = try await send(
            method: "PUT", path: "/api/ui-prefs/sidebar.collapsed",
            body: try Self.json(["value": ids]))
        return try Self.boxed(UiPrefs.self, "prefs", from: data)
    }

    public func setChannelSettings(jarvisReplies: String) async throws -> ChannelSettings {
        let data = try await send(
            method: "PUT", path: "/api/channels/settings",
            body: try Self.json(["jarvis_replies": jarvisReplies]))
        return try APIDecoding.decode(ChannelSettings.self, from: data)
    }

    /// Tells the server where to send this phone's notifications
    /// (app/push.py). Only a phone session can; the server ties the token to
    /// this device, and signing out drops it there.
    public func registerPushToken(_ token: Data, environment: PushEnvironment) async throws {
        let body = try Self.json(["token": PushToken.hex(token), "environment": environment.rawValue])
        _ = try await send(method: "PUT", path: "/api/push/token", body: body)
    }

    public func unregisterPushToken() async throws {
        _ = try await send(method: "DELETE", path: "/api/push/token")
    }

    /// A page of the web app the phone hands to the browser, such as the
    /// Google connect flow. Nil for anything that is not a plain path.
    public func webURL(_ path: String) -> URL? {
        guard let origin, path.hasPrefix("/"), !path.contains("?"), !path.contains("#") else { return nil }
        return origin.endpoint(path)
    }

    // MARK: Plumbing

    private func adopt(_ next: AppTokens) {
        tokens = next
        tokensExpire = Date().addingTimeInterval(TimeInterval(next.expiresIn ?? 3600))
        persist()
    }

    /// A new access token a minute before the old one runs out, so a long
    /// stream never starts on a token about to expire.
    private func refreshIfStale() async throws {
        guard tokens != nil, let tokensExpire, tokensExpire.timeIntervalSinceNow < 60 else { return }
        _ = try await refreshTokens()
    }

    /// False when there is nothing to refresh. Throws 401 when the server
    /// says this phone has to sign in again. Overlapping callers share one
    /// trade: the server spends a refresh token on the first use.
    private func refreshTokens() async throws -> Bool {
        try await refreshSerializer.run { try await self.performRefresh() }
    }

    private func performRefresh() async throws -> Bool {
        guard let current = tokens else { return false }
        let body = try Self.json(["device_id": current.deviceId, "refresh_token": current.refreshToken])
        var request = try makeRequest(method: "POST", path: "/api/app/refresh", body: body)
        request.setValue(nil, forHTTPHeaderField: "Authorization")
        let (data, response) = try await transport.send(request)
        guard (200..<300).contains(response.statusCode) else {
            // A 401 for a token another caller already rotated is not a
            // dead session: the newer pair is the one to keep.
            if response.statusCode == 401, tokens?.refreshToken == current.refreshToken {
                endSession()
            }
            throw JarvisError.http(response.statusCode, APIDecoding.message(from: data, status: response.statusCode))
        }
        adopt(try APIDecoding.decode(AppTokens.self, from: data))
        return true
    }

    private func send(
        method: String, path: String, query: [URLQueryItem] = [], body: Data? = nil,
        contentType: String = "application/json", acceptError: Bool = false, headers: [String: String] = [:]
    ) async throws -> Data {
        let signingIn = path.hasPrefix("/api/app/") && path != "/api/app/signout"
        // A 401 from these is about the session only when neither applies.
        let aboutTheSession = !signingIn && !Self.confirmsWithAFreshSignIn(method: method, path: path)
        if !signingIn { try await refreshIfStale() }
        var (data, response) = try await perform(
            method: method, path: path, query: query, body: body, contentType: contentType, headers: headers)
        if response.statusCode == 401, tokens != nil, aboutTheSession, try await refreshTokens() {
            (data, response) = try await perform(
                method: method, path: path, query: query, body: body, contentType: contentType, headers: headers)
        }
        if response.statusCode == 401, aboutTheSession {
            // The server no longer honours this session: it is not kept, and
            // not offered again on the next launch.
            endSession()
        }
        if !acceptError && !(200..<300).contains(response.statusCode) {
            throw JarvisError.http(response.statusCode, APIDecoding.message(from: data, status: response.statusCode))
        }
        return data
    }

    /// The two deletions, which carry a fresh sign-in in the body and answer
    /// 401 when it does not hold: a Google proof that is spent or late, an
    /// Apple Account that is not the person's. That 401 is about the
    /// confirmation, so it does not end the session. Nor is the request sent
    /// a second time after a token refresh: a proof and an Apple nonce work
    /// once, and the server counts every refused one.
    private static func confirmsWithAFreshSignIn(method: String, path: String) -> Bool {
        method == "POST" && [
            "/api/account/deletion-request", "/api/account/self-deletion", "/api/account/tenant-deletion",
        ].contains(path)
    }

    private func perform(
        method: String, path: String, query: [URLQueryItem], body: Data?, contentType: String, headers: [String: String]
    ) async throws -> (Data, HTTPURLResponse) {
        let request = try makeRequest(
            method: method, path: path, query: query, body: body, contentType: contentType, headers: headers)
        return try await transport.send(request)
    }

    private func makeRequest(
        method: String, path: String, query: [URLQueryItem] = [], body: Data?,
        contentType: String = "application/json", headers: [String: String] = [:]
    ) throws -> URLRequest {
        guard let origin else { throw JarvisError.noOrigin }
        var request = URLRequest(url: origin.endpoint(path, query: query))
        request.httpMethod = method
        request.httpBody = body
        if body != nil { request.setValue(contentType, forHTTPHeaderField: "Content-Type") }
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        for (name, value) in headers {
            request.setValue(value, forHTTPHeaderField: name)
        }
        if let tokens {
            request.setValue("Bearer \(tokens.accessToken)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    private static func json(_ object: [String: Any]) throws -> Data {
        try JSONSerialization.data(withJSONObject: object)
    }

    /// Decodes `{ "<key>": T }`, the envelope most writes answer with.
    private static func boxed<T: Decodable>(_ type: T.Type, _ key: String, from data: Data) throws -> T {
        let decoder = JSONDecoder()
        decoder.userInfo[Envelope<T>.keyName] = key
        do { return try decoder.decode(Envelope<T>.self, from: data).value }
        catch { throw JarvisError.badResponse }
    }

    /// One path segment, percent-encoded.
    private static func seg(_ id: String) -> String {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-._~")
        return id.addingPercentEncoding(withAllowedCharacters: allowed) ?? id
    }
}

/// One refresh at a time. A second caller waits for the trade already in
/// flight and then uses whatever tokens that trade left behind.
private actor RefreshSerializer {
    private var task: Task<Bool, Error>?

    func run(_ work: @escaping () async throws -> Bool) async throws -> Bool {
        if let task { return try await task.value }
        let task = Task { try await work() }
        self.task = task
        defer { self.task = nil }
        return try await task.value
    }
}

private struct EnvelopeKey: CodingKey {
    var stringValue: String
    var intValue: Int? { nil }
    init?(stringValue: String) { self.stringValue = stringValue }
    init?(intValue: Int) { nil }
}

private struct Envelope<T: Decodable>: Decodable {
    var value: T

    static var keyName: CodingUserInfoKey { CodingUserInfoKey(rawValue: "jarvis.envelope.key")! }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: EnvelopeKey.self)
        guard let name = decoder.userInfo[Self.keyName] as? String, let key = EnvelopeKey(stringValue: name) else {
            throw JarvisError.badResponse
        }
        value = try container.decode(T.self, forKey: key)
    }
}
