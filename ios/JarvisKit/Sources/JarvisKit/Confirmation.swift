import Foundation

// Confirming a deletion with a fresh sign-in (app/reauth.py). Closing a
// sign-in and deleting a team both ask that whoever holds the phone signs in
// again at that moment, with Google or with Apple. This file is the Google
// half that is not networking: which page may be opened, and what the sheet
// came back with.

/// What a fresh sign-in is asked to confirm. The raw value is the server's
/// word for it.
public enum ConfirmationPurpose: String, Equatable, Sendable {
    case accountDeletion = "account-deletion"
    /// The signed-in person, when they are not an owner.
    case selfDeletion = "self-deletion"
    /// Owner only.
    case teamDeletion = "team-deletion"
}

/// What a fresh Google sign-in came back with: an opaque value the server
/// takes once, within five minutes, from the same person's session, for the
/// purpose it was made for. It is not a sign-in code and signs nobody in.
public struct GoogleProof: Equatable, Sendable {
    public var proof: String
    /// True when Google said when the person signed in and the server
    /// checked it was recent.
    public var dated: Bool

    public init(proof: String, dated: Bool) {
        self.proof = proof
        self.dated = dated
    }
}

/// A fresh sign-in that confirmed nothing. `message` is the sentence to show.
public struct ConfirmationRefused: Error, Equatable {
    /// The server's word for why: wrong_account, stale, undated,
    /// account_off or failed. "failed" too when the sheet came back with
    /// nothing the app can use.
    public var reason: String
    public var message: String

    public init(reason: String, message: String) {
        self.reason = reason
        self.message = message
    }

    static let failed = ConfirmationRefused(reason: "failed", message: ConfirmWording.googleFailed)
}

public enum GoogleConfirmation {
    /// The tenant's page that sends the browser to Google and back.
    public static let path = "/app/confirm"

    /// The page to open for a confirmation, given what the server named in
    /// `start_url`. Nil unless that is `path` on the tenant's own origin:
    /// the same scheme, host and port, with no name or password in front of
    /// the host and no fragment. The sheet shows whatever it is given, so an
    /// address anywhere else is never opened.
    ///
    /// What comes back is built from the tenant's origin and `path`, with
    /// the query the server sent, and not from the server's string.
    public static func startURL(_ named: String, on origin: TenantOrigin) -> URL? {
        guard let asked = URLComponents(string: named),
              let scheme = asked.scheme?.lowercased(), scheme == origin.url.scheme?.lowercased(),
              asked.user == nil, asked.password == nil,
              let host = asked.host, host.lowercased() == origin.host.lowercased(),
              knownPort(asked.port, scheme) == knownPort(origin.url.port, scheme),
              asked.percentEncodedPath == path,
              asked.fragment == nil,
              var own = URLComponents(url: origin.url, resolvingAgainstBaseURL: false) else { return nil }
        own.percentEncodedPath = path
        own.percentEncodedQuery = asked.percentEncodedQuery
        return own.url
    }

    /// The port an address means: the one written, or HTTPS's own.
    private static func knownPort(_ written: Int?, _ scheme: String) -> Int? {
        written ?? (scheme == "https" ? 443 : nil)
    }

    /// Reads what the confirmation sheet came back to the app with:
    /// `jarvis://auth?proof=…&purpose=…&dated=1|0` when Google confirmed, or
    /// `jarvis://auth?confirm_error=…&message=…&purpose=…` when it did not.
    ///
    /// A proof counts only when it is for `purpose`, the one that was asked
    /// for. A refusal carries the server's sentence. Anything else is a
    /// failure: no proof, or a `code`, which signs a phone in and confirms
    /// nothing.
    public static func read(callback url: URL, asked purpose: ConfirmationPurpose) -> Result<GoogleProof, ConfirmationRefused> {
        guard url.scheme?.lowercased() == JarvisClient.appCallbackScheme,
              let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.percentEncodedQuery else {
            return .failure(.failed)
        }
        let said = fields(query)
        if let reason = said["confirm_error"] {
            return .failure(ConfirmationRefused(reason: reason, message: said["message"] ?? ConfirmWording.googleFailed))
        }
        guard said["code"] == nil, let proof = said["proof"], said["purpose"] == purpose.rawValue else {
            return .failure(.failed)
        }
        return .success(GoogleProof(proof: proof, dated: said["dated"] == "1"))
    }

    /// A query string as the server's redirect writes it: form encoding,
    /// where a blank is "+". An empty value reads as absent; the first of a
    /// repeated name wins.
    private static func fields(_ query: String) -> [String: String] {
        var out: [String: String] = [:]
        for pair in query.split(separator: "&") {
            let parts = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard parts.count == 2,
                  let name = decoded(parts[0]), let value = decoded(parts[1]),
                  !value.isEmpty, out[name] == nil else { continue }
            out[name] = value
        }
        return out
    }

    private static func decoded(_ text: Substring) -> String? {
        text.replacingOccurrences(of: "+", with: " ").removingPercentEncoding
    }
}
