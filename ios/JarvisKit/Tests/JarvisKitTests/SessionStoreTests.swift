import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

/// A server with one switch: whether it still honours the session.
private final class SessionServer: HTTPTransport {
    var requests: [URLRequest] = []
    /// What the next sign-in hands out.
    var cookie = "jarvis_session=cookie-one; Path=/; HttpOnly"
    var access = "ja1.first"
    var refresh = "r1"
    var expiresIn = 3600
    /// Signed-in routes answer 401 while this is false.
    var honours = true
    var refreshAllowed = true
    var pinIsRight = true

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
        var headers: [String: String] = [:]
        let signed = request.value(forHTTPHeaderField: "Cookie") != nil
            || request.value(forHTTPHeaderField: "Authorization") != nil

        switch path {
        case "/api/login":
            if pinIsRight {
                headers["Set-Cookie"] = cookie
                body = #"{"ok":true,"person_key":"dana","role":"owner"}"#
            } else {
                status = 401
                body = #"{"detail":"That PIN is not right."}"#
            }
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
        case "/api/logout":
            headers["Set-Cookie"] = "jarvis_session=; Path=/; Max-Age=0"
        case "/api/app/signout":
            break
        case "/api/account/deletion-request", "/api/account/tenant-deletion":
            if !signed || !honours {
                status = 401
                body = #"{"detail":"Not authenticated."}"#
            } else {
                // A session the server honours, and a PIN it does not.
                status = 401
                body = #"{"detail":"That PIN is not right."}"#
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
        return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: headers)!)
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

    // MARK: Saved on sign-in, restored on launch

    func testAPINSessionIsSavedAndRestoredOnTheNextLaunch() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()

        let first = try launch(server, store)
        XCTAssertFalse(first.restoreSession(), "nothing was saved yet")
        XCTAssertNil(store.saved)
        _ = try await first.login(personKey: "dana", pin: "4821")
        XCTAssertEqual(store.saved, SavedSession(
            host: "team.example.com", cookies: [.init(name: "jarvis_session", value: "cookie-one")]))
        XCTAssertEqual(store.saves, 1)

        // The canary: a launch that does not restore sends nothing.
        let cold = try launch(server, store)
        XCTAssertFalse(cold.hasSession)
        do {
            _ = try await JarvisClient(transport: server, aiConsent: true).session()
            XCTFail("expected no origin")
        } catch {}
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Cookie"))

