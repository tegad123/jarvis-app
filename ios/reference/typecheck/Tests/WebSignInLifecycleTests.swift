import XCTest
import SwiftUI
@testable import JarvisAppCheck

/// The sign-in sheet's own rules: leaving the app does not drop it, and a
/// cancel that arrives because the app was left is not a tap on Cancel.
/// The UIKit session that follows these rules is not built here.
final class WebSignInLifecycleTests: XCTestCase {
    private static let project = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("JarvisApp")

    func testLeavingTheAppDoesNotDropTheSheet() {
        var life = WebSignInLifecycle()
        XCTAssertFalse(life.held)
        life.start()
        life.scenePhase(.inactive)
        life.scenePhase(.background)
        life.scenePhase(.active)
        // Still the same sheet. A scene change is not a cancel and not a release.
        XCTAssertTrue(life.held)
        XCTAssertEqual(life.returnToken, 2, "inactive and background are two leaves, and neither released it")
        // Canary: the flag can go false, so the assertion above is not stuck.
        life.finish()
        XCTAssertFalse(life.held)
        let token = life.returnToken
        life.scenePhase(.background)
        XCTAssertFalse(life.held)
        XCTAssertEqual(life.returnToken, token, "with no sheet up, a scene change changes nothing")
    }

    func testANewSheetForgetsThePreviousTrip() {
        var life = WebSignInLifecycle()
        life.start()
        life.scenePhase(.background)
        life.finish()
        life.start()
        XCTAssertTrue(life.held)
        XCTAssertFalse(life.leftForeground)
        XCTAssertEqual(life.returnToken, 0)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .cancelled)
    }

    func testCancelWithoutLeavingIsThePersonClosingIt() {
        var life = WebSignInLifecycle()
        life.start()
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .cancelled)
        // Canary: the same callback is an interruption once the app is not in front.
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: false), .interrupted)
    }

    func testCancelWhileAwayIsInterrupted() {
        var life = WebSignInLifecycle()
        life.start()
        life.scenePhase(.background)
        // The callback races the scene becoming active: still this turn, so
        // the sheet did not survive the switch.
        life.scenePhase(.active)
        XCTAssertFalse(life.resumedWithSession)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .interrupted)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: false), .interrupted)
        // Not a cancel at all: the underlying error stands, away or not.
        XCTAssertNil(life.end(canceledLogin: false, applicationActive: false))
        XCTAssertNil(life.end(canceledLogin: false, applicationActive: true))
    }

    func testTheShadeIsNotACancelTapEither() {
        var life = WebSignInLifecycle()
        life.start()
        life.scenePhase(.inactive)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: false), .interrupted)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .interrupted)
    }

    func testCancelAfterTheSheetSurvivesIsThePersonClosingIt() {
        var life = WebSignInLifecycle()
        life.start()
        life.scenePhase(.background)
        let token = life.returnToken
        life.scenePhase(.active)
        life.noteStillHeldAfterReturn(token: token)
        XCTAssertTrue(life.resumedWithSession)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .cancelled)
        // Away again, the survival note no longer applies.
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: false), .interrupted)
    }

    func testAStaleReturnDoesNotExcuseALaterInterruption() {
        var life = WebSignInLifecycle()
        life.start()
        life.scenePhase(.background)
        let first = life.returnToken
        life.scenePhase(.active)
        life.scenePhase(.background)
        let later = life.returnToken
        XCTAssertNotEqual(first, later)
        life.noteStillHeldAfterReturn(token: first)
        XCTAssertFalse(life.resumedWithSession)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .interrupted)
        // Canary: the later token does record survival, so the mismatch above is real.
        life.noteStillHeldAfterReturn(token: later)
        XCTAssertTrue(life.resumedWithSession)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .cancelled)
    }

    func testAFinishedSheetDoesNotBecomeSurvived() {
        var life = WebSignInLifecycle()
        life.start()
        life.scenePhase(.background)
        let token = life.returnToken
        life.finish()
        life.noteStillHeldAfterReturn(token: token)
        XCTAssertFalse(life.resumedWithSession)
        XCTAssertFalse(life.held)
    }

    func testReturningWithoutHavingLeftDoesNotMarkTheSheetAsSurvived() {
        var life = WebSignInLifecycle()
        life.start()
        life.scenePhase(.active)
        life.noteStillHeldAfterReturn(token: life.returnToken)
        XCTAssertFalse(life.leftForeground)
        XCTAssertFalse(life.resumedWithSession)
        XCTAssertEqual(life.end(canceledLogin: true, applicationActive: true), .cancelled)
    }

    func testAPrivateSheetStillCountsAsClosed() {
        // A deletion's sheet is ephemeral. Leaving the app must not change
        // what that screen already does with a closed sheet.
        XCTAssertEqual(WebSignInFailure.forSheet(.interrupted, announceInterruption: false), .cancelled)
        XCTAssertEqual(WebSignInFailure.forSheet(.cancelled, announceInterruption: false), .cancelled)
        XCTAssertNil(WebSignInFailure.cancelled.signInMessage)
        // Canary: the same interruption on a sign-in is the sentence.
        XCTAssertEqual(WebSignInFailure.forSheet(.interrupted, announceInterruption: true), .interrupted)
        XCTAssertEqual(WebSignInFailure.forSheet(.cancelled, announceInterruption: true), .cancelled)
        XCTAssertEqual(
            WebSignInFailure.interrupted.signInMessage,
            "Sign-in was interrupted before Google finished. Tap Continue with Google to try again.")
        XCTAssertEqual(WebSignInFailure.interrupted.signInMessage, WebSignInWording.interrupted)
    }

    func testScenePhaseMapsOntoTheForeground() {
        XCTAssertEqual(AppForeground(.active), .active)
        XCTAssertEqual(AppForeground(.inactive), .inactive)
        XCTAssertEqual(AppForeground(.background), .background)
    }

    /// The coordinator that owns the real session is UIKit, so it is not
    /// executed here. These read the source the phone builds: the session
    /// is stored on the long-lived coordinator, a scene change does not
    /// cancel it, and both sheets are private. Sign-in still says when a
    /// switch tore the sheet down; a deletion does not.
    func testThePhoneKeepsTheSheetOnTheAppAndDoesNotCancelItForASceneChange() throws {
        let platform = try String(contentsOf: Self.project.appendingPathComponent("JarvisApp/Platform/Platform.swift"), encoding: .utf8)
        XCTAssertTrue(platform.contains("session.start()"))
        XCTAssertFalse(platform.contains("session.cancel("), "a scene change must not cancel the sheet")
        XCTAssertFalse(platform.contains("let flow = WebSignIn()"), "the sheet's owner must not be a local of the sign-in call")
        XCTAssertTrue(platform.contains("owner.retainer = coordinator"))
        XCTAssertTrue(platform.contains("self.session = session"))
        XCTAssertTrue(platform.contains("session.prefersEphemeralWebBrowserSession = ephemeral"))
        XCTAssertTrue(platform.contains("callbackScheme: String, ephemeral: Bool = false"))
        let ephemeralAt = try XCTUnwrap(platform.range(of: "session.prefersEphemeralWebBrowserSession = ephemeral"))
        let providerAt = try XCTUnwrap(platform.range(of: "session.presentationContextProvider = self"))
        XCTAssertLessThan(ephemeralAt.lowerBound, providerAt.lowerBound, "a private sheet is ignored when the flag is set after the anchor")
        XCTAssertTrue(platform.contains("func forgetGoogleAccount()"))
        XCTAssertTrue(platform.contains("WebSignInFailure.forSheet"))
        XCTAssertTrue(platform.contains("static let shared = WebSignInCoordinator()"))
        // The window is captured once, while the app is in front, and the
        // anchor callback hands that window back. It does not look it up
        // again: mid-switch there is no key window.
        XCTAssertTrue(platform.contains("anchor = Platform.keyWindow()"))
        let marker = "func presentationAnchor(for session: ASWebAuthenticationSession)"
        let start = try XCTUnwrap(platform.range(of: marker))
        let after = platform[start.upperBound...]
        let end = try XCTUnwrap(after.range(of: "private func complete"))
        XCTAssertFalse(after[..<end.lowerBound].contains("keyWindow()"))

        let model = try String(contentsOf: Self.project.appendingPathComponent("JarvisApp/JarvisApp.swift"), encoding: .utf8)
        XCTAssertEqual(model.components(separatedBy: "return WebSignInWording.interrupted").count - 1, 1)
        XCTAssertEqual(model.components(separatedBy: "ephemeral: true").count - 1, 2)
        XCTAssertEqual(model.components(separatedBy: "Platform.forgetGoogleAccount()").count - 1, 2)
        XCTAssertEqual(model.components(separatedBy: "announceInterruption: false").count - 1, 1)
        XCTAssertTrue(model.contains("client.exchange(code: code, verifier: proof.verifier, deviceName: Platform.deviceName)"))
        XCTAssertTrue(model.contains("func freshSignIn"))
        let deletion = model.components(separatedBy: "func freshSignIn").dropFirst().joined()
        XCTAssertFalse(deletion.contains("WebSignInWording.interrupted"), "a deletion does not show the sign-in sentence")

        let root = try String(contentsOf: Self.project.appendingPathComponent("JarvisApp/Screens/RootView.swift"), encoding: .utf8)
        XCTAssertTrue(root.contains("Platform.noteForeground(phase)"))
        XCTAssertFalse(root.contains("session.cancel("))
        XCTAssertFalse(root.contains(".cancel()"))
    }
}
