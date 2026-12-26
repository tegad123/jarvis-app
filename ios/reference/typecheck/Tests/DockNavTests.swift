import XCTest

/// The dock and the initials menu, read from the sources the type-check
/// compiles. Approvals and Inbox stay owner and admin only; Channels is
/// on the dock for every signed-in person.
final class DockNavTests: XCTestCase {
    private static let app = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()
        .appendingPathComponent("JarvisApp/JarvisApp")

    private func source(_ name: String) throws -> String {
        try String(contentsOf: Self.app.appendingPathComponent(name), encoding: .utf8)
    }

    private func squeezed(_ text: String) -> String {
        text.filter { !$0.isWhitespace }
    }

    func testTheDockPutsChannelsWhereInboxWas() throws {
        let theme = try source("Theme/WarmEditorialTheme.swift")
        XCTAssertTrue(theme.contains("case tasks, leads, ask, channels, approvals"))
        XCTAssertFalse(theme.contains("case tasks, leads, ask, inbox, approvals"))
        XCTAssertTrue(theme.contains("case .channels: return \"Channels\""))
        XCTAssertTrue(theme.contains("bubble.left.and.bubble.right"))
        // Companion: Approvals is still a dock tab.
        XCTAssertTrue(theme.contains("case .approvals: return \"Approvals\""))
    }

    func testChannelsIsOnTheDockForEveryRoleAndApprovalsIsNot() throws {
        let shell = squeezed(try source("Screens/ShellView.swift"))
        XCTAssertTrue(shell.contains("varright:[WarmTab]=[.channels]"))
        XCTAssertTrue(shell.contains("ifmanager{right.append(.approvals)}"))
        XCTAssertFalse(shell.contains("ifseesInbox{right.append(.inbox)}"))
        XCTAssertFalse(shell.contains("right.append(.inbox)"))
        // Companion: a member still cannot open Approvals.
        XCTAssertTrue(shell.contains("if(id==.members||id==.approvals)&&!manager{return}"))
        XCTAssertTrue(shell.contains("if!manager&&role!=\"operator\""))
    }

    func testInboxMovedToTheAccountMenuAndStaysOwnerAdminOnly() throws {
        let shell = squeezed(try source("Screens/ShellView.swift"))
        XCTAssertTrue(shell.contains("ifseesInbox{items.append(NavItem(id:.inbox,label:\"Inbox\""))
        XCTAssertTrue(shell.contains("ifid==.inbox&&!seesInbox{return}"))
        XCTAssertTrue(shell.contains("privatevarseesInbox:Bool{role==\"owner\"||role==\"admin\"}"))
        XCTAssertTrue(shell.contains("ifseesInbox{InboxScreen()}"))
        // Companion: Activity is on the menu for every role that can see it.
        XCTAssertTrue(shell.contains("items.append(NavItem(id:.feed,label:\"Activity\""))
    }

    func testTheChannelsScreenReusesTheShellsThreadList() throws {
        let screen = try source("Screens/ChannelsScreen.swift")
        XCTAssertTrue(screen.contains("ConversationRow(thread: thread"))
        XCTAssertTrue(screen.contains("onNewChannel"))
        XCTAssertTrue(screen.contains("thread.preview") || screen.contains("ConversationRow"))
        let shell = try source("Screens/ShellView.swift")
        XCTAssertTrue(shell.contains("ChannelsScreen("))
        XCTAssertTrue(shell.contains("sections: sections"))
        XCTAssertTrue(shell.contains("ungrouped: ungrouped"))
        XCTAssertTrue(shell.contains("client.threads()"))
        // Companion: the screen does not open a second threads client of its own.
        XCTAssertFalse(screen.contains("client.threads()"))
        XCTAssertFalse(screen.contains("createThread"))
    }

    func testTheScanCanFail() throws {
        let theme = try source("Theme/WarmEditorialTheme.swift")
        XCTAssertFalse(theme.contains("case tasks, leads, ask, inbox, approvals"))
        XCTAssertNotEqual(
            squeezed(try source("Screens/ShellView.swift")),
            squeezed(try source("Screens/ChannelsScreen.swift")))
    }
}
