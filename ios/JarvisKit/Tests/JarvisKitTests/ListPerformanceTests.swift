import XCTest
@testable import JarvisKit

/// A long list must not build a date formatter per row, and a paged task
/// payload must decode without the fields a preview fixture leaves out.
final class ListPerformanceTests: XCTestCase {
    override func tearDown() {
        JarvisFormat.resetFormattersForTests()
        super.tearDown()
    }

    func testFormattingHundredsOfRowsReusesOneFormatter() {
        JarvisFormat.resetFormattersForTests()
        JarvisFormat.locale = Locale(identifier: "en_US")
        JarvisFormat.timeZone = TimeZone(identifier: "America/Chicago")!
        let start = Date(timeIntervalSince1970: 1_700_000_000)
        for index in 0..<708 {
            let day = start.addingTimeInterval(Double(index) * 86_400)
            _ = JarvisFormat.string(day, template: "MMMd")
            _ = JarvisTime.relative(day, now: start.addingTimeInterval(10 * 86_400))
            _ = JarvisTime.durationOpen(index % 20)
        }
        XCTAssertEqual(JarvisFormat.formatterBuilds, 1)
    }

    func testTaskPageDecodesTheCursorAndDropsNothingRequired() throws {
        let json = """
        {"tasks":[{"task_id":"tk_1","title":"Meet with Tony","detail":"From a private source","status":"open"}],
         "counts":{"open":708,"in_progress":0,"stale":2},"count":708,
         "next_cursor":"0\\t2026-01-01T00:00:00+00:00\\ttk_1",
         "assignees":[{"person_key":"owner","name":"Spencer Huck"}],
         "source":"store","bodies_visible":true}
        """.data(using: .utf8)!
        let page = try JSONDecoder().decode(TasksResponse.self, from: json)
        XCTAssertEqual(page.tasks.count, 1)
        XCTAssertEqual(page.tasks[0].detail, "From a private source")
        XCTAssertEqual(page.count, 708)
        XCTAssertEqual(page.nextCursor?.isEmpty, false)
        XCTAssertEqual(page.assignees?.first?.name, "Spencer Huck")
        XCTAssertEqual(page.counts?.open, 708)
    }

    func testPreviewTaskPayloadStillDecodesWithoutACursor() throws {
        let json = #"{"tasks":[],"counts":{},"source":"store","bodies_visible":true}"#.data(using: .utf8)!
        let page = try JSONDecoder().decode(TasksResponse.self, from: json)
        XCTAssertNil(page.nextCursor)
        XCTAssertNil(page.assignees)
        XCTAssertTrue(page.tasks.isEmpty)
    }

    func testLeadDetailQualifiersDecodeAndRead() throws {
        let json = """
        {"lead_id":"l1","name":"Jena","notes":"Wants a yard","price_point":"$450k","pre_approved":"yes",
         "timeline":"3-6 months","rent_own":"rent","lease_expiration":"2027-05-31"}
        """.data(using: .utf8)!
        let lead = try JSONDecoder().decode(LeadItem.self, from: json)
        XCTAssertEqual(LeadWording.qualifiers(lead),
                       ["Budget $450k", "Pre-approved", "Timeline 3-6 months", "Rents, lease ends 2027-05-31"])
        let bare = try JSONDecoder().decode(LeadItem.self, from: #"{"lead_id":"l2","name":"Omar"}"#.data(using: .utf8)!)
        XCTAssertEqual(LeadWording.qualifiers(bare), [])
    }

    func testUiPrefsAndCallNamesDecode() throws {
        let prefs = try JSONDecoder().decode(UiPrefs.self, from: #"{"sidebar.collapsed":["c1","_channels"]}"#.data(using: .utf8)!)
        XCTAssertEqual(prefs.sidebarCollapsed, ["c1", "_channels"])
        XCTAssertEqual(try JSONDecoder().decode(UiPrefs.self, from: "{}".data(using: .utf8)!).sidebarCollapsed, [])
        let threads = try JSONDecoder().decode(
            ThreadsResponse.self, from: #"{"threads":[],"call_names":["yamin"]}"#.data(using: .utf8)!)
        XCTAssertEqual(threads.callNames, ["yamin"])
    }

    func testTaskBoardAndCalendarFieldsDecode() throws {
        let json = """
        {"tasks":[{"task_id":"t1","title":"Call the bank","calendar_on":1,"calendar_day":"2026-12-16"}],
         "source":"store","board":{"team_edits":true,"calendar":true}}
        """.data(using: .utf8)!
        let page = try JSONDecoder().decode(TasksResponse.self, from: json)
        XCTAssertEqual(page.board, TaskBoard(teamEdits: true, calendar: true))
        XCTAssertEqual(page.tasks[0].calendarOn, 1)
        XCTAssertEqual(page.tasks[0].calendarDay, "2026-12-16")
        let old = try JSONDecoder().decode(TasksResponse.self, from: #"{"tasks":[]}"#.data(using: .utf8)!)
        XCTAssertNil(old.board)
    }

    func testLeadPageAndChatHistoryDecodeThePageFields() throws {
        let leads = """
        {"leads":[],"count":300,"next_offset":80,"counts":{"all":300,"due":12,"needs_touch":4,"hot":1,"new":2},"source":"store"}
        """.data(using: .utf8)!
        let leadPage = try JSONDecoder().decode(LeadsResponse.self, from: leads)
        XCTAssertEqual(leadPage.nextOffset, 80)
        XCTAssertEqual(leadPage.counts?.due, 12)
        XCTAssertEqual(leadPage.count, 300)

        let history = #"{"messages":[],"last_id":400,"has_more":true}"#.data(using: .utf8)!
        let chat = try JSONDecoder().decode(ChatHistory.self, from: history)
        XCTAssertEqual(chat.hasMore, true)
        XCTAssertEqual(chat.lastId, 400)
    }
}
