import SwiftUI

/// Holds the system sign-in sheet's coordinator for the life of the app.
/// The app model keeps this object. The coordinator assigns itself to
/// `retainer` when a sheet starts, so the sheet's owner is the app and not
/// the task that opened it.
@MainActor
final class WebSignInOwner {
    static let shared = WebSignInOwner()
    var retainer: AnyObject?
    private init() {}
}

/// Whether the app is in front. A stand-in for `ScenePhase`, so the rules
/// below can be stepped through on their own.
enum AppForeground: Equatable {
    case active
    case inactive
    case background

    init(_ phase: ScenePhase) {
        switch phase {
        case .active: self = .active
        case .inactive: self = .inactive
        case .background: self = .background
        @unknown default: self = .inactive
        }
    }
}

/// How a system sign-in sheet ended when it came back with no URL.
enum WebSignInEnd: Equatable {
    /// The person closed the sheet.
    case cancelled
    /// The sheet ended after the app left the foreground, before Google
    /// redirected back. The person did not tap Cancel.
    case interrupted
}

/// What that end means for the caller. A deletion's private sheet keeps
/// the old contract: any end with no URL is "the person closed it".
enum WebSignInFailure: Equatable {
    case cancelled
    case interrupted

    static func forSheet(_ end: WebSignInEnd, announceInterruption: Bool) -> WebSignInFailure {
        if end == .interrupted && announceInterruption { return .interrupted }
        return .cancelled
    }

    /// What the sign-in screen shows. Nil says nothing, which is what a
    /// Cancel tap already did.
    var signInMessage: String? {
        switch self {
        case .cancelled: return nil
        case .interrupted: return WebSignInWording.interrupted
        }
    }
}

/// The sign-in sheet ended before Google redirected back, and the person
/// did not tap Cancel. The sign-in screen shows `WebSignInWording.interrupted`.
struct WebSignInInterrupted: Error {}

enum WebSignInWording {
    static let interrupted = "Sign-in was interrupted before Google finished. Tap Continue with Google to try again."
}

/// What one sign-in sheet is doing.
///
/// Leaving the app records that fact and nothing else. It does not drop
/// the sheet and it does not cancel it: the person may be in Gmail or the
/// Google app approving a 2-step prompt, and the sheet has to still be
/// there when they come back.
struct WebSignInLifecycle: Equatable {
    private(set) var held = false
    private(set) var leftForeground = false
    /// Set only once the sheet is still held on a later turn after the app
    /// came back to the front. A callback in the same turn as coming back
    /// is the sheet that was torn down, not a Cancel tap.
    private(set) var resumedWithSession = false
    /// Bumped each time the app leaves the foreground, and reset when a
    /// sheet starts. A "still held" note carries the token from the moment
    /// the app came back, so a note from an earlier return cannot land
    /// after the person has left again.
    private(set) var returnToken = 0

    mutating func start() {
        held = true
        leftForeground = false
        resumedWithSession = false
        returnToken = 0
    }

    /// A scene-phase change while a sheet is up. Does not clear `held`.
    mutating func scenePhase(_ phase: AppForeground) {
        guard held else { return }
        switch phase {
        case .active:
            break
        case .inactive, .background:
            leftForeground = true
            resumedWithSession = false
            returnToken += 1
        }
    }

    mutating func noteStillHeldAfterReturn(token: Int) {
        guard held, leftForeground, token == returnToken else { return }
        resumedWithSession = true
    }

    mutating func finish() {
        held = false
    }

    /// `canceledLogin` while `applicationActive` is what the process
    /// reports at the callback. Anything that is not a cancel returns nil,
    /// and the caller keeps the underlying error.
    func end(canceledLogin: Bool, applicationActive: Bool) -> WebSignInEnd? {
        guard canceledLogin else { return nil }
        if !applicationActive { return .interrupted }
        if leftForeground && !resumedWithSession { return .interrupted }
        return .cancelled
    }
}
