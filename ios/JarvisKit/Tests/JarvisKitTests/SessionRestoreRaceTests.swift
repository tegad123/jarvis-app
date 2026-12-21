import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

/// A refresh server that spends a refresh token once, the way app/devices.py
/// does: the first trade rotates it, a second trade of the spent token is 401.
private actor RotatingRefreshServer: HTTPTransport {
    private var refresh = "r1"
    private var access = "ja1.stale"
    private(set) var refreshCalls = 0
    var delayRefreshNanoseconds: UInt64 = 50_000_000

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let path = request.url?.path ?? ""
        if path == "/api/app/refresh" {
            try await Task.sleep(nanoseconds: delayRefreshNanoseconds)
            let body = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? [String: Any]) ?? [:]
            let sent = body["refresh_token"] as? String
            refreshCalls += 1
            guard sent == refresh else {
                return reply(request, 401, #"{"detail":"Sign in again on this phone."}"#)
            }
            refresh = "r2"
            access = "ja1.fresh"
            let json = """
            {"access_token":"\(access)","refresh_token":"\(refresh)","device_id":"dev_1","expires_in":3600,"token_type":"Bearer","person_key":"dana","role":"owner","tenant":"t"}
            """
            return reply(request, 200, json)
        }
        let signed = request.value(forHTTPHeaderField: "Authorization")
        if signed != "Bearer \(access)" {
            return reply(request, 401, #"{"detail":"Session expired."}"#)
        }
        if path == "/api/session" {
            return reply(request, 200, #"{"ok":true,"authenticated":true,"person_key":"dana","role":"owner","display_name":"Dana Whitfield"}"#)
        }
        return reply(request, 200, #"{"leads":[]}"#)
    }

    private func reply(_ request: URLRequest, _ status: Int, _ body: String) -> (Data, HTTPURLResponse) {
        (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: [:])!)
    }
}

private struct Offline: Error {}

private final class OfflineTransport: HTTPTransport {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) { throw Offline() }
}

/// Encodes and decodes the way the Keychain store does, so a Date or token
/// field that cannot round-trip fails here rather than on the next launch.
private final class JSONSessionStore: SessionStore {
    var data: Data?
    var clears = 0

    func load() throws -> SavedSession? {
        guard let data else { return nil }
        guard let saved = try? JSONDecoder().decode(SavedSession.self, from: data) else {
            throw SessionStoreError.unreadable
        }
        return saved
    }

    func save(_ session: SavedSession) throws {
        data = try JSONEncoder().encode(session)
    }

    func clear() throws {
        data = nil
        clears += 1
    }
}

final class SessionRestoreRaceTests: XCTestCase {
    func testTwoLaunchChecksDoNotSpendTheRefreshTokenTwice() async throws {
        let server = RotatingRefreshServer()
        let store = MemorySessionStore(SavedSession(
            host: "team.example.com",
            tokens: AppTokens(accessToken: "ja1.stale", refreshToken: "r1", deviceId: "dev_1", expiresIn: 3600),
            tokensExpire: Date().addingTimeInterval(-30)))
        let client = JarvisClient(transport: server, sessionStore: store)
        try client.useOrigin("https://team.example.com")
        XCTAssertTrue(client.restoreSession())

        async let first = client.session()
        async let second = client.session()
        let one = try await first
        let two = try await second

        XCTAssertEqual(one.displayName, "Dana Whitfield")
        XCTAssertEqual(two.displayName, "Dana Whitfield")
        XCTAssertTrue(client.hasSession, "a shared refresh must not sign the phone out")
        XCTAssertEqual(store.saved?.tokens?.refreshToken, "r2")
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.fresh")
        let calls = await server.refreshCalls
        XCTAssertEqual(calls, 1, "the spent refresh token must not be offered twice")
    }

    func testANetworkFailureOnLaunchLeavesTheSavedSessionInPlace() async throws {
        let store = MemorySessionStore(SavedSession(
            host: "team.example.com",
            tokens: AppTokens(
                accessToken: "ja1.kept", refreshToken: "r1", deviceId: "dev_1",
                expiresIn: 3600, personKey: "dana", role: "owner"),
            tokensExpire: Date().addingTimeInterval(1800)))
        let client = JarvisClient(transport: OfflineTransport(), sessionStore: store)
        try client.useOrigin("https://team.example.com")
        XCTAssertTrue(client.restoreSession())
        do {
            _ = try await client.session()
            XCTFail("expected the offline transport to throw")
        } catch is Offline {
        }
        XCTAssertTrue(client.hasSession)
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.kept")
        XCTAssertEqual(store.clears, 0)
        XCTAssertEqual(client.restoredSession()?.personKey, "dana")
        XCTAssertEqual(client.restoredSession()?.role, "owner")
    }

    func testASessionSurvivesTheJSONTheKeychainWouldStore() async throws {
        let server = RotatingRefreshServer()
        let store = JSONSessionStore()
        let first = JarvisClient(transport: server, sessionStore: store)
        try first.useOrigin("https://team.example.com")
        try store.save(SavedSession(
            host: "team.example.com",
            tokens: AppTokens(
                accessToken: "ja1.stale", refreshToken: "r1", deviceId: "dev_1",
                expiresIn: 3600, personKey: "dana", role: "owner", tenant: "t"),
            tokensExpire: Date().addingTimeInterval(1800)))

        let next = JarvisClient(transport: server, sessionStore: store)
        try next.useOrigin("https://team.example.com")
        XCTAssertTrue(next.restoreSession())
        let session = try await next.session()
        XCTAssertEqual(session.personKey, "dana")
        XCTAssertNotNil(store.data)
        XCTAssertEqual(store.clears, 0)
    }

    func testAppleSignInIsSavedAndRestoredOnTheNextLaunch() async throws {
        final class AppleServer: HTTPTransport {
            func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
                let path = request.url?.path ?? ""
                let body: String
                let status: Int
                switch path {
                case "/api/app/apple":
                    status = 200
                    body = #"{"access_token":"ja1.apple","refresh_token":"r-apple","device_id":"dev_9","expires_in":3600,"token_type":"Bearer","person_key":"omar","role":"member","tenant":"t"}"#
                case "/api/session":
                    if request.value(forHTTPHeaderField: "Authorization") == "Bearer ja1.apple" {
                        status = 200
                        body = #"{"ok":true,"authenticated":true,"person_key":"omar","role":"member","display_name":"Omar"}"#
                    } else {
                        status = 401
                        body = #"{"detail":"Not authenticated."}"#
                    }
                default:
                    status = 200
                    body = "{}"
                }
                return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: [:])!)
            }
        }

        let store = MemorySessionStore()
        let server = AppleServer()
        let first = JarvisClient(transport: server, sessionStore: store)
        try first.useOrigin("https://team.example.com")
        try await first.signInWithApple(
            AppleCredential(identityToken: "header.claims.signature", authorizationCode: nil),
            nonce: AppleNonce(nonce: "n"), deviceName: "iPhone")
        XCTAssertEqual(store.saved?.tokens?.accessToken, "ja1.apple")
        XCTAssertEqual(store.saved?.tokens?.refreshToken, "r-apple")

        let next = JarvisClient(transport: server, sessionStore: store)
        try next.useOrigin("https://team.example.com")
        XCTAssertTrue(next.restoreSession())
        let session = try await next.session()
        XCTAssertEqual(session.displayName, "Omar")
        XCTAssertEqual(session.personKey, "omar")
    }
}
