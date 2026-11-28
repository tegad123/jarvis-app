import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

/// The App Review demo tenant offers the PIN and nothing else.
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

    func testTheDemoTenantShowsThePINAndNothingElse() async throws {
        let body = try String(contentsOf: Self.fixture, encoding: .utf8)
        let methods = try await offered(body)
        XCTAssertEqual(methods, AuthMethods(pin: true, passphrase: false, google: false, apple: false))

        let choices = SignInChoices(methods)
        XCTAssertEqual(choices.controls, ["PIN"])
        XCTAssertFalse(choices.google)
        XCTAssertFalse(choices.apple)
        XCTAssertFalse(choices.pinLink, "with no other way in there is nothing for a PIN link to open")
        XCTAssertTrue(choices.pinOpenAtStart)
        XCTAssertEqual(SignInWording.subtitle(methods), "Sign in with your PIN.")
    }

    /// The same reading finds the buttons when a tenant does offer them: what
    /// the demo tenant answered before `google: off`, and a tenant with Apple.
    func testTheSameReadingShowsGoogleAndAppleWhereTheyAreOffered() async throws {
        let before = try await offered(#"{"pin": true, "passphrase": true, "google": true, "apple": false}"#)
        XCTAssertEqual(SignInChoices(before).controls, ["Continue with Google", "Sign in with PIN"])
        XCTAssertFalse(SignInChoices(before).pinOpenAtStart)

        let both = try await offered(#"{"pin": true, "passphrase": true, "google": true, "apple": true}"#)
        XCTAssertEqual(SignInChoices(both).controls, ["Continue with Google", "Continue with Apple", "Sign in with PIN"])

        let googleOnly = try await offered(#"{"pin": false, "passphrase": false, "google": true, "apple": false}"#)
        XCTAssertEqual(SignInChoices(googleOnly).controls, ["Continue with Google"])
    }

    /// The operator passphrase is never a control on the phone, offered or not.
    func testTheOperatorPassphraseIsNeverOnThePhone() {
        for passphrase in [true, false] {
            let choices = SignInChoices(AuthMethods(pin: true, passphrase: passphrase, google: true, apple: true))
            XCTAssertFalse(choices.controls.contains { $0.lowercased().contains("operator") || $0.lowercased().contains("passphrase") })
        }
        XCTAssertEqual(SignInChoices(AuthMethods(pin: false, passphrase: true, google: false, apple: false)).controls, [])
    }
}
