import Foundation

/// App Group, URL scheme, and on-disk names shared by the Yamin app and its
/// Share Extension. The extension writes a pending payload here; the app
/// reads it, routes the person, then deletes it.
public enum ShareAppGroup {
    public static let identifier = "group.com.34dev.jarvis"
    public static let urlScheme = "yamin"
    public static let shareHost = "share"
    public static let shareURL = URL(string: "yamin://share")!
    public static let pendingFileName = "pending-share.json"
    public static let channelsFileName = "channels.json"
    public static let sharesFolderName = "shares"
    public static let maxImages = 5
    public static let maxImageBytes = 10 * 1024 * 1024
}

/// Where the person asked the shared item to go.
public enum ShareDestination: String, Codable, Equatable, Sendable {
    case ask
    case channel
    case task
    case lead
}

/// One channel the main app last loaded, so the Share Extension can list them
/// without talking to the server.
public struct ShareChannel: Codable, Equatable, Identifiable, Sendable {
    public var id: String
    public var name: String

    public init(id: String, name: String) {
        self.id = id
        self.name = name
    }
}

/// What the Share Extension saved for the main app to pick up.
public struct SharePayload: Codable, Equatable, Sendable {
    public var id: String
    public var destination: ShareDestination
    /// Set when the person picked a cached channel. Nil means "pick in the app".
    public var channelId: String?
    public var url: String?
    public var text: String?
    public var note: String?
    /// Paths relative to the App Group container, under `shares/<id>/`.
    public var imagePaths: [String]
    public var createdAt: TimeInterval

    public init(
        id: String = UUID().uuidString,
        destination: ShareDestination,
        channelId: String? = nil,
        url: String? = nil,
        text: String? = nil,
        note: String? = nil,
        imagePaths: [String] = [],
        createdAt: TimeInterval = Date().timeIntervalSince1970
    ) {
        self.id = id
        self.destination = destination
        self.channelId = channelId
        self.url = url
        self.text = text
        self.note = note
        self.imagePaths = imagePaths
        self.createdAt = createdAt
    }

    /// Note, then shared text, then the URL when the text does not already
    /// contain it. Empty pieces are dropped.
    public var composerText: String {
        ShareWording.composed(url: url, text: text, note: note)
    }
}

public enum ShareWording {
    public static func composed(url: String?, text: String?, note: String?) -> String {
        var parts: [String] = []
        if let note = trimmed(note) { parts.append(note) }
        if let text = trimmed(text) { parts.append(text) }
        if let url = trimmed(url) {
            let already = parts.contains { $0.contains(url) }
            if !already { parts.append(url) }
        }
        return parts.joined(separator: "\n")
    }

    /// Tasks and leads have no image field. The share sheet says so, and the
    /// prefilled text keeps a mention so the photos are not dropped silently.
    public static func photosStayInChat(count: Int) -> String {
        guard count > 0 else { return "" }
        let noun = count == 1 ? "photo" : "photos"
        return "\(count) \(noun) shared. Photos attach in Ask Yamin or a group chat."
    }

    public static func textKeepingPhotoMention(_ text: String, imageCount: Int) -> String {
        let mention = photosStayInChat(count: imageCount)
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if mention.isEmpty { return trimmed }
        if trimmed.isEmpty { return mention }
        return trimmed + "\n" + mention
    }

    /// A short first line that is not a URL becomes the lead's name; the rest
    /// goes in notes. A URL-only share leaves the name empty for the person.
    public static func leadPrefill(_ text: String) -> (name: String, notes: String) {
        let lines = text.split(separator: "\n", omittingEmptySubsequences: true).map(String.init)
        guard let first = lines.first else { return ("", "") }
        if first.count <= 80, !first.contains("://") {
            return (first, lines.dropFirst().joined(separator: "\n"))
        }
        return ("", text)
    }

    public static func isShareURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == ShareAppGroup.urlScheme else { return false }
        if url.host?.lowercased() == ShareAppGroup.shareHost { return true }
        let path = url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")).lowercased()
        return path == ShareAppGroup.shareHost
    }

    private static func trimmed(_ value: String?) -> String? {
        guard let value else { return nil }
        let text = value.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? nil : text
    }
}

public enum ShareStoreError: Error, Equatable {
    case noContainer
    case unsafePath
    case tooManyImages
    case imageTooLarge
    case emptyShare
}

/// Reads and writes the App Group container. Tests pass a temporary folder;
/// the app and the extension use `appGroup()`.
public struct ShareStore: Sendable {
    public var root: URL
    private let fileManager: FileManager

    public init(root: URL, fileManager: FileManager = .default) {
        self.root = root
        self.fileManager = fileManager
    }

    public static func appGroup(fileManager: FileManager = .default) -> ShareStore? {
        #if os(iOS) || os(macOS) || os(tvOS) || os(watchOS) || os(visionOS)
        guard let root = fileManager.containerURL(
            forSecurityApplicationGroupIdentifier: ShareAppGroup.identifier)
        else { return nil }
        return ShareStore(root: root, fileManager: fileManager)
        #else
        return nil
        #endif
    }

    public func saveChannels(_ channels: [ShareChannel]) throws {
        try ensureRoot()
        let data = try JSONEncoder().encode(channels)
        try data.write(to: channelsURL, options: .atomic)
    }

