import Foundation
#if canImport(Security)
import Security
#endif

/// What it takes to still be signed in after the app is closed: the phone's
/// tokens (a Google or an Apple sign-in) and the one address they belong to.
public struct SavedSession: Codable, Equatable, Sendable {
    /// The tenant host these credentials were issued by. They are sent
    /// nowhere else.
    public var host: String
    /// Nil only in a record that holds no tokens, such as one an earlier
    /// build wrote for a web cookie. The client cannot sign a request with
    /// such a record, so it deletes it and shows sign-in.
    public var tokens: AppTokens?
    public var tokensExpire: Date?

    public init(host: String, tokens: AppTokens? = nil, tokensExpire: Date? = nil) {
        self.host = host
        self.tokens = tokens
        self.tokensExpire = tokensExpire
    }

    var isEmpty: Bool { tokens == nil }
}

extension SavedSession: CustomStringConvertible, CustomDebugStringConvertible {
    /// Names only: a log line or a failed assertion never prints a credential.
    public var description: String {
        "SavedSession(host: \(host), tokens: \(tokens == nil ? "none" : "held"))"
    }

    public var debugDescription: String { description }
}

/// Where the session is kept between launches. The app uses the Keychain;
/// tests hand the client a store they can look inside.
public protocol SessionStore: AnyObject {
    func load() throws -> SavedSession?
    func save(_ session: SavedSession) throws
    func clear() throws
}

public enum SessionStoreError: Error, Equatable, CustomStringConvertible {
    /// A Keychain call answered something other than success.
    case keychain(operation: String, status: Int32)
    case unreadable

    public var description: String {
        switch self {
        case .keychain(let operation, let status): return "Keychain \(operation) failed (status \(status))"
        case .unreadable: return "The saved session could not be read"
        }
    }
}

/// A store that forgets when the process ends. For tests and previews.
public final class MemorySessionStore: SessionStore {
    public private(set) var saved: SavedSession?
    public private(set) var saves = 0
    public private(set) var clears = 0

    public init(_ saved: SavedSession? = nil) {
        self.saved = saved
    }

    public func load() throws -> SavedSession? { saved }

    public func save(_ session: SavedSession) throws {
        saved = session
        saves += 1
    }

    public func clear() throws {
        saved = nil
        clears += 1
    }
}

/// The store a real device uses.
public enum DeviceSessionStore {
    /// The Keychain item's service: the app's bundle id, so two apps (or a
    /// development and a release build) never read each other's session.
    public static var service: String {
        "\(Bundle.main.bundleIdentifier ?? "JarvisKit").session"
    }

    /// The Keychain where there is one. Nil on a platform without it (the
    /// Linux test build), where a session lasts as long as the process.
    public static func make() -> SessionStore? {
        #if canImport(Security)
        return KeychainSessionStore(service: service)
        #else
        return nil
        #endif
    }
}

#if canImport(Security)
/// One generic-password item holding the session as JSON. It can be read
/// after the first unlock (so a background refresh works), never leaves
/// this device, and is not synced.
public final class KeychainSessionStore: SessionStore {
    private let service: String
    private let account: String

    public init(service: String = DeviceSessionStore.service, account: String = "session") {
        self.service = service
        self.account = account
    }

    private var item: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    public func load() throws -> SavedSession? {
        var query = item
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var found: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &found)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else {
            throw SessionStoreError.keychain(operation: "read", status: status)
        }
        guard let data = found as? Data, let saved = try? JSONDecoder().decode(SavedSession.self, from: data) else {
            throw SessionStoreError.unreadable
        }
        return saved
    }

    public func save(_ session: SavedSession) throws {
        let data = try JSONEncoder().encode(session)
        let update: [String: Any] = [kSecValueData as String: data]
        var status = SecItemUpdate(item as CFDictionary, update as CFDictionary)
        if status == errSecItemNotFound {
            var add = item
            add[kSecValueData as String] = data
            add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            status = SecItemAdd(add as CFDictionary, nil)
        }
        guard status == errSecSuccess else {
            throw SessionStoreError.keychain(operation: "save", status: status)
        }
    }

    public func clear() throws {
        let status = SecItemDelete(item as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw SessionStoreError.keychain(operation: "delete", status: status)
        }
    }
}
#endif