        let second = try launch(server, store)
        XCTAssertTrue(second.restoreSession())
        XCTAssertTrue(second.hasSession)
        let session = try await second.session()
        XCTAssertEqual(session.displayName, "Dana Whitfield")
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Cookie"), "jarvis_session=cookie-one")
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Authorization"))
        // Nothing changed, so nothing was written again.
        XCTAssertEqual(store.saves, 1)
        XCTAssertEqual(store.clears, 0)
    }

    func testThePINIsNeverSaved() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        _ = try await client.login(personKey: "dana", pin: "4821-9033")
        let written = String(decoding: try JSONEncoder().encode(try XCTUnwrap(store.saved)), as: UTF8.self)
        XCTAssertFalse(written.contains("4821"))
        // The canary: the PIN did go to the server, and the cookie is in what was written.
        XCTAssertTrue(String(decoding: server.requests[0].httpBody ?? Data(), as: UTF8.self).contains("4821-9033"))
        XCTAssertTrue(written.contains("cookie-one"))
    }

    func testGoogleTokensAreSavedRestoredAndARotationIsKept() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()

        let first = try launch(server, store)
        try await first.exchange(code: "one-time", verifier: "v", deviceName: "iPhone")
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.first")
        XCTAssertEqual(store.saved?.tokens?.refreshToken, "r1")
        XCTAssertEqual(store.saved?.tokens?.deviceId, "dev_1")
        XCTAssertEqual(store.saved?.cookies, [])
        let expires = try XCTUnwrap(store.saved?.tokensExpire)
        XCTAssertEqual(expires.timeIntervalSinceNow, 3600, accuracy: 5)

        let second = try launch(server, store)
        XCTAssertTrue(second.restoreSession())
        XCTAssertTrue(second.hasDeviceSession)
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

    // MARK: Cleared on sign-out

    func testSignOutClearsTheStore() async throws {
        for google in [false, true] {
            let server = SessionServer()
            let store = MemorySessionStore()
            let client = try launch(server, store)
            if google {
                try await client.exchange(code: "c", verifier: "v", deviceName: "iPhone")
            } else {
                _ = try await client.login(personKey: "dana", pin: "4821")
            }
            XCTAssertNotNil(store.saved, "the canary: there was something to clear")
            XCTAssertTrue(client.hasSession)

            await client.logout()
            XCTAssertEqual(server.last.url?.path, google ? "/api/app/signout" : "/api/logout")
            XCTAssertNil(store.saved)
            XCTAssertGreaterThan(store.clears, 0)
            XCTAssertFalse(client.hasSession)

            let next = try launch(server, store)
            XCTAssertFalse(next.restoreSession())
            XCTAssertFalse(next.hasSession)
        }
    }

    func testSignOutClearsTheStoreEvenWhenTheServerCannotBeReached() async throws {
        struct Offline: Error {}
        final class Dead: HTTPTransport {
            func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) { throw Offline() }
        }
        let store = MemorySessionStore(SavedSession(
            host: "team.example.com", cookies: [.init(name: "jarvis_session", value: "cookie-one")]))
        let client = JarvisClient(transport: Dead(), sessionStore: store)
        try client.useOrigin(address)
        XCTAssertTrue(client.restoreSession())
        await client.logout()
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)
    }

    // MARK: Cleared on 401

    func testA401ClearsTheStoreAndStopsSendingTheCookie() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        _ = try await client.login(personKey: "dana", pin: "4821")
        _ = try await client.leads()
        XCTAssertNotNil(store.saved, "the canary: a 200 keeps the session")
        XCTAssertEqual(store.clears, 0)

        server.honours = false
        do {
            _ = try await client.leads()
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertNil(store.saved)
        XCTAssertEqual(store.clears, 1)
        XCTAssertFalse(client.hasSession)

        // The dead cookie is not offered again, now or on the next launch.
        server.honours = true
        _ = try? await client.leads()
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Cookie"))
        XCTAssertFalse(try launch(server, store).restoreSession())
    }

    func testARestoredSessionTheServerRefusesIsClearedOnLaunch() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        _ = try await launch(server, store).login(personKey: "dana", pin: "4821")

        // Twelve hours later the cookie has run out.
        server.honours = false
        let next = try launch(server, store)
        XCTAssertTrue(next.restoreSession())
        do {
            _ = try await next.session()
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Cookie"), "jarvis_session=cookie-one")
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
        _ = try await client.login(personKey: "dana", pin: "4821")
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
        let saved = SavedSession(host: "team.example.com", cookies: [.init(name: "jarvis_session", value: "cookie-one")])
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

    // MARK: A wrong PIN is not a dead session

    func testAWrongPINDoesNotEndTheSession() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        _ = try await client.login(personKey: "dana", pin: "4821")
        let saved = try XCTUnwrap(store.saved)

        do {
            _ = try await client.requestAccountDeletion(pin: "0000")
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertEqual(error.serverMessage, "That PIN is not right.")
        }
        do {
            _ = try await client.deleteTeam(pin: "0000", phrase: "delete team", nonce: "n")
            XCTFail("expected 401")
        } catch let error as JarvisError {
            XCTAssertTrue(error.isUnauthorized)
        }
        XCTAssertEqual(store.saved, saved)
        XCTAssertEqual(store.clears, 0)
        XCTAssertTrue(client.hasSession)
        _ = try await client.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Cookie"), "jarvis_session=cookie-one")

        // A wrong PIN at sign-in leaves nothing behind either.
        let fresh = SessionServer()
        fresh.pinIsRight = false
        let empty = MemorySessionStore()
        let signedOut = try launch(fresh, empty)
        do {
            _ = try await signedOut.login(personKey: "dana", pin: "0000")
            XCTFail("expected 401")
        } catch {}
        XCTAssertNil(empty.saved)
        XCTAssertEqual(empty.saves, 0)
        XCTAssertFalse(signedOut.hasSession)
    }

    // MARK: One address

    func testASessionKeptForAnotherAddressIsDeletedNotUsed() async throws {
        let server = SessionServer()
        let store = MemorySessionStore(SavedSession(
            host: "other.example.com", cookies: [.init(name: "jarvis_session", value: "theirs")]))
        let client = try launch(server, store)
        XCTAssertFalse(client.restoreSession())
        XCTAssertNil(store.saved)
        XCTAssertEqual(store.clears, 1)
        _ = try? await client.leads()
        XCTAssertNil(server.last.value(forHTTPHeaderField: "Cookie"))

        // The canary: the same record for this address is used.
        let mine = MemorySessionStore(SavedSession(
            host: "team.example.com", cookies: [.init(name: "jarvis_session", value: "mine")]))
        let same = try launch(server, mine)
        XCTAssertTrue(same.restoreSession())
        _ = try await same.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Cookie"), "jarvis_session=mine")
    }

    func testChangingOrForgettingTheAddressClearsTheStore() async throws {
        let server = SessionServer()
        let store = MemorySessionStore()
        let client = try launch(server, store)
        _ = try await client.login(personKey: "dana", pin: "4821")
        XCTAssertNotNil(store.saved)

        // The same address again changes nothing.
        try client.useOrigin(address)
        XCTAssertNotNil(store.saved)
        XCTAssertTrue(client.hasSession)

        try client.useOrigin("https://other.example.com")
        XCTAssertNil(store.saved)
        XCTAssertFalse(client.hasSession)

        _ = try await client.login(personKey: "dana", pin: "4821")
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

        _ = try await client.login(personKey: "dana", pin: "4821")
        XCTAssertTrue(client.hasSession)
        _ = try await client.leads()
        XCTAssertEqual(server.last.value(forHTTPHeaderField: "Cookie"), "jarvis_session=cookie-one")
        XCTAssertEqual(client.sessionStoreFailures, 1)
        XCTAssertEqual(client.sessionStoreError, "Keychain save failed (status -34018)")
        XCTAssertFalse(client.sessionStoreError?.contains("cookie-one") == true)
        XCTAssertNil(store.inner.saved)

        // A delete that fails is counted too: the session may still be there.
        let stuck = RefusingStore()
        let other = try launch(server, stuck)
        _ = try await other.login(personKey: "dana", pin: "4821")
        XCTAssertEqual(other.sessionStoreFailures, 0, "the canary: a store that works is not counted")
        stuck.refuseClear = true
        await other.logout()
        XCTAssertFalse(other.hasSession)
        XCTAssertGreaterThan(other.sessionStoreFailures, 0)
        XCTAssertEqual(other.sessionStoreError, "Keychain delete failed (status -25308)")

        // And a read that fails leaves the person signed out, not half in.
        let blind = RefusingStore()
        try blind.inner.save(SavedSession(host: "team.example.com", cookies: [.init(name: "jarvis_session", value: "x")]))
        blind.refuseLoad = true
        let third = try launch(server, blind)
        XCTAssertFalse(third.restoreSession())
        XCTAssertFalse(third.hasSession)
        XCTAssertEqual(third.sessionStoreFailures, 1)
        XCTAssertNil(blind.inner.saved)
    }

    func testASavedSessionNeverPrintsACredential() throws {
        let saved = SavedSession(
            host: "team.example.com", cookies: [.init(name: "jarvis_session", value: "cookie-secret")],
            tokens: AppTokens(accessToken: "access-secret", refreshToken: "refresh-secret", deviceId: "dev_1"),
            tokensExpire: Date())
        for text in ["\(saved)", String(describing: saved), String(reflecting: saved)] {
            XCTAssertFalse(text.contains("secret"), text)
            XCTAssertTrue(text.contains("jarvis_session"))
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
        let first = SavedSession(host: "team.example.com", cookies: [.init(name: "jarvis_session", value: "one")])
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
