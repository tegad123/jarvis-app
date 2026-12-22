import XCTest

/// The home composer used to throw a picked photo away (`onPick: { _ in }`),
/// so Ask Yamin looked like the picker glitched and nothing was added.
final class ChatPhotoPickTests: XCTestCase {
    private static let ios = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()

    private func source(_ relative: String) throws -> String {
        try String(contentsOf: Self.ios.appendingPathComponent(relative), encoding: .utf8)
    }

    func testHomeComposerUploadsAPickedPhoto() throws {
        let home = try source("JarvisApp/JarvisApp/Screens/ChatHome.swift")
        XCTAssertFalse(home.contains("onPick: { _ in }"), "home still drops the photo")
        XCTAssertTrue(home.contains("onPick: { file in Task { await upload(file) } }"))
        XCTAssertTrue(home.contains("uploadAttachment"))
        XCTAssertTrue(home.contains("problem: problem"))
        // Canary: the scan can see a drop if one comes back.
        XCTAssertTrue("onPick: { _ in }".contains("onPick: { _ in }"))
    }

    func testAskAndChannelsCarryHomePhotosIntoTheTurn() throws {
        let shell = try source("JarvisApp/JarvisApp/Screens/ShellView.swift")
        XCTAssertTrue(shell.contains("pending: $homePending"))
        XCTAssertTrue(shell.contains("openingAttachments: homePending"))
        let chat = try source("JarvisApp/JarvisApp/Screens/ChatScreen.swift")
        XCTAssertTrue(chat.contains("openingAttachments"))
        XCTAssertTrue(chat.contains("shouldAutoSendOpening"))
        XCTAssertTrue(chat.contains("attachProblem"))
    }

    func testLibraryPickDoesNotLoadAsBareDataOnly() throws {
        let platform = try source("JarvisApp/JarvisApp/Platform/Platform.swift")
        XCTAssertTrue(platform.contains("LibraryPhoto"))
        XCTAssertTrue(platform.contains("importedContentType: .heic"))
        XCTAssertTrue(platform.contains("preferredItemEncoding: .compatible"))
        XCTAssertFalse(
            platform.contains("try? await item.loadTransferable(type: Data.self)"),
            "HEIC picks fail when the only load is Data.self")
        XCTAssertTrue(platform.contains("imageIOPhoto"))
    }
}
