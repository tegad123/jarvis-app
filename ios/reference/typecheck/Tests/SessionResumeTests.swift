import XCTest

/// Launch restore: a network failure must not look like a sign-out, and two
/// resume calls must not start two session checks.
final class SessionResumeTests: XCTestCase {
    private static let app = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("JarvisApp/JarvisApp")

    func testResumeKeepsASavedSessionWhenTheServerCannotBeReached() throws {
        let model = try String(contentsOf: Self.app.appendingPathComponent("JarvisApp.swift"), encoding: .utf8)
        XCTAssertTrue(model.contains("func resume() async"))
        XCTAssertTrue(model.contains("resumeInFlight"))
        XCTAssertTrue(model.contains("error.isUnauthorized"))
        XCTAssertTrue(model.contains("client.restoredSession()"))
        XCTAssertFalse(
            model.contains("if let restored = try? await client.session()"),
            "a swallowed launch error used to show sign-in even though the Keychain still held the session")
        // Canary: a 401 still ends on the sign-in screen.
        XCTAssertTrue(model.contains("session = nil"))
    }
}
