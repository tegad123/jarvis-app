import Foundation

/// Which APNs host the server sends this phone's notifications through
/// (app/push.py). A build Xcode installs is signed for the development
/// environment; TestFlight and the App Store are production.
public enum PushEnvironment: String, Sendable {
    case production
    case sandbox
}

public enum PushToken {
    /// The device token as the server stores it: lowercase hex.
    public static func hex(_ token: Data) -> String {
        token.map { String(format: "%02x", $0) }.joined()
    }
}

/// Where a tapped notification opens. The server puts it under the
/// payload's `jarvis` key; a notification carries no message text.
public enum PushRoute: Equatable, Sendable {
    case thread(String)
    case approvals
    case tasks

    public init?(userInfo: [AnyHashable: Any]) {
        guard let info = userInfo["jarvis"] as? [String: Any], let kind = info["kind"] as? String else {
            return nil
        }
        switch kind {
        case "channel_message", "mention":
            guard let id = info["thread_id"] as? String, !id.isEmpty else { return nil }
            self = .thread(id)
        case "approval":
            self = .approvals
        case "task":
            self = .tasks
        default:
            return nil
        }
    }
}
