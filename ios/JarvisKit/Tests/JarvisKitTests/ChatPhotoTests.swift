import XCTest
@testable import JarvisKit

final class ChatPhotoTests: XCTestCase {
    func testSniffsJPEGPNGGIFWEBPAndHEIC() {
        XCTAssertEqual(ChatPhoto.sniffMIME(Data([0xFF, 0xD8, 0xFF, 0xE0])), "image/jpeg")
        XCTAssertEqual(
            ChatPhoto.sniffMIME(Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00])),
            "image/png")
        XCTAssertEqual(ChatPhoto.sniffMIME(Data("GIF89a......".utf8)), "image/gif")
        var webp = Data("RIFF".utf8)
        webp.append(contentsOf: [0, 0, 0, 0])
        webp.append(Data("WEBP".utf8))
        XCTAssertEqual(ChatPhoto.sniffMIME(webp), "image/webp")
        XCTAssertEqual(ChatPhoto.sniffMIME(heic(brand: "heic")), "image/heic")
        XCTAssertEqual(ChatPhoto.sniffMIME(heic(brand: "mif1")), "image/heic")
        XCTAssertTrue(ChatPhoto.isHEIC(heic(brand: "heif")))
        XCTAssertNil(ChatPhoto.sniffMIME(Data("not a photo".utf8)))
        XCTAssertNil(ChatPhoto.sniffMIME(Data()))
    }

    func testHEICIsNotUploadedAsTheOriginal() {
        XCTAssertNil(ChatPhoto.originalIfServerAccepts(heic(brand: "heic")))
        let jpeg = Data([0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10])
        let kept = ChatPhoto.originalIfServerAccepts(jpeg)
        XCTAssertEqual(kept?.mime, "image/jpeg")
        XCTAssertEqual(kept?.filename, "photo.jpg")
        let png = Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
        XCTAssertEqual(ChatPhoto.originalIfServerAccepts(png)?.mime, "image/png")
    }

    func testRefuseEmptyAndOversize() {
        XCTAssertEqual(ChatPhoto.refuseReason(byteCount: 0), ChatPhoto.emptyMessage)
        XCTAssertNil(ChatPhoto.refuseReason(byteCount: 12))
        XCTAssertEqual(ChatPhoto.refuseReason(byteCount: ChatPhoto.maxUploadBytes), nil)
        XCTAssertEqual(ChatPhoto.refuseReason(byteCount: ChatPhoto.maxUploadBytes + 1), ChatPhoto.tooLargeMessage)
        XCTAssertNil(ChatPhoto.originalIfServerAccepts(Data()))
    }

    func testJPEGFilenameRewritesTheExtension() {
        XCTAssertEqual(ChatPhoto.jpegFilename(from: "IMG_1234.HEIC"), "IMG_1234.jpg")
        XCTAssertEqual(ChatPhoto.jpegFilename(from: "Screenshot.PNG"), "Screenshot.jpg")
        XCTAssertEqual(ChatPhoto.jpegFilename(from: ""), "photo.jpg")
        XCTAssertEqual(ChatPhoto.defaultFilename, "photo.jpg")
    }

    func testPhotoOnlyTurnsCanSendFromHomeAndChat() {
        XCTAssertTrue(ChatPhoto.canSend(text: "", attachmentCount: 1, uploading: false, streaming: false))
        XCTAssertTrue(ChatPhoto.canSend(text: "look", attachmentCount: 0, uploading: false, streaming: false))
        XCTAssertFalse(ChatPhoto.canSend(text: "  ", attachmentCount: 0, uploading: false, streaming: false))
        XCTAssertFalse(ChatPhoto.canSend(text: "look", attachmentCount: 1, uploading: true, streaming: false))
        XCTAssertTrue(ChatPhoto.shouldAutoSendOpening(sendOpening: true, text: "", attachmentCount: 1))
        XCTAssertTrue(ChatPhoto.shouldAutoSendOpening(sendOpening: true, text: "hi", attachmentCount: 0))
        XCTAssertFalse(ChatPhoto.shouldAutoSendOpening(sendOpening: false, text: "hi", attachmentCount: 1))
        XCTAssertFalse(ChatPhoto.shouldAutoSendOpening(sendOpening: true, text: "", attachmentCount: 0))
    }

    func testUploadStillPostsMultipartAfterAHomeHandoff() async throws {
        let fake = RecordingTransport()
        fake.handler = { _ in (201, #"{"attachment":{"id":"att_home","filename":"photo.jpg","is_image":true}}"#) }
        let client = JarvisClient(transport: fake, aiConsent: true)
        try client.useOrigin("https://team.example.com")
        let jpeg = Data([0xFF, 0xD8, 0xFF, 0x01, 0x02])
        XCTAssertNil(ChatPhoto.refuseReason(byteCount: jpeg.count))
        let saved = try await client.uploadAttachment(
            threadID: "direct", filename: ChatPhoto.defaultFilename, mime: ChatPhoto.jpegMIME, data: jpeg)
        XCTAssertEqual(saved.id, "att_home")
        XCTAssertEqual(fake.requests[0].url?.path, "/api/threads/direct/attachments")
        let body = String(decoding: fake.requests[0].httpBody ?? Data(), as: UTF8.self)
        XCTAssertTrue(body.contains("name=\"file\"; filename=\"photo.jpg\""))
        XCTAssertTrue(body.contains("Content-Type: image/jpeg"))
    }

    private func heic(brand: String) -> Data {
        var data = Data([0x00, 0x00, 0x00, 0x18])
        data.append(Data("ftyp".utf8))
        data.append(Data(brand.utf8))
        data.append(Data("mif1".utf8))
        return data
    }
}
