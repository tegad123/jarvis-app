import Foundation
import ImageIO
import UniformTypeIdentifiers
import UIKit
import JarvisKit

/// Pulls a URL, text, and up to five images out of the share sheet.
/// Images are copied to disk; previews are downsampled with ImageIO so a
/// full-resolution photo is never decoded into memory.
enum ShareIntake {
    struct Draft {
        var url: String?
        var text: String?
        var imageFiles: [URL]
        var previewPNGs: [Data]
    }

    static func load(from context: NSExtensionContext?) async -> Draft {
        var url: String?
        var texts: [String] = []
        var imageFiles: [URL] = []
        let items = (context?.inputItems as? [NSExtensionItem]) ?? []
        for item in items {
            if let attributed = item.attributedContentText?.string {
                let trimmed = attributed.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty { texts.append(trimmed) }
            }
            for provider in item.attachments ?? [] {
                if imageFiles.count < ShareAppGroup.maxImages, isImage(provider) {
                    if let file = await copyImageFile(from: provider) {
                        imageFiles.append(file)
                    }
                    continue
                }
                if url == nil, let found = await loadURL(from: provider) {
                    url = found
                    continue
                }
                if let found = await loadText(from: provider) {
                    texts.append(found)
                }
            }
        }
        let text = uniqueJoined(texts, dropping: url)
        let previews = imageFiles.compactMap { downsamplePreview(at: $0) }
        return Draft(url: url, text: text, imageFiles: imageFiles, previewPNGs: previews)
    }

    private static func isImage(_ provider: NSItemProvider) -> Bool {
        provider.hasItemConformingToTypeIdentifier(UTType.image.identifier)
    }

    private static func loadURL(from provider: NSItemProvider) async -> String? {
        guard provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) else { return nil }
        return await withCheckedContinuation { continuation in
            provider.loadItem(forTypeIdentifier: UTType.url.identifier, options: nil) { item, _ in
                if let url = item as? URL {
                    continuation.resume(returning: url.absoluteString)
                } else if let url = item as? NSURL {
                    continuation.resume(returning: url.absoluteString)
                } else if let text = item as? String, let url = URL(string: text), url.scheme != nil {
                    continuation.resume(returning: url.absoluteString)
                } else {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    private static func loadText(from provider: NSItemProvider) async -> String? {
        guard provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier)
                || provider.hasItemConformingToTypeIdentifier(UTType.text.identifier)
        else { return nil }
        let type = provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier)
            ? UTType.plainText.identifier : UTType.text.identifier
        return await withCheckedContinuation { continuation in
            provider.loadItem(forTypeIdentifier: type, options: nil) { item, _ in
                if let text = item as? String {
                    continuation.resume(returning: text)
                } else if let text = item as? NSString {
                    continuation.resume(returning: text as String)
                } else if let data = item as? Data, let text = String(data: data, encoding: .utf8) {
                    continuation.resume(returning: text)
                } else {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    /// Copies the provider's file representation straight to a temp file.
    /// Falls back to data only when iOS will not give a file, and still
    /// writes that data to disk instead of keeping a decoded image.
    private static func copyImageFile(from provider: NSItemProvider) async -> URL? {
        let type = UTType.image.identifier
        if let file = await loadFile(provider, type: type) {
            return file
        }
        return await withCheckedContinuation { continuation in
            provider.loadDataRepresentation(forTypeIdentifier: type) { data, _ in
                guard let data, data.count <= ShareAppGroup.maxImageBytes else {
                    continuation.resume(returning: nil)
                    return
                }
                let dest = FileManager.default.temporaryDirectory
                    .appendingPathComponent("yamin-share-\(UUID().uuidString).img")
                do {
                    try data.write(to: dest, options: .atomic)
                    continuation.resume(returning: dest)
                } catch {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    private static func loadFile(_ provider: NSItemProvider, type: String) async -> URL? {
        await withCheckedContinuation { continuation in
            provider.loadFileRepresentation(forTypeIdentifier: type) { url, _ in
                guard let url else {
                    continuation.resume(returning: nil)
                    return
                }
                let dest = FileManager.default.temporaryDirectory
                    .appendingPathComponent("yamin-share-\(UUID().uuidString).\(url.pathExtension.isEmpty ? "img" : url.pathExtension)")
                do {
                    if FileManager.default.fileExists(atPath: dest.path) {
                        try FileManager.default.removeItem(at: dest)
                    }
                    try FileManager.default.copyItem(at: url, to: dest)
                    continuation.resume(returning: dest)
                } catch {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    /// A small PNG for the share sheet preview. ImageIO reads a thumbnail
    /// without decoding the full image.
    static func downsamplePreview(at url: URL, maxPixel: Int = 240) -> Data? {
        let sourceOptions = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let source = CGImageSourceCreateWithURL(url as CFURL, sourceOptions) else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixel,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
        let data = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString, 1, nil) else {
            return nil
        }
        CGImageDestinationAddImage(destination, image, nil)
        guard CGImageDestinationFinalize(destination) else { return nil }
        return data as Data
    }

    private static func uniqueJoined(_ texts: [String], dropping url: String?) -> String? {
        var seen = Set<String>()
        var parts: [String] = []
        for raw in texts {
            let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty, seen.insert(text).inserted else { continue }
            if let url, text == url { continue }
            parts.append(text)
        }
        return parts.isEmpty ? nil : parts.joined(separator: "\n")
    }
}

enum ShareOpen {
    /// Asks iOS to open Yamin. A decline is not a crash: the payload stays
    /// in the App Group container for the next launch.
    static func openMainApp(from controller: UIResponder?, context: NSExtensionContext?) {
        let url = ShareAppGroup.shareURL
        if let context {
            context.open(url) { success in
                if !success { openViaResponderChain(url, from: controller) }
            }
            return
        }
        openViaResponderChain(url, from: controller)
    }

    private static func openViaResponderChain(_ url: URL, from start: UIResponder?) {
        let selector = NSSelectorFromString("openURL:")
        var responder = start
        while let current = responder {
            if current.responds(to: selector) {
                current.perform(selector, with: url)
                return
            }
            responder = current.next
        }
    }
}
