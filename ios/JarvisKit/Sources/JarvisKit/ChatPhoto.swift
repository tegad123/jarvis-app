import Foundation

/// Chat photo rules shared by the phone picker and the upload client.
/// The phone re-encodes HEIC, PNG and JPEG to a JPEG the server accepts;
/// these helpers decide what arrived, whether it can be sent, and when a
/// home-screen pick has to travel with the first Ask Yamin turn.
public enum ChatPhoto {
    /// Matches `attachments.MAX_UPLOAD_BYTES` and the web composer.
    public static let maxUploadBytes = 10 * 1024 * 1024

    public static let jpegMIME = "image/jpeg"
    public static let defaultFilename = "photo.jpg"

    public static let unreadableMessage = "That photo could not be read."
    public static let emptyMessage = "That photo was empty."
    public static let tooLargeMessage = "That file is over 10 MB."
    public static let loadingMessage = "Conversations are still loading. Try the photo again in a moment."

    /// MIME types the server stores and the model can see.
    public static let serverImageMIMEs: Set<String> = [
        "image/jpeg", "image/png", "image/webp", "image/gif",
    ]

    /// What the file arrived as, from its magic bytes. Nil when it is not a
    /// photo the phone is expected to handle.
    public static func sniffMIME(_ data: Data) -> String? {
        if data.count >= 3, data[0] == 0xFF, data[1] == 0xD8, data[2] == 0xFF {
            return "image/jpeg"
        }
        if data.count >= 8,
           data[0] == 0x89, data[1] == 0x50, data[2] == 0x4E, data[3] == 0x47,
           data[4] == 0x0D, data[5] == 0x0A, data[6] == 0x1A, data[7] == 0x0A {
            return "image/png"
        }
        if data.count >= 6 {
            let gif = String(data: data.prefix(6), encoding: .ascii)
            if gif == "GIF87a" || gif == "GIF89a" { return "image/gif" }
        }
        if data.count >= 12,
           String(data: data.prefix(4), encoding: .ascii) == "RIFF",
           String(data: data.subdata(in: 8..<12), encoding: .ascii) == "WEBP" {
            return "image/webp"
        }
        if isHEIC(data) { return "image/heic" }
        return nil
    }

    /// ISO BMFF brands used by iPhone photos and Live Photo stills.
    public static func isHEIC(_ data: Data) -> Bool {
        guard data.count >= 12 else { return false }
        guard String(data: data.subdata(in: 4..<8), encoding: .ascii) == "ftyp" else { return false }
        let brand = String(data: data.subdata(in: 8..<12), encoding: .ascii) ?? ""
        return ["heic", "heif", "heix", "hevc", "hevx", "mif1", "msf1", "heim", "heis"].contains(brand)
    }

    public static func jpegFilename(from original: String) -> String {
        let trimmed = original.trimmingCharacters(in: .whitespacesAndNewlines)
        let base = (trimmed as NSString).deletingPathExtension
        let name = base.isEmpty ? "photo" : base
        return "\(name).jpg"
    }

    /// Why this payload cannot be uploaded, or nil when it can.
    public static func refuseReason(byteCount: Int) -> String? {
        if byteCount <= 0 { return emptyMessage }
        if byteCount > maxUploadBytes { return tooLargeMessage }
        return nil
    }

    /// After a failed re-encode, a JPEG/PNG/GIF/WebP the server already
    /// accepts can still be sent as-is. HEIC cannot: Anthropic rejects it.
    public static func originalIfServerAccepts(_ data: Data) -> (filename: String, mime: String)? {
        guard refuseReason(byteCount: data.count) == nil else { return nil }
        guard let mime = sniffMIME(data), serverImageMIMEs.contains(mime) else { return nil }
        let ext: String
        switch mime {
        case "image/png": ext = "png"
        case "image/gif": ext = "gif"
        case "image/webp": ext = "webp"
        default: ext = "jpg"
        }
        return ("photo.\(ext)", mime)
    }

    /// Home and a conversation both send when there is text or a photo.
    public static func canSend(text: String, attachmentCount: Int, uploading: Bool, streaming: Bool) -> Bool {
        if uploading || streaming { return false }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty || attachmentCount > 0
    }

    /// Opening Ask Yamin from home has to send a photo-only turn too.
    public static func shouldAutoSendOpening(sendOpening: Bool, text: String, attachmentCount: Int) -> Bool {
        sendOpening && canSend(text: text, attachmentCount: attachmentCount, uploading: false, streaming: false)
    }
}
