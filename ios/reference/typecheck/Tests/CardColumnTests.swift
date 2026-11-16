import XCTest
import SwiftUI
@testable import JarvisAppCheck

/// Settings is a column of cards, and a card that is still waiting on its
/// first answer (or that this person doesn't get) is an empty slot in it.
final class CardColumnTests: XCTestCase {
    private func arrange(_ heights: [CGFloat]) -> CardColumn.Arrangement {
        CardColumn.arrange(heights: heights, spacing: 20)
    }

    func testCardsAreOneGapApart() {
        XCTAssertEqual(arrange([100, 50, 30]), .init(tops: [0, 120, 190], height: 220))
        XCTAssertEqual(arrange([100]), .init(tops: [0], height: 100))
        XCTAssertEqual(arrange([]), .init(tops: [], height: 0))
    }

    func testAnEmptySlotLeavesNoGap() {
        // Google, then Website logins before it has loaded, then iMessage.
        let waiting = arrange([100, 0, 50])
        XCTAssertEqual(waiting.height, 170)
        XCTAssertEqual(waiting.tops[2], 120)
        // The canary: a plain stack would have put a gap on both sides of it.
        XCTAssertNotEqual(waiting.height, 100 + 20 + 0 + 20 + 50)
        // The cards around it sit exactly where they would without it.
        XCTAssertEqual(waiting.tops[2], arrange([100, 50]).tops[1])
        XCTAssertEqual(waiting.height, arrange([100, 50]).height)
    }

    func testWebsiteLoginsTakesTheSecondPlaceWhenItArrives() {
        let loaded = arrange([100, 300, 50])
        XCTAssertEqual(loaded.tops, [0, 120, 440])
        XCTAssertEqual(loaded.height, 490)
    }

    func testEmptySlotsAtEitherEndLeaveNoGap() {
        XCTAssertEqual(arrange([0, 100, 0, 0, 50, 0]).height, 170)
        XCTAssertEqual(arrange([0, 100]).tops, [0, 0])
        XCTAssertEqual(arrange([0, 0]).height, 0)
    }
}
