import XCTest
import SwiftUI
import JarvisKit
@testable import JarvisAppCheck

/// Every word 22pt tall and as wide as its letters at 10pt each; a blank is 4pt.
private func arrange(_ text: String, width: CGFloat, names: [String] = ["Dana"]) -> (WordFlow.Arrangement, [MentionWord]) {
    let words = Mentions.words(text, names: names)
    let sizes = words.map { word in
        CGSize(width: CGFloat(word.pieces.map(\.text).joined().count) * 10, height: 22)
    }
    let gaps = words.map { WordGap(spaces: $0.spacesBefore, breaks: $0.breaksBefore) }
    return (WordFlow.arrange(width: width, sizes: sizes, gaps: gaps, space: 4, line: 22), words)
}

final class WordFlowTests: XCTestCase {
    func testWordsRunLeftToRightWithABlankBetween() {
        let (flow, _) = arrange("@Dana the inspector", width: 400)
        XCTAssertEqual(flow.origins, [CGPoint(x: 0, y: 0), CGPoint(x: 54, y: 0), CGPoint(x: 88, y: 0)])
        // The bubble hugs the words: no wider than they are, one line tall.
        XCTAssertEqual(flow.size, CGSize(width: 178, height: 22))
    }

    func testAWordThatDoesNotFitStartsTheNextLineAtTheMargin() {
        // "@Dana the" is 84 wide; "inspector" (90) does not fit in 150 after it.
        let (flow, _) = arrange("@Dana the inspector can", width: 150)
        XCTAssertEqual(flow.origins, [
            CGPoint(x: 0, y: 0), CGPoint(x: 54, y: 0),
            CGPoint(x: 0, y: 22), CGPoint(x: 94, y: 22),
        ])
        XCTAssertEqual(flow.size, CGSize(width: 124, height: 44))
        // The canary: with room, the same words are one line.
        XCTAssertEqual(arrange("@Dana the inspector can", width: 400).0.size.height, 22)
    }

    func testAWordThatFitsExactlyStays() {
        XCTAssertEqual(arrange("ab cd", width: 44).0.size.height, 22)
        XCTAssertEqual(arrange("ab cd", width: 43).0.size.height, 44)
    }

    func testALineThatFitWhenMeasuredStillFitsWhenPlaced() {
        // Measured with all the room there is, then placed in its own
        // width rounded down to a third of a point, as a 3x screen may.
        let measured = arrange("@Dana the inspector can", width: 150).0
        let placed = arrange("@Dana the inspector can", width: (measured.size.width * 3).rounded(.down) / 3 - 0.3).0
        XCTAssertEqual(placed.origins, measured.origins)
        // And it never reports itself wider than it was offered.
        XCTAssertLessThanOrEqual(arrange("ab cd", width: 43.8).0.size.width, 43.8)
        XCTAssertEqual(arrange("ab cd", width: 43.8).0.size.height, 22)
    }

    func testLineBreaksAndEmptyLinesAreKept() {
        let (flow, _) = arrange("one\ntwo\n\nthree", width: 400)
        XCTAssertEqual(flow.origins.map(\.y), [0, 22, 66])
        XCTAssertEqual(flow.origins.map(\.x), [0, 0, 0])
        XCTAssertEqual(flow.size.height, 88)
    }

    func testBlanksAfterALineBreakAreKeptAndAfterAWrapAreNot() {
        // pre-wrap: an indent the writer typed stays, a blank at a soft wrap does not.
        let (typed, _) = arrange("one\n  two", width: 400)
        XCTAssertEqual(typed.origins[1], CGPoint(x: 8, y: 22))
        let (wrapped, _) = arrange("one   two", width: 50)
        XCTAssertEqual(wrapped.origins[1], CGPoint(x: 0, y: 22))
    }

    func testAWordWiderThanTheLineHasALineToItself() {
        let (flow, _) = arrange("a incomprehensibilities b", width: 100)
        XCTAssertEqual(flow.origins, [CGPoint(x: 0, y: 0), CGPoint(x: 0, y: 22), CGPoint(x: 0, y: 44)])
    }

    func testATallerWordMakesItsRowTaller() {
        let sizes = [CGSize(width: 10, height: 22), CGSize(width: 10, height: 44), CGSize(width: 10, height: 22)]
        let gaps = [WordGap(), WordGap(spaces: 1), WordGap(breaks: 1)]
        let flow = WordFlow.arrange(width: 100, sizes: sizes, gaps: gaps, space: 4, line: 22)
        XCTAssertEqual(flow.origins.map(\.y), [0, 0, 44])
        XCTAssertEqual(flow.size.height, 66)
    }

    func testNothingToSet() {
        XCTAssertEqual(WordFlow.arrange(width: 100, sizes: [], gaps: [], space: 4, line: 22).size, .zero)
    }

    func testTheReferenceMessageWrapsWhereTheWebDoes() {
        // Omar's message in the reference channel (07-channel.png), each
        // word at its width in Geist Regular 15pt, read from the font file's
        // advances; the chip adds its 2pt on either side. In a 393pt-wide
        // window the bubble's text has 361 x 0.8 - 32 points, and the web
        // breaks the line after "do".
        let widths: [CGFloat] = [53.24, 23.01, 65.86, 25.17, 17.52, 64.35, 14.14, 18.72]
        let text = "@Dana the inspector can do Thursday at 10."
        let words = Mentions.words(text, names: ["Dana"], selfNames: ["Dana"])
        XCTAssertEqual(words.count, widths.count)
        let flow = WordFlow.arrange(
            width: 361 * 0.8 - 32, sizes: widths.map { CGSize(width: $0, height: 22) },
            gaps: words.map { WordGap(spaces: $0.spacesBefore, breaks: $0.breaksBefore) }, space: 3.75, line: 22)
        XCTAssertEqual(flow.origins.map(\.y), [0, 0, 0, 0, 0, 22, 22, 22])
        XCTAssertEqual(flow.size.height, 44)
        XCTAssertEqual(flow.size.width, 199.8, accuracy: 0.05)
    }
}
