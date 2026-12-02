import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

final class FakeTransport: HTTPTransport {
    struct Call {
        var method: String
        var path: String
        var body: Data?
        var authorization: String?
    }
    var calls: [Call] = []
    var handler: ((URLRequest) throws -> (Int, Data))?
    var streamBody: Data?

    private func record(_ request: URLRequest) {
        calls.append(Call(
            method: request.httpMethod ?? "",
            path: request.url?.path ?? "",
            body: request.httpBody,
            authorization: request.value(forHTTPHeaderField: "Authorization")
        ))
    }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        record(request)
        let (status, data) = try handler?(request) ?? (200, Data("{}".utf8))
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: [:])!
        return (data, response)
    }

    func stream(_ request: URLRequest) -> AsyncThrowingStream<Data, Error> {
        record(request)
        let body = streamBody ?? Data()
        return AsyncThrowingStream { continuation in
            continuation.yield(body)
            continuation.finish()
        }
    }
}

/// What POST /api/app/exchange answers: this phone's tokens.
let phoneTokensJSON = """
{"access_token":"ja1.first","refresh_token":"r1","device_id":"dev_1","expires_in":3600,"token_type":"Bearer","person_key":"dana","role":"owner","tenant":"t"}
"""

final class Box { var n = 0 }

final class JarvisKitTests: XCTestCase {
    func testOriginRejectsHTTPAndCredentials() {
        XCTAssertEqual(TenantOrigin.parse("http://example.com").map(\.host), .failure(.notHTTPS))
        XCTAssertEqual(TenantOrigin.parse("https://user:secret@example.com").map(\.host), .failure(.credentialsInURL))
        XCTAssertEqual(TenantOrigin.parse("  https://team.example.com/app  ").map(\.host), .success("team.example.com"))
    }

    func testDeniedConsentDoesNotDispatchChat() async throws {
        let fake = FakeTransport()
        let client = JarvisClient(transport: fake, aiConsent: false)
        try client.useOrigin("https://team.example.com")
        var iterator = client.sendChat(message: "hello").makeAsyncIterator()
        do {
            _ = try await iterator.next()
            XCTFail("expected consent refusal")
        } catch JarvisError.consentRequired {
            XCTAssertTrue(fake.calls.isEmpty)
        }
    }

    func testConsentedChatParsesDeltasAndPostsDirectThread() async throws {
        let fake = FakeTransport()
        fake.streamBody = Data("{\"type\":\"delta\",\"text\":\"Hi\"}\n{\"type\":\"done\"}\n".utf8)
        let client = JarvisClient(transport: fake, aiConsent: true)
        try client.useOrigin("https://team.example.com")
        var texts: [ChatLine] = []
        for try await line in client.sendChat(message: "hello") { texts.append(line) }
        XCTAssertEqual(texts.map(\.kind), [.delta, .done])
        XCTAssertEqual(texts.first?.text, "Hi")
        let body = try JSONSerialization.jsonObject(with: fake.calls[0].body!) as? [String: Any]
        XCTAssertEqual(body?["thread_id"] as? String, "direct")
        XCTAssertEqual(body?["message"] as? String, "hello")
        XCTAssertEqual(fake.calls[0].path, "/api/chat")
    }

    func testServerErrorIsTheDetailNotTheBodyDump() async throws {
        let fake = FakeTransport()
        fake.handler = { _ in (403, Data("{\"detail\":\"Ask is switched off for this person.\"}".utf8)) }
        let client = JarvisClient(transport: fake)
        try client.useOrigin("https://team.example.com")
        do {
            _ = try await client.leads()
            XCTFail("expected http")
        } catch JarvisError.http(let code, let message) {
            XCTAssertEqual(code, 403)
            XCTAssertEqual(message, "Ask is switched off for this person.")
        }
    }

    func testLeadTouchAndApprovalUseTheRealPaths() async throws {
        let fake = FakeTransport()
        fake.handler = { request in
            if request.url?.path == "/api/leads/ld_1" {
                return (200, Data("{\"lead\":{\"lead_id\":\"ld_1\",\"name\":\"Ada\",\"status\":\"No Response\",\"pipeline\":\"New\"},\"timeline\":[{\"kind\":\"call\",\"note\":\"left a voicemail\",\"reached\":false}]}".utf8))
            }
            return (200, Data("{\"ok\":true}".utf8))
        }
        let client = JarvisClient(transport: fake)
        try client.useOrigin("https://team.example.com")
        let detail = try await client.logContact(leadID: "ld_1", kind: "call", note: "left a voicemail", reached: false, nextDate: nil)
        XCTAssertEqual(detail.lead.pipeline, "New")
        XCTAssertEqual(detail.timeline.first?.reached, false)
        let touch = fake.calls[0]
        XCTAssertEqual(touch.path, "/api/leads/ld_1/touches")
        let touchBody = try JSONSerialization.jsonObject(with: touch.body!) as? [String: Any]
        XCTAssertEqual(touchBody?["kind"] as? String, "call")
        XCTAssertEqual(touchBody?["reached"] as? Bool, false)

        try await client.decide(approvalID: "apr_1", approve: true)
        XCTAssertEqual(fake.calls[2].path, "/api/approvals/apr_1")
        let decision = try JSONSerialization.jsonObject(with: fake.calls[2].body!) as? [String: Any]
        XCTAssertEqual(decision?["decision"] as? String, "approved")
    }

