import XCTest

/// `-JarvisPreview <nn>` repeats the numbered #Previews in a switch. These
/// read the two source files so the copies can't drift apart, and so the
/// argument can't reach a release build.
final class LaunchPreviewTests: XCTestCase {
    private static let app = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("JarvisApp/JarvisApp")

    private func source(_ path: String) throws -> String {
        try String(contentsOf: Self.app.appendingPathComponent(path), encoding: .utf8)
    }

    private func squeezed(_ lines: [Substring]) -> String {
        lines.joined().filter { !$0.isWhitespace }
    }

    /// Number → body, for every `#Preview("<nn> …") { … }` whose name starts with a number.
    private func previews() throws -> [String: String] {
        var found: [String: String] = [:]
        var name: String?
        var body: [Substring] = []
        for line in try source("Preview/Previews.swift").split(separator: "\n", omittingEmptySubsequences: false) {
            if line.hasPrefix("#Preview(\"") {
                let title = line.dropFirst("#Preview(\"".count).prefix { $0 != "\"" }
                let first = title.prefix { $0 != " " }
                name = first.first?.isNumber == true ? String(first) : nil
                body = []
            } else if line == "}", let number = name {
                found[number] = squeezed(body)
                name = nil
            } else if name != nil {
                body.append(line)
            }
        }
        return found
    }

    /// Number → body, for every `case "<nn>":` of the switch.
    private func cases() throws -> [String: String] {
        var found: [String: String] = [:]
        var name: String?
        var body: [Substring] = []
        func close() {
            if let name { found[name] = squeezed(body) }
        }
        for line in try source("Preview/LaunchPreview.swift").split(separator: "\n") {
            let trimmed = line.drop { $0 == " " }
            if trimmed.hasPrefix("case \"") {
                close()
                name = String(trimmed.dropFirst("case \"".count).prefix { $0 != "\"" })
                body = [trimmed.drop { $0 != ":" }.dropFirst()]
            } else if trimmed.hasPrefix("default:") {
                close()
                name = nil
            } else if name != nil {
                body.append(line)
            }
        }
        return found
    }

    func testEveryNumberedPreviewCanBeLaunchedAndIsTheSameScreen() throws {
        let previews = try previews()
        let cases = try cases()
        XCTAssertGreaterThanOrEqual(previews.count, 25, "the parser stopped finding the previews")
        XCTAssertEqual(previews["19"], "Stage{ShellView(route:.nav(.settings))}")
        XCTAssertEqual(Set(cases.keys), Set(previews.keys))
        for (number, body) in previews.sorted(by: { $0.key < $1.key }) {
            XCTAssertEqual(cases[number], body, "-JarvisPreview \(number) is not preview \(number)")
        }
    }

    func testTheComparisonCanFail() throws {
        // The canary: two different screens do not squeeze to the same text.
        let previews = try previews()
        XCTAssertNotEqual(previews["04"], previews["20"])
        XCTAssertNotEqual(previews["19"], previews["22b"])
    }

    func testANameThatIsNotAPreviewSaysSoInsteadOfShowingAnotherScreen() throws {
        let text = try source("Preview/LaunchPreview.swift")
        let fallback = try XCTUnwrap(text.range(of: "default:")).upperBound
        let rest = text[fallback...]
        XCTAssertTrue(rest.contains("No preview is named"))
        XCTAssertFalse(rest.contains("ShellView"))
    }

    func testTheArgumentExistsOnlyInDebugBuilds() throws {
        let launch = try source("Preview/LaunchPreview.swift").split(separator: "\n")
        XCTAssertEqual(launch.first, "#if DEBUG")
        XCTAssertEqual(launch.last, "#endif")
        XCTAssertEqual(launch.filter { $0.hasPrefix("#") }.count, 2)

        // In the app's entry point every mention sits between `#if DEBUG`
        // and its `#else`, and nowhere else in the app is it mentioned.
        var debug = false
        var mentions = 0
        for line in try source("JarvisApp.swift").split(separator: "\n") {
            let trimmed = line.drop { $0 == " " }
            if trimmed == "#if DEBUG" { debug = true }
            if trimmed == "#else" || trimmed == "#endif" { debug = false }
            if line.contains("LaunchPreview") {
                mentions += 1
                XCTAssertTrue(debug, "outside #if DEBUG: \(line)")
            }
        }
        XCTAssertEqual(mentions, 2)

        let files = FileManager.default.enumerator(at: Self.app, includingPropertiesForKeys: nil)
        var elsewhere: [String] = []
        while let file = files?.nextObject() as? URL {
            guard file.pathExtension == "swift",
                !["LaunchPreview.swift", "JarvisApp.swift", "Previews.swift"].contains(file.lastPathComponent)
            else { continue }
            let text = try String(contentsOf: file, encoding: .utf8)
            if text.contains("LaunchPreview") || text.contains("JarvisPreview") {
                elsewhere.append(file.lastPathComponent)
            }
        }
        XCTAssertEqual(elsewhere, [])
    }
}
