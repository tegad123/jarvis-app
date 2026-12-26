import XCTest
@testable import JarvisKit

final class ShareHandoffTests: XCTestCase {
    private var folder: URL!
    private var store: ShareStore!

    override func setUpWithError() throws {
        folder = FileManager.default.temporaryDirectory.appendingPathComponent("share-handoff-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        store = ShareStore(root: folder)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: folder)
    }

    func testShareURLIsRecognisedAndAuthURLIsNot() {
        XCTAssertTrue(ShareWording.isShareURL(URL(string: "yamin://share")!))
        XCTAssertTrue(ShareWording.isShareURL(URL(string: "yamin://share/")!))
        XCTAssertFalse(ShareWording.isShareURL(URL(string: "jarvis://auth?code=abc")!))
        XCTAssertFalse(ShareWording.isShareURL(URL(string: "https://yamin.io/share")!))
        XCTAssertFalse(ShareWording.isShareURL(URL(string: "yamin://auth")!))
    }

    func testPhotoMentionIsKeptWhenTasksOrLeadsCannotAttachImages() {
        XCTAssertEqual(ShareWording.photosStayInChat(count: 0), "")
        XCTAssertEqual(
            ShareWording.photosStayInChat(count: 1),
            "1 photo shared. Photos attach in Ask Yamin or a group chat.")
        XCTAssertEqual(
            ShareWording.textKeepingPhotoMention("Look at this", imageCount: 2),
            "Look at this\n2 photos shared. Photos attach in Ask Yamin or a group chat.")
        XCTAssertEqual(
            ShareWording.textKeepingPhotoMention("  ", imageCount: 3),
            "3 photos shared. Photos attach in Ask Yamin or a group chat.")
        XCTAssertEqual(ShareWording.textKeepingPhotoMention("Just text", imageCount: 0), "Just text")
    }

    func testLeadPrefillUsesAShortFirstLineAsTheName() {
        let named = ShareWording.leadPrefill("Dana Cole\nhttps://example.com/listing")
        XCTAssertEqual(named.name, "Dana Cole")
        XCTAssertEqual(named.notes, "https://example.com/listing")
        let urlOnly = ShareWording.leadPrefill("https://example.com/listing")
        XCTAssertEqual(urlOnly.name, "")
        XCTAssertEqual(urlOnly.notes, "https://example.com/listing")
    }

    func testComposerTextJoinsNoteTextAndURLWithoutRepeatingTheURL() {
        XCTAssertEqual(
            ShareWording.composed(url: "https://example.com/a", text: "See this", note: "For Dana"),
            "For Dana\nSee this\nhttps://example.com/a")
        XCTAssertEqual(
            ShareWording.composed(url: "https://example.com/a", text: "https://example.com/a", note: nil),
            "https://example.com/a")
        XCTAssertEqual(ShareWording.composed(url: nil, text: "  ", note: nil), "")
    }

    func testChannelsRoundTripAndClear() throws {
        XCTAssertEqual(store.loadChannels(), [])
        try store.saveChannels([
            ShareChannel(id: "t1", name: "Closings"),
            ShareChannel(id: "t2", name: "Leads"),
        ])
        XCTAssertEqual(store.loadChannels().map(\.name), ["Closings", "Leads"])
        store.clearChannels()
        XCTAssertEqual(store.loadChannels(), [])
        // Companion: a save after a clear still writes.
        try store.saveChannels([ShareChannel(id: "t3", name: "Open houses")])
        XCTAssertEqual(store.loadChannels().map(\.id), ["t3"])
    }

    func testPendingPayloadSavesLoadsAndClearsIncludingImages() throws {
        let image = try store.writeImage(Data("jpeg-bytes".utf8), shareID: "share-1", filename: "photo.jpg")
        XCTAssertEqual(image, "shares/share-1/photo.jpg")
        let payload = SharePayload(
            id: "share-1", destination: .ask, url: "https://example.com", text: "Look",
            note: "Please file", imagePaths: [image])
        try store.savePending(payload)
        let loaded = try XCTUnwrap(store.loadPending())
        XCTAssertEqual(loaded.destination, .ask)
        XCTAssertEqual(loaded.composerText, "Please file\nLook\nhttps://example.com")
        XCTAssertEqual(store.imageData(relativePath: image), Data("jpeg-bytes".utf8))

        store.clearPending()
        XCTAssertNil(store.loadPending())
        XCTAssertNil(store.imageData(relativePath: image))
        XCTAssertFalse(FileManager.default.fileExists(atPath: folder.appendingPathComponent(image).path))
    }

    func testASecondSaveReplacesTheFirstAndDeletesItsImages() throws {
        let firstImage = try store.writeImage(Data("one".utf8), shareID: "old", filename: "a.jpg")
        try store.savePending(SharePayload(id: "old", destination: .task, text: "First", imagePaths: [firstImage]))
        let secondImage = try store.writeImage(Data("two".utf8), shareID: "new", filename: "b.jpg")
        try store.savePending(SharePayload(id: "new", destination: .lead, text: "Second", imagePaths: [secondImage]))
        XCTAssertEqual(store.loadPending()?.id, "new")
        XCTAssertNil(store.imageData(relativePath: firstImage))
        XCTAssertEqual(store.imageData(relativePath: secondImage), Data("two".utf8))
    }

    func testUnsafeImagePathsAreRefused() throws {
        XCTAssertNil(store.imageURL(relativePath: "../secret"))
        XCTAssertNil(store.imageURL(relativePath: "/etc/passwd"))
        XCTAssertNil(store.imageURL(relativePath: "shares/../pending-share.json"))
        XCTAssertThrowsError(try store.savePending(SharePayload(
            destination: .ask, text: "Hi", imagePaths: ["../escape.jpg"])))
        // Companion: a well-formed relative path is accepted.
        let ok = try store.writeImage(Data("ok".utf8), shareID: "s", filename: "ok.jpg")
        XCTAssertNotNil(store.imageURL(relativePath: ok))
    }

    func testEmptyShareAndTooManyImagesAreRefused() {
        XCTAssertThrowsError(try store.savePending(SharePayload(destination: .ask))) { error in
            XCTAssertEqual(error as? ShareStoreError, .emptyShare)
        }
        let paths = (0..<6).map { "shares/x/\($0).jpg" }
        XCTAssertThrowsError(try store.savePending(SharePayload(
            destination: .ask, text: "Hi", imagePaths: paths))) { error in
            XCTAssertEqual(error as? ShareStoreError, .tooManyImages)
        }
    }

    func testOversizedImageIsRefusedAndRemoved() throws {
        let big = Data(count: ShareAppGroup.maxImageBytes + 1)
        XCTAssertThrowsError(try store.writeImage(big, shareID: "s", filename: "big.jpg")) { error in
            XCTAssertEqual(error as? ShareStoreError, .imageTooLarge)
        }
        XCTAssertFalse(FileManager.default.fileExists(
            atPath: folder.appendingPathComponent("shares/s/big.jpg").path))
    }

    func testCopyImageFromDiskDoesNotNeedTheCallerToKeepTheBytes() throws {
        let source = folder.appendingPathComponent("source.jpg")
        try Data("from-disk".utf8).write(to: source)
        let relative = try store.copyImage(from: source, shareID: "copy", filename: "photo.jpg")
        XCTAssertEqual(store.imageData(relativePath: relative), Data("from-disk".utf8))
    }

    func testClearPendingWhenNothingIsPendingDoesNotThrow() {
        store.clearPending()
        XCTAssertNil(store.loadPending())
    }
}
