import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

/// A server with one switch: whether it still honours the session.
private final class SessionServer: HTTPTransport {
    static let spentProof = "That Google confirmation is not valid any more. Confirm again. Nothing was changed."
    static let wrongApple = "That Apple Account is not the one linked to you. Nothing was changed."

    var requests: [URLRequest] = []
    /// What the next sign-in hands out.
    var access = "ja1.first"
    var refresh = "r1"
    var expiresIn = 3600
    /// Signed-in routes answer 401 while this is false.
    var honours = true
    var refreshAllowed = true

    private func tokens() -> String {
        """
        {"access_token":"\(access)","refresh_token":"\(refresh)","device_id":"dev_1","expires_in":\(expiresIn),"token_type":"Bearer","person_key":"dana","role":"owner","tenant":"t"}
        """
    }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        requests.append(request)
        let path = request.url?.path ?? ""
        var status = 200
        var body = "{}"
        let signed = request.value(forHTTPHeaderField: "Authorization") != nil

        switch path {
        case "/api/app/exchange":
            body = tokens()
        case "/api/app/refresh":
            if refreshAllowed {
                access = "ja1.second"
                refresh = "r2"
                honours = true
                body = tokens()
            } else {
                status = 401
                body = #"{"detail":"Sign in again on this phone."}"#
            }
        case "/api/app/signout":
            break
        case "/api/account/deletion-request", "/api/account/self-deletion", "/api/account/tenant-deletion":
            status = 401
            if !signed || !honours {
                body = #"{"detail":"Not authenticated."}"#
            } else {
                // A session the server honours, and a confirmation it does not.
                let sent = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
                let sentence = sent.contains("apple_identity_token") ? Self.wrongApple : Self.spentProof
                body = #"{"detail":"\#(sentence)"}"#
            }
        default:
            if !signed || !honours {
                status = 401
                body = #"{"detail":"Not authenticated."}"#
            } else if path == "/api/session" {
                body = #"{"ok":true,"authenticated":true,"person_key":"dana","role":"owner","display_name":"Dana Whitfield"}"#
            } else {
                body = #"{"leads":[]}"#
            }
        }
        return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: [:])!)
    }

    var last: URLRequest { requests[requests.count - 1] }
    func paths() -> [String] { requests.map { $0.url?.path ?? "" } }
}

/// A store that refuses, as a locked or missing Keychain would.
private final class RefusingStore: SessionStore {
    var refuseLoad = false
    var refuseSave = false
    var refuseClear = false
    var inner = MemorySessionStore()

    func load() throws -> SavedSession? {
        if refuseLoad { throw SessionStoreError.keychain(operation: "read", status: -25308) }
        return try inner.load()
    }

    func save(_ session: SavedSession) throws {
        if refuseSave { throw SessionStoreError.keychain(operation: "save", status: -34018) }
        try inner.save(session)
    }

    func clear() throws {
        if refuseClear { throw SessionStoreError.keychain(operation: "delete", status: -25308) }
        try inner.clear()
    }
}

final class SessionStoreTests: XCTestCase {
    private let address = "https://team.example.com"

    /// One launch of the app: a new client on the same store.
    private func launch(_ server: SessionServer, _ store: SessionStore?, at address: String? = nil) throws -> JarvisClient {
        let client = JarvisClient(transport: server, aiConsent: true, sessionStore: store)
        try client.useOrigin(address ?? self.address)
        return client
    }

    /// Signs in the way a phone does: a one-time code traded for tokens.
    private func signIn(_ client: JarvisClient) async throws {
        try await client.exchange(code: "one-time", verifier: "v", deviceName: "iPhone")
    }

    private func kept(_ access: String = "ja1.kept", host: String = "team.example.com") -> SavedSession {
        SavedSession(
            host: host, tokens: AppTokens(accessToken: access, refreshToken: "r1", deviceId: "dev_1", expiresIn: 3600),
            tokensExpire: Date().addingTimeInterval(1800))
    }

    // MARK: Saved on sign-in, restored on launch

    func testASessionIsSavedOnSignInAndRestoredOnTheNextLaunch() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()

        let first = try launch(server, store)
        XCTAssertFalse(first.restoreSession(), "nothing was saved yet")
        XCTAssertNil(store.saved)
        try await signIn(first)
        XCTAssertEqual(store.saved?.host, "team.example.com")
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.first")
        XCTAssertEqual(store.saves, 1)

        // The canary: a launch that does not restore has nothing to send.
        XCTAssertFalse(try launch(server, store).hasSession)