    func testDeletionRequestStaysPending() async throws {
        let fake = FakeTransport()
        fake.handler = { request in
            if request.url?.path == "/api/app/exchange" { return (200, Data(phoneTokensJSON.utf8)) }
            XCTAssertEqual(request.url?.path, "/api/account/deletion-request")
            let body = try JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? [String: Any]
            XCTAssertEqual(body?["confirm"] as? String, "request-account-deletion")
            XCTAssertEqual(body?["google_proof"] as? String, "proof-from-a-fresh-sign-in")
            XCTAssertNil(body?["pin"])
            XCTAssertNil(body?["passphrase"])
            let json = "{\"ok\":true,\"deleted\":false,\"deactivated\":true,\"deletion\":\"pending\",\"person_key\":\"omar\",\"detail\":\"Sign-in is turned off and a deletion request is recorded. Leads, tasks, and messages were not deleted.\"}"
            return (200, Data(json.utf8))
        }
        let client = JarvisClient(transport: fake)
        try client.useOrigin("https://team.example.com")
        try await client.exchange(code: "c", verifier: "v", deviceName: "iPhone")
        XCTAssertTrue(client.hasSession)
        let receipt = try await client.requestAccountDeletion(
            google: GoogleProof(proof: "proof-from-a-fresh-sign-in", dated: true))
        XCTAssertFalse(receipt.deleted)
        XCTAssertEqual(receipt.deletion, "pending")
        // The sign-in is off, so the phone does not keep its tokens.
        XCTAssertFalse(client.hasSession)
    }

    func testTeamDeletionIsSeparateAndKeepsTheLimits() async throws {
        let fake = FakeTransport()
        fake.handler = { request in
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.url?.path, "/api/account/tenant-deletion")
            XCTAssertEqual(request.value(forHTTPHeaderField: "X-Jarvis-Confirm"), "delete-tenant")
            let body = try JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? [String: Any]
            XCTAssertEqual(body?["confirm"] as? String, "delete alpha")
            XCTAssertEqual(body?["nonce"] as? String, "once")
            XCTAssertEqual(body?["google_proof"] as? String, "proof-from-a-fresh-sign-in")
            XCTAssertNil(body?["pin"])
            let json = """
            {"ok":true,"action":"team-deleted","deleted_local":true,"sign_in_blocked":true,"removed":["leads"],"still_exists":["The Gmail mailbox was not deleted or disconnected at Google."],"detail":"This team's records stored by this Jarvis were deleted, and sign-in is off."}
            """
            return (200, Data(json.utf8))
        }
        let client = JarvisClient(transport: fake)
        try client.useOrigin("https://team.example.com")
        let receipt = try await client.deleteTeam(
            google: GoogleProof(proof: "proof-from-a-fresh-sign-in", dated: true), phrase: "delete alpha", nonce: "once")
        XCTAssertEqual(receipt.action, "team-deleted")
        XCTAssertTrue(receipt.stillExists[0].contains("Gmail"))
        XCTAssertFalse(receipt.detail.contains("Google account was deleted"))
    }

    func testFeatureFlagDoesNotStopTheRequest() async throws {
        let fake = FakeTransport()
        fake.handler = { _ in (200, Data("{\"tasks\":[{\"task_id\":\"t1\",\"title\":\"Call back\"}]}".utf8)) }
        let client = JarvisClient(transport: fake)
        try client.useOrigin("https://team.example.com")
        let tasks = try await client.tasks()
        XCTAssertEqual(tasks.first?.title, "Call back")
        let session = SessionInfo(ok: true, authenticated: true, personKey: "omar", role: "member", displayName: "Omar", features: ["ask": false, "leads": true])
        XCTAssertFalse(session.allows("ask"))
        XCTAssertTrue(session.allows("leads"))
        XCTAssertTrue(session.allows("tasks"))
    }
}

final class SessionScopeTests: XCTestCase {
    func testSwitchingHostDropsTheTokens() async throws {
        let fake = FakeTransport()
        fake.handler = { request in
            if request.url?.path == "/api/app/exchange" { return (200, Data(phoneTokensJSON.utf8)) }
            return (200, Data("{\"leads\":[]}".utf8))
        }
        let client = JarvisClient(transport: fake)
        try client.useOrigin("https://a.example.com")
        try await client.exchange(code: "c", verifier: "v", deviceName: "iPhone")
        _ = try await client.leads()
        XCTAssertEqual(fake.calls.last?.authorization, "Bearer ja1.first", "the canary: a's tokens do go to a")

        try client.useOrigin("https://b.example.com")
        XCTAssertFalse(client.hasSession)
        _ = try await client.leads()
        XCTAssertNil(fake.calls.last?.authorization)
    }
}
