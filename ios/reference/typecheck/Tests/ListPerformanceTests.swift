import XCTest

/// The long screens put their rows in a lazy stack written in the screen,
/// and they ask the server for a page. A list wrapped in Page builds every row.
final class ListPerformanceTests: XCTestCase {
    private static let app = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()
        .appendingPathComponent("JarvisApp/JarvisApp")

    private func source(_ name: String) throws -> String {
        try String(contentsOf: Self.app.appendingPathComponent(name), encoding: .utf8)
    }

    func testLongScreensUseALazyStackAndAPageSize() throws {
        let tasks = try source("Screens/TasksScreen.swift")
        XCTAssertTrue(tasks.contains("LazyVStack"))
        XCTAssertTrue(tasks.contains("pageSize = 40"))
        XCTAssertTrue(tasks.contains("loadMore()"))
        XCTAssertFalse(tasks.contains("JMList"))

        let leads = try source("Screens/LeadsScreen.swift")
        XCTAssertTrue(leads.contains("LazyVStack"))
        XCTAssertTrue(leads.contains("pageSize = 80"))
        XCTAssertTrue(leads.contains("nextOffset"))

        let activity = try source("Screens/ActivityScreen.swift")
        XCTAssertTrue(activity.contains("LazyVStack"))
        XCTAssertTrue(activity.contains("loadOlder()"))

        let chat = try source("Screens/ChatScreen.swift")
        XCTAssertTrue(chat.contains("LazyVStack"))
        XCTAssertTrue(chat.contains("pageSize = 60"))
        XCTAssertTrue(chat.contains("Earlier messages"))

        let home = try source("Screens/ShellView.swift")
        XCTAssertTrue(home.contains("LazyVStack"))
        XCTAssertTrue(home.contains("homeLines"))

        let inbox = try source("Screens/InboxScreen.swift")
        XCTAssertTrue(inbox.contains("LazyVStack"))
        let channels = try source("Screens/ChannelsScreen.swift")
        XCTAssertTrue(channels.contains("LazyVStack"))
        let approvals = try source("Screens/ApprovalsScreen.swift")
        XCTAssertTrue(approvals.contains("LazyVStack"))
    }

    /// The scan can see a screen that is still eager, so a failure here is real.
    func testTheScanNoticesAnEagerList() throws {
        let tasks = try source("Screens/TasksScreen.swift")
        XCTAssertFalse(tasks.contains("VStack(spacing: 0) {\n            ForEach(items)"))
        XCTAssertTrue(tasks.contains("ForEach(Array(visible.enumerated())"))
    }

    /// Completing a task is the Complete / Reopen pill at the bottom of the
    /// card. A circle at the top left was easy to tap while scrolling.
    func testTaskCardsCompleteFromTheBottomActionsOnly() throws {
        let tasks = try source("Screens/TasksScreen.swift")
        XCTAssertFalse(tasks.contains("private var checkbox"))
        XCTAssertFalse(tasks.contains("Mark done:"))
        XCTAssertTrue(tasks.contains("status == \"done\" ? \"Reopen\" : \"Complete\""))
        // Companion: the same scan still finds a bottom action that stayed.
        XCTAssertTrue(tasks.contains("JMButton(\"Archive\""))
    }
}