        let second = try launch(server, store)
        XCTAssertTrue(second.restoreSession())
        XCTAssertTrue(second.hasSession)
        let session = try await second.session()
        XCTAssertEqual(session.displayName, "Dana Whitfield")
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Cookie"))
        // Nothing changed, so nothing was written again.
        XCTAssertEqual(store.saves, 1)
        XCTAssertEqual(store.clears, 0)
    }

    func testGoogleTokensAreSavedRestoredAndARotationIsKept() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()

        let first = try launch(server, store)
        try await first.exchange(code: "one-time", verifier: "v", deviceName: "iPhone")
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.first")
        XCTAssertEqual(store.saved?.tokens?.refreshToken, "r1")
        XCTAssertEqual(store.saved?.tokens?.deviceId, "dev_1")
        let expires = try XCTUnwrap(store.saved?.tokensExpire)
        XCTAssertEqual(expires.timeIntervalSinceNow, 3600, accuracy: 5)

        let second = try launch(server, store)
        XCTAssertTrue(second.restoreSession())
        XCTAssertTrue(second.hasSession)
        _ = try await second.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")

        // The access token stops working; the refresh rotates both tokens.
        server.honours = false
        _ = try await second.leads()
        XCTAssertEqual(Array(server.paths().suffix(3)), ["/api/leads", "/api/app/refresh", "/api/leads"])
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.second")
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.second")
        XCTAssertEqual(store.saved?.tokens?.refreshToken, "r2")

        // A third launch starts from the rotated pair, not the spent one.
        let third = try launch(server, store)
        XCTAssertTrue(third.restoreSession())
        _ = try await third.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.second")
    }

    func testRestoredTokensPastTheirTimeAreRefreshedBeforeTheFirstCall() async throws {
        let server = SessionServer()
        let old = AppTokens(accessToken: "ja1.stale", refreshToken: "r1", deviceId: "dev_1", expiresIn: 3600)
        let store = MemorySessionStore(SavedSession(
            host: "team.example.com", tokens: old, tokensExpire: Date().addingTimeInterval(-600)))
        let client = try launch(server, store)
        XCTAssertTrue(client.restoreSession())
        _ = try await client.leads()
        XCTAssertEqual(server.paths(), ["/api/app/refresh", "/api/leads"])
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.second")
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.second")

        // The canary: tokens with time left are used as they are.
        let fresh = SessionServer()
        let kept = MemorySessionStore(SavedSession(
            host: "team.example.com", tokens: old, tokensExpire: Date().addingTimeInterval(1800)))
        let other = try launch(fresh, kept)
        XCTAssertTrue(other.restoreSession())
        _ = try await other.leads()
        XCTAssertEqual(fresh.paths(), ["/api/leads"])
        XCTAssertEqual(fresh.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.stale")
    }

    // MARK: A record with no tokens in it

    /// A build that also signed in on the web's cookie wrote records like
    /// the first one here. This build has nothing to sign a request with
    /// from it, so loading it ends signed out, with the record gone.
    func testASessionKeptAsAWebCookieEndsSignedOutAndIsDeleted() async throws {
        let cookieOnly = #"{"host":"team.example.com","cookies":[{"name":"jarvis_session","value":"cookie-one"}]}"#
        let record = try JSONDecoder().decode(SavedSession.self, from: Data(cookieOnly.utf8))
        XCTAssertNil(record.tokens)

        let server = SessionServer()
        let store = MemorySessionStore(record)
        let client = try launch(server, store)
        XCTAssertFalse(client.restoreSession())
        XCTAssertFalse(client.hasSession)
        XCTAssertNil(store.saved)
        XCTAssertEqual(store.clears, 1)
        // A record this build cannot use is not a store that failed.
        XCTAssertEqual(client.sessionStoreFailures, 0)
        XCTAssertNil(client.sessionStoreError)

        // Nothing from it is sent: the server sees a phone that is signed out.
        do {
            _ = try await client.session()
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertEqual(server.paths(), ["/api/session"])
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Cookie"))
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Authorization"))
        XCTAssertFalse(try launch(server, store).restoreSession())

        // The canary: the same shape with tokens in it, as that build wrote
        // a Google or Apple sign-in, is read and used.
        let withTokens = #"""
        {"host":"team.example.com","cookies":[],"tokens":{"access_token":"ja1.kept","refresh_token":"r1","device_id":"dev_1","expires_in":3600},"tokensExpire":\#(Date().addingTimeInterval(1800).timeIntervalSinceReferenceDate)}
        """#
        let usable = MemorySessionStore(try JSONDecoder().decode(SavedSession.self, from: Data(withTokens.utf8)))
        let other = try launch(server, usable)
        XCTAssertTrue(other.restoreSession())
        _ = try await other.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.kept")
        XCTAssertNotNil(usable.saved)
    }

    // MARK: Cleared on sign-out

    func testSignOutClearsTheStore() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        try await signIn(client)
        XCTAssertNotNil(store.saved, "the canary: there was something to clear")
        XCTAssertTrue(client.hasSession)

        await client.logout()
        XCTAssertEqual(server.last.url?.path, "/api/app/signout")
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")
        XCTAssertNil(store.saved)
        XCTAssertGreaterThan(store.clears, 0)
        XCTAssertFalse(client.hasSession)

        let next = try launch(server, store)
        XCTAssertFalse(next.restoreSession())
        XCTAssertFalse(next.hasSession)

        // Signed out already: there is nothing to tell the server.
        let before = server.requests.count
        await next.logout()
        XCTAssertEqual(server.requests.count, before)
    }

    func testSignOutClearsTheStoreEvenWhenTheServerCannotBeReached() async throws {
        struct Offline: Error {}
        final class Dead: HTTPTransport {
            func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) { throw Offline() }
        }
        let store = MemorySessionStore(kept())
        let client = JarvisClient(transport: Dead(), sessionStore: store)
        try client.useOrigin(address)
        XCTAssertTrue(client.restoreSession())
        await client.logout()
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)
    }

    // MARK: Cleared on 401

    func testA401ClearsTheStoreAndStopsSendingTheTokens() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        try await signIn(client)
        _ = try await client.leads()
        XCTAssertNotNil(store.saved, "the canary: a 200 keeps the session")
        XCTAssertEqual(store.clears, 0)

        server.honours = false
        server.refreshAllowed = false
        do {
            _ = try await client.leads()
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertNil(store.saved)
        XCTAssertEqual(store.clears, 1)
        XCTAssertFalse(client.hasSession)

        // The dead tokens are not offered again, now or on the next launch.
        server.honours = true
        _ = try? await client.leads()
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Authorization"))
        XCTAssertFalse(try launch(server, store).restoreSession())
    }

    func testARestoredSessionTheServerRefusesIsClearedOnLaunch() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        try await signIn(try launch(server, store))

        // The owner has since removed this phone.
        server.honours = false
        server.refreshAllowed = false
        let next = try launch(server, store)
        XCTAssertTrue(next.restoreSession())
        do {
            _ = try await next.session()
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertEqual(Array(server.paths().suffix(2)), ["/api/session", "/api/app/refresh"])
        XCTAssertEqual(server.requests[server.requests.count - 2].value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")
        XCTAssertNil(store.saved)
        XCTAssertFalse(next.hasSession)
    }

    func testARefusedRefreshClearsTheStore() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        try await client.exchange(code: "c", verifier: "v", deviceName: "iPhone")
        XCTAssertNotNil(store.saved?.tokens)

        server.honours = false
        server.refreshAllowed = false
        do {
            _ = try await client.leads()
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertEqual(error.serverMessage, "Sign in again on this phone.")
        }
        XCTAssertEqual(Array(server.paths().suffix(2)), ["/api/leads", "/api/app/refresh"])
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)
    }

    func testA401WhileAskStreamsClearsTheStore() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        try await signIn(client)
        XCTAssertNotNil(store.saved)

        server.honours = false
        do {
            for try await _ in client.streamChat(threadID: "direct", message: "hello") {}
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)
    }

    func testOtherFailuresDoNotClearTheStore() async throws {
        final class Flaky: HTTPTransport {
            var status = 200
            func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
                let body = status == 200 ? #"{"leads":[]}"# : #"{"detail":"No."}"#
                return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: [:])!)
            }
        }
        let saved = kept()
        let store = MemorySessionStore(saved)
        let flaky = Flaky()
        let client = JarvisClient(transport: flaky, sessionStore: store)
        try client.useOrigin(address)
        XCTAssertTrue(client.restoreSession())
        for status in [403, 404, 429, 500, 503] {
            flaky.status = status
            _ = try? await client.leads()
            XCTAssertEqual(store.saved, saved, "\(status)")
            XCTAssertTrue(client.hasSession, "\(status)")
        }
        // The canary: the same call with a 401 does clear it.
        flaky.status = 401
        _ = try? await client.leads()
        XCTAssertNil(store.saved)
    }

    // MARK: A refused confirmation is not a dead session

    func testAConfirmationTheServerRefusesDoesNotEndTheSession() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        try await signIn(client)
        let saved = try XCTUnwrap(store.saved)
        let proof = GoogleProof(proof: "spent-or-late", dated: true)
        let apple = AppleCredential(identityToken: "someone.elses.account", authorizationCode: nil)

        func refused(_ sentence: String, _ call: () async throws -> Void) async {
            do {
                try await call()
                XCTFail("expected 401")
            } catch let error as JarvisError {
                XCTAssertTrue(error.isUnauthorized)
                XCTAssertEqual(error.serverMessage, sentence)
            } catch {
                XCTFail("\(error)")
            }
        }
        await refused(SessionServer.spentProof) { _ = try await client.requestAccountDeletion(google: proof) }
        await refused(SessionServer.wrongApple) {
            _ = try await client.requestAccountDeletion(apple: apple, nonce: AppleNonce(nonce: "n1"))
        }
        await refused(SessionServer.spentProof) {
            _ = try await client.deleteTeam(google: proof, phrase: "delete team", nonce: "n")
        }
        await refused(SessionServer.wrongApple) {
            _ = try await client.deleteTeam(apple: apple, appleNonce: AppleNonce(nonce: "n2"), phrase: "delete team", nonce: "n")
        }
        await refused(SessionServer.spentProof) {
            _ = try await client.deleteOwnAccount(google: proof, phrase: "delete my account", nonce: "n")
        }
        await refused(SessionServer.wrongApple) {
            _ = try await client.deleteOwnAccount(
                apple: apple, appleNonce: AppleNonce(nonce: "n3"), phrase: "delete my account", nonce: "n")
        }

        XCTAssertEqual(store.saved, saved)
        XCTAssertEqual(store.clears, 0)
        XCTAssertTrue(client.hasSession)
        // Each was sent once, on the tokens it had: no refresh, no second
        // try. A proof and an Apple nonce work once, and the server counts
        // every refused one.
        XCTAssertEqual(Array(server.paths().dropFirst()), [
            "/api/account/deletion-request", "/api/account/deletion-request",
            "/api/account/tenant-deletion", "/api/account/tenant-deletion",
            "/api/account/self-deletion", "/api/account/self-deletion",
        ])
        _ = try await client.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")

        // The canary: on the same server a 401 anywhere else, and one the
        // refresh cannot mend, does end the session.
        server.honours = false
        server.refreshAllowed = false
        do {
            _ = try await client.googleConfirmation(for: .accountDeletion)
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertEqual(Array(server.paths().suffix(2)), ["/api/account/confirm/google", "/api/app/refresh"])
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)
    }

    func testOnlyAPOSTToTheTwoDeletionsIsSpared() async throws {
        // GET /api/account/tenant-deletion describes the deletion and carries
        // no confirmation, so its 401 is about the session.
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        try await signIn(client)
        server.honours = false
        server.refreshAllowed = false
        do {
            _ = try await client.teamDeletionImpact()
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertEqual(server.requests[1].httpMethod, "GET")
        XCTAssertEqual(Array(server.paths().dropFirst()), ["/api/account/tenant-deletion", "/api/app/refresh"])
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)
    }

    // MARK: One address

    func testASessionKeptForAnotherAddressIsDeletedNotUsed() async throws {
        let server = SessionServer()
        let store = MemorySessionStore(kept("ja1.theirs", host: "other.example.com"))
        let client = try launch(server, store)
        XCTAssertFalse(client.restoreSession())
        XCTAssertNil(store.saved)
        XCTAssertEqual(store.clears, 1)
        _ = try? await client.leads()
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Authorization"))

        // The canary: the same record for this address is used.
        let mine = MemorySessionStore(kept("ja1.mine"))
        let same = try launch(server, mine)
        XCTAssertTrue(same.restoreSession())
        _ = try await same.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.mine")
    }

    func testChangingOrForgettingTheAddressClearsTheStore() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        try await signIn(client)
        XCTAssertNotNil(store.saved)

        // The same address again changes nothing.
        try client.useOrigin(address)
        XCTAssertNotNil(store.saved)
        XCTAssertTrue(client.hasSession)

        try client.useOrigin("https://other.example.com")
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)

        try await signIn(client)
        XCTAssertEqual(store.saved?.host, "other.example.com")
        client.clearOrigin()
        XCTAssertNil(store.saved)
        XCTAssertNil(client.origin)
    }

    // MARK: A store that refuses says so

    func testAStoreThatRefusesIsCountedAndSignInStillWorks() async throws {
        let server = SessionServer()
        let store = RefusingStore()
        store.refuseSave = true
        let client = try launch(server, store)
        XCTAssertEqual(client.sessionStoreFailures, 0)
        XCTAssertNil(client.sessionStoreError)

        try await signIn(client)
        XCTAssertTrue(client.hasSession)
        _ = try await client.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")
        XCTAssertEqual(client.sessionStoreFailures, 1)
        XCTAssertEqual(client.sessionStoreError, "Keychain save failed (status -34018)")
        XCTAssertFalse(client.sessionStoreError?.contains("ja1.first") == true)
        XCTAssertNil(store.inner.saved)

        // A delete that fails is counted too: the session may still be there.
        let stuck = RefusingStore()
        let other = try launch(server, stuck)
        try await signIn(other)
        XCTAssertEqual(other.sessionStoreFailures, 0, "the canary: a store that works is not counted")
        stuck.refuseClear = true
        await other.logout()
        XCTAssertFalse(other.hasSession)
        XCTAssertGreaterThan(other.sessionStoreFailures, 0)
        XCTAssertEqual(other.sessionStoreError, "Keychain delete failed (status -25308)")

        // A read that fails leaves the person signed out for this launch,
        // and leaves the saved session in place so the next launch can try.
        let blind = RefusingStore()
        try blind.inner.save(kept())
        blind.refuseLoad = true
        let third = try launch(server, blind)
        XCTAssertFalse(third.restoreSession())
        XCTAssertFalse(third.hasSession)
        XCTAssertEqual(third.sessionStoreFailures, 1)
        XCTAssertNotNil(blind.inner.saved, "a refused read must not wipe a still-valid session")
        XCTAssertEqual(blind.inner.clears, 0)

        // The canary: once the store can be read again, the same record signs in.
        blind.refuseLoad = false
        let fourth = try launch(server, blind)
        XCTAssertTrue(fourth.restoreSession())
        XCTAssertTrue(fourth.hasSession)
    }

    func testASavedSessionNeverPrintsACredential() throws {
        let saved = SavedSession(
            host: "team.example.com",
            tokens: AppTokens(accessToken: "access-secret", refreshToken: "refresh-secret", deviceId: "dev_1"),
            tokensExpire: Date())
        for text in ["\(saved)", String(describing: saved), String(reflecting: saved)] {
            XCTAssertFalse(text.contains("secret"), text)
            XCTAssertTrue(text.contains("tokens: held"))
            XCTAssertTrue(text.contains("team.example.com"))
        }
        // It does round-trip whole.
        let data = try JSONEncoder().encode(saved)
        XCTAssertTrue(String(decoding: data, as: UTF8.self).contains("refresh-secret"))
        XCTAssertEqual(try JSONDecoder().decode(SavedSession.self, from: data), saved)
    }

    func testTheDeviceStoreIsNamedAfterTheBundle() {
        XCTAssertTrue(DeviceSessionStore.service.hasSuffix(".session"))
        if let bundle = Bundle.main.bundleIdentifier {
            XCTAssertEqual(DeviceSessionStore.service, "\(bundle).session")
        }
        #if canImport(Security)
        XCTAssertTrue(DeviceSessionStore.make() is KeychainSessionStore)
        #else
        XCTAssertNil(DeviceSessionStore.make())
        #endif
    }

    #if canImport(Security)
    /// The real Keychain, under a service of its own. Skipped, out loud,
    /// where a test process is not allowed one.
    func testTheKeychainStoreKeepsReplacesAndDeletes() throws {
        let store = KeychainSessionStore(service: "JarvisKitTests.\(UUID().uuidString)")
        let first = SavedSession(
            host: "team.example.com",
            tokens: AppTokens(accessToken: "one", refreshToken: "r", deviceId: "d"), tokensExpire: Date(timeIntervalSince1970: 1_700_000_000))
        do {
            try store.save(first)
        } catch let SessionStoreError.keychain(_, status) {
            throw XCTSkip("no Keychain for this test process (status \(status))")
        }
        defer { try? store.clear() }
        XCTAssertEqual(try store.load(), first)

        let second = SavedSession(
            host: "team.example.com",
            tokens: AppTokens(accessToken: "a", refreshToken: "r", deviceId: "d"), tokensExpire: Date(timeIntervalSince1970: 1_800_000_000))
        try store.save(second)
        XCTAssertEqual(try store.load(), second)

        // Another service does not see it.
        XCTAssertNil(try KeychainSessionStore(service: "JarvisKitTests.other.\(UUID().uuidString)").load())

        try store.clear()
        XCTAssertNil(try store.load())
        try store.clear()
    }
    #endif
}
