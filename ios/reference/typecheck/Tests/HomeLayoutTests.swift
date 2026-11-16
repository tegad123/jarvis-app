import XCTest
import SwiftUI
@testable import JarvisAppCheck

/// The home list in the reference fixtures: six tabs, Ask Jarvis, Listings
/// with two channels, Buyers with one, Channels with one ("Team").
private let tabs = 6
private let sections = [2, 1, 1]

final class HomeLayoutTests: XCTestCase {
    private func needed(_ layout: HomeLayout) -> CGFloat {
        layout.height(tabs: tabs, direct: true, sections: sections)
    }

    func testTheWebSpacingIsTheWebs() {
        // Measured in the web app at 393 x 852: the content ends 848pt down
        // (the last 4pt are slack in the scrolling list and the footer's
        // hairline). It fits there, with the web's own numbers.
        XCTAssertEqual(HomeLayout.web, HomeLayout(top: 12, bottom: 12, gap: 16, headingGap: 4))
        XCTAssertEqual(needed(.web), 848)
        XCTAssertLessThanOrEqual(needed(.web), HomeLayout.referenceHeight)
        XCTAssertEqual(HomeLayout(height: 852, safeTop: 0, safeBottom: 0), .web)
        // Taller than the reference (a Pro Max keeps 956 - 62 - 34): still the web's.
        XCTAssertEqual(HomeLayout(height: 860, safeTop: 62, safeBottom: 34), .web)
    }

    func testTheTeamRowIsOnScreenOnAnIPhone17() {
        // 874pt tall, less the Dynamic Island's 62 and the home indicator's 34.
        let room: CGFloat = 874 - 62 - 34
        XCTAssertEqual(room, 778)

        // The canary: with the web's spacing the list does not fit there,
        // and what is cut off is the last row.
        XCTAssertGreaterThan(needed(.web), room)
        XCTAssertGreaterThan(needed(.web) - room, 58, "the whole Team row was below the fold")

        let layout = HomeLayout(height: room, safeTop: 62, safeBottom: 34)
        XCTAssertNotEqual(layout, .web)
        XCTAssertEqual(needed(layout), 764)
        XCTAssertLessThanOrEqual(needed(layout), room)
    }

    func testOtherPhones() {
        // iPhone 16 and 15 (852 - 59 - 34) and iPhone 16e and 14
        // (844 - 47 - 34): a few points of the last row's own 8pt bottom
        // padding run off; its two lines of text are on screen.
        for (room, safeTop) in [(CGFloat(759), CGFloat(59)), (CGFloat(763), CGFloat(47))] {
            let layout = HomeLayout(height: room, safeTop: safeTop, safeBottom: 34)
            XCTAssertGreaterThan(needed(layout), room)
            XCTAssertLessThanOrEqual(needed(layout) - 8, room)
        }
        // No notch and no home indicator: the web's padding stays at both edges.
        let plain = HomeLayout(height: 647, safeTop: 0, safeBottom: 0)
        XCTAssertEqual(plain.top, 12)
        XCTAssertEqual(plain.bottom, 12)
        XCTAssertEqual(plain.gap, 8)
    }

    func testOnlyTheGapsChange() {
        let tight = HomeLayout(height: 778, safeTop: 62, safeBottom: 34)
        // Rows, tabs, headings and the footer are counted at the same size
        // in both: the whole difference is padding and gaps.
        let saved = needed(.web) - needed(tight)
        let edges: CGFloat = 12 + 12
        let between: CGFloat = 6 * 8
        let underHeadings: CGFloat = 3 * 4
        XCTAssertEqual(saved, edges + between + underHeadings)
    }
}
