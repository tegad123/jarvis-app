import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

final class PushTests: XCTestCase {
    private func signedIn(_ transport: FakeTransport) async throws -> JarvisClient {
        transport.handler = { request in
            request.url?.path == "/api/app/exchange" ? (200, Data(phoneTokensJSON.utf8)) : (200, Data("{}".utf8))
        }
        let client = JarvisClient(transport: transport, aiConsent: true)
        try client.useOrigin("https://team.example.com")
        try await client.exchange(code: "one-time", verifier: "v", deviceName: "iPhone")
        return client
    }

    func testTheTokenIsLowercaseHex() {
        XCTAssertEqual(PushToken.hex(Data([0x00, 0x0f, 0xa0, 0xff])), "000fa0ff")
        XCTAssertEqual(PushToken.hex(Data(repeating: 0xab, count: 32)).count, 64)
    }

    func testRegisteringSendsTheTokenAndEnvironmentWithThePhoneSession() async throws {
        let transport = FakeTransport()
        let client = try await signedIn(transport)
        try await client.registerPushToken(Data([0xde, 0xad, 0xbe, 0xef]), environment: .sandbox)

        let call = try XCTUnwrap(transport.calls.last)
        XCTAssertEqual(call.method, "PUT")
        XCTAssertEqual(call.path, "/api/push/token")
        XCTAssertEqual(call.authorization, "Bearer ja1.first")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: call.body ?? Data()) as? [String: String])
        XCTAssertEqual(body, ["token": "deadbeef", "environment": "sandbox"])
    }

    func testUnregisteringDeletesThePhonesToken() async throws {
        let transport = FakeTransport()
        let client = try await signedIn(transport)
        try await client.unregisterPushToken()
        XCTAssertEqual(transport.calls.last?.method, "DELETE")
        XCTAssertEqual(transport.calls.last?.path, "/api/push/token")
    }

    func testARefusedRegistrationThrowsTheServersSentence() async throws {
        let transport = FakeTransport()
        let client = try await signedIn(transport)
        transport.handler = { _ in (400, Data(#"{"detail":"Notifications are set up from the phone app."}"#.utf8)) }
        do {
            try await client.registerPushToken(Data([1]), environment: .production)
            XCTFail("a 400 must throw")
        } catch let error as JarvisError {
            XCTAssertEqual(error.serverMessage, "Notifications are set up from the phone app.")
        }
    }

    func testATapOpensWhatTheServerNamed() {
        XCTAssertEqual(PushRoute(userInfo: ["jarvis": ["kind": "mention", "thread_id": "ch_1"]]), .thread("ch_1"))
        XCTAssertEqual(PushRoute(userInfo: ["jarvis": ["kind": "channel_message", "thread_id": "ch_2"]]), .thread("ch_2"))
        XCTAssertEqual(PushRoute(userInfo: ["jarvis": ["kind": "approval", "approval_id": "a1"]]), .approvals)
        XCTAssertEqual(PushRoute(userInfo: ["jarvis": ["kind": "task", "task_id": "t1"]]), .tasks)
    }

    func testAnUnknownOrIncompleteNotificationOpensNothing() {
        XCTAssertNil(PushRoute(userInfo: [:]))
        XCTAssertNil(PushRoute(userInfo: ["aps": ["alert": "x"]]))
        XCTAssertNil(PushRoute(userInfo: ["jarvis": ["kind": "mention"]]))
        XCTAssertNil(PushRoute(userInfo: ["jarvis": ["kind": "something_new"]]))
    }
}
