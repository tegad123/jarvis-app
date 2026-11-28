import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

/// The App Review demo tenant signs in with Google and with Apple.
///
/// The body the transport answers with is a file, not a string written here:
/// docs/mobile/fixtures/appreview_auth_methods.json. The server's test
/// (docs/mobile/verify_demo_signin.py) requires that the demo tenant, built
/// from docs/tenants/appreview.yaml, answers GET /api/auth/methods from the
/// public side with exactly that file. So this is what the phone does with
/// what that tenant really sends.
final class DemoTenantSignInTests: XCTestCase {
    private static let fixture = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("docs/mobile/fixtures/appreview_auth_methods.json")

    private func offered(_ body: String) async throws -> AuthMethods {
        let fake = RecordingTransport()
        fake.handler = { request in
            request.url?.path == "/api/auth/methods" ? (200, body) : (404, #"{"detail":"Not Found"}"#)
        }
        let client = JarvisClient(transport: fake, aiConsent: true)
        try client.useOrigin("https://appreview.yamin.io")
        let methods = await client.authMethods()
        XCTAssertEqual(fake.requests.map { $0.url?.path }, ["/api/auth/methods"])
        return methods
    }

    func testTheDemoTenantShowsGoogleAndAppleAndNothingElse() async throws {
        let body = try String(contentsOf: Self.fixture, encoding: .utf8)
        let methods = try await offered(body)
        XCTAssertEqual(methods, AuthMethods(passphrase: false, google: true, apple: true))
        // The canary: the answer was read from the file. What the phone
        // assumes when it cannot ask has Apple off.
        XCTAssertNotEqual(methods, AuthMethods())

        let choices = SignInChoices(methods)
        XCTAssertEqual(choices.controls, ["Continue with Google", "Continue with Apple"])
        XCTAssertTrue(choices.google)
        XCTAssertTrue(choices.apple)
        XCTAssertEqual(SignInWording.subtitle(methods), "Continue with Google or Apple.")
        for words in choices.controls + [SignInWording.subtitle(methods)] {
            XCTAssertFalse(words.lowercased().contains("pin"), words)
        }
    }

    /// The same reading draws only what a tenant offers: one button, the
    /// other, or neither and a sentence.
    func testTheSameReadingShowsOnlyWhatIsOffered() async throws {
        let googleOnly = try await offered(#"{"pin": false, "passphrase": true, "google": true, "apple": false}"#)
        XCTAssertEqual(SignInChoices(googleOnly).controls, ["Continue with Google"])

        let appleOnly = try await offered(#"{"pin": false, "passphrase": false, "google": false, "apple": true}"#)
        XCTAssertEqual(SignInChoices(appleOnly).controls, ["Continue with Apple"])

        // An answer with no `pin` key reads the same.
        let noKey = try await offered(#"{"passphrase": false, "google": true, "apple": true}"#)
        XCTAssertEqual(SignInChoices(noKey).controls, ["Continue with Google", "Continue with Apple"])

        let neither = try await offered(#"{"pin": false, "passphrase": true, "google": false, "apple": false}"#)
        XCTAssertEqual(SignInChoices(neither).controls, [])
        XCTAssertEqual(SignInWording.subtitle(neither), "This Jarvis has no sign-in for the iPhone app.")
    }

    /// The operator passphrase is never a control on the phone, offered or not.
    func testTheOperatorPassphraseIsNeverOnThePhone() {
        for passphrase in [true, false] {
            let choices = SignInChoices(AuthMethods(passphrase: passphrase, google: true, apple: true))
            XCTAssertFalse(choices.controls.contains { $0.lowercased().contains("operator") || $0.lowercased().contains("passphrase") })
        }
        XCTAssertEqual(SignInChoices(AuthMethods(passphrase: true, google: false, apple: false)).controls, [])
    }
}
