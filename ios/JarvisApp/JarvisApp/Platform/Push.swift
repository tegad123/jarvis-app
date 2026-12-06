import SwiftUI
import JarvisKit

/// Hands the APNs token and notification taps from iOS to the app model.
@MainActor
final class PushBridge {
    static let shared = PushBridge()
    var onToken: ((Data) -> Void)?
    var onTap: ((PushRoute) -> Void)?
    /// A tap that launched the app before the model was listening.
    private var waiting: PushRoute?

    func tapped(_ route: PushRoute) {
        if let onTap { onTap(route) } else { waiting = route }
    }

    func takeWaiting() -> PushRoute? {
        defer { waiting = nil }
        return waiting
    }
}

#if canImport(UIKit)
import UIKit
import UserNotifications

final class PushAppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(
        _ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken token: Data) {
        Task { @MainActor in PushBridge.shared.onToken?(token) }
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {}

    /// Shown while the app is open too: the screen that would show the
    /// message may not be the one on display.
    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .list, .sound]
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        guard let route = PushRoute(userInfo: response.notification.request.content.userInfo) else { return }
        await MainActor.run { PushBridge.shared.tapped(route) }
    }
}

extension Platform {
    /// Asks once; after that iOS answers from the person's choice without a
    /// prompt. When allowed, asks APNs for this launch's token, which
    /// arrives at PushAppDelegate.
    @MainActor static func enablePush() async {
        let center = UNUserNotificationCenter.current()
        let allowed = (try? await center.requestAuthorization(options: [.alert, .sound, .badge])) ?? false
        guard allowed else { return }
        UIApplication.shared.registerForRemoteNotifications()
    }

    static var pushEnvironment: PushEnvironment {
        #if DEBUG
        .sandbox
        #else
        .production
        #endif
    }
}

#else

extension Platform {
    @MainActor static func enablePush() async {}
    static var pushEnvironment: PushEnvironment { .sandbox }
}

#endif