    public func loadChannels() -> [ShareChannel] {
        guard let data = try? Data(contentsOf: channelsURL) else { return [] }
        return (try? JSONDecoder().decode([ShareChannel].self, from: data)) ?? []
    }

    public func clearChannels() {
        try? fileManager.removeItem(at: channelsURL)
    }

    /// Copies one image into `shares/<shareID>/` and returns the relative path.
    /// The bytes are written as they arrive; nothing here decodes a full-size image.
    public func copyImage(from source: URL, shareID: String, filename: String) throws -> String {
        try ensureRoot()
        let folder = try shareFolder(shareID)
        try fileManager.createDirectory(at: folder, withIntermediateDirectories: true)
        let safeName = Self.safeFilename(filename)
        let destination = folder.appendingPathComponent(safeName)
        if fileManager.fileExists(atPath: destination.path) {
            try fileManager.removeItem(at: destination)
        }
        try fileManager.copyItem(at: source, to: destination)
        let size = (try? fileManager.attributesOfItem(atPath: destination.path)[.size] as? NSNumber)?.intValue ?? 0
        if size > ShareAppGroup.maxImageBytes {
            try? fileManager.removeItem(at: destination)
            throw ShareStoreError.imageTooLarge
        }
        return "\(ShareAppGroup.sharesFolderName)/\(shareID)/\(safeName)"
    }

    public func writeImage(_ data: Data, shareID: String, filename: String) throws -> String {
        if data.count > ShareAppGroup.maxImageBytes { throw ShareStoreError.imageTooLarge }
        try ensureRoot()
        let folder = try shareFolder(shareID)
        try fileManager.createDirectory(at: folder, withIntermediateDirectories: true)
        let safeName = Self.safeFilename(filename)
        let destination = folder.appendingPathComponent(safeName)
        try data.write(to: destination, options: .atomic)
        return "\(ShareAppGroup.sharesFolderName)/\(shareID)/\(safeName)"
    }

    public func savePending(_ payload: SharePayload) throws {
        if payload.imagePaths.count > ShareAppGroup.maxImages { throw ShareStoreError.tooManyImages }
        let text = payload.composerText
        if text.isEmpty && payload.imagePaths.isEmpty { throw ShareStoreError.emptyShare }
        for path in payload.imagePaths {
            _ = try resolvedImageURL(path)
        }
        if let existing = loadPending(), existing.id != payload.id {
            removeShareFiles(existing)
        }
        try ensureRoot()
        let data = try JSONEncoder().encode(payload)
        try data.write(to: pendingURL, options: .atomic)
    }

    public func loadPending() -> SharePayload? {
        guard let data = try? Data(contentsOf: pendingURL) else { return nil }
        return try? JSONDecoder().decode(SharePayload.self, from: data)
    }

    public func imageData(relativePath: String) -> Data? {
        guard let url = try? resolvedImageURL(relativePath) else { return nil }
        return try? Data(contentsOf: url)
    }

    public func imageURL(relativePath: String) -> URL? {
        try? resolvedImageURL(relativePath)
    }

    /// Drops the pending payload and the image files it named. Safe to call
    /// when nothing is pending.
    public func clearPending() {
        if let payload = loadPending() {
            removeShareFiles(payload)
        }
        try? fileManager.removeItem(at: pendingURL)
    }

    private var pendingURL: URL { root.appendingPathComponent(ShareAppGroup.pendingFileName) }
    private var channelsURL: URL { root.appendingPathComponent(ShareAppGroup.channelsFileName) }

    private func ensureRoot() throws {
        try fileManager.createDirectory(at: root, withIntermediateDirectories: true)
    }

    private func shareFolder(_ shareID: String) throws -> URL {
        let id = Self.safeFilename(shareID)
        guard !id.isEmpty else { throw ShareStoreError.unsafePath }
        return root.appendingPathComponent(ShareAppGroup.sharesFolderName).appendingPathComponent(id)
    }

    private func resolvedImageURL(_ relativePath: String) throws -> URL {
        let trimmed = relativePath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !trimmed.hasPrefix("/"), !trimmed.contains("..") else {
            throw ShareStoreError.unsafePath
        }
        let parts = trimmed.split(separator: "/").map(String.init)
        guard parts.count == 3,
              parts[0] == ShareAppGroup.sharesFolderName,
              !parts[1].isEmpty,
              !parts[2].isEmpty
        else { throw ShareStoreError.unsafePath }
        let url = root.appendingPathComponent(parts[0]).appendingPathComponent(parts[1]).appendingPathComponent(parts[2])
        let rootPath = root.standardizedFileURL.path
        let filePath = url.standardizedFileURL.path
        guard filePath.hasPrefix(rootPath + "/") else { throw ShareStoreError.unsafePath }
        return url
    }

    private func removeShareFiles(_ payload: SharePayload) {
        let folder = root.appendingPathComponent(ShareAppGroup.sharesFolderName)
            .appendingPathComponent(Self.safeFilename(payload.id))
        try? fileManager.removeItem(at: folder)
        for path in payload.imagePaths {
            if let url = try? resolvedImageURL(path) {
                try? fileManager.removeItem(at: url)
            }
        }
    }

    static func safeFilename(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleaned = trimmed
            .replacingOccurrences(of: "/", with: "-")
            .replacingOccurrences(of: ":", with: "-")
            .replacingOccurrences(of: "..", with: "-")
        return cleaned.isEmpty ? "image" : cleaned
    }
}
