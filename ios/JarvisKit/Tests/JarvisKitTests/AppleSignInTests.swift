import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

private let tokenJSON = """
{"access_token":"ja1.apple","refresh_token":"r1","device_id":"dev_9","expires_in":3600,"token_type":"Bearer","person_key":"omar","role":"member","tenant":"t"}
"""

/// Sign in with Apple, as far as the phone's half goes: what it asks the
/// server for and what it sends. The bodies the transport answers with are
/// the ones app/apple_signin.py sends (docs/mobile/verify_apple_signin.py
/// checks that side).
final class AppleSignInTests: XCTestCase {
    private func client(_ transport: HTTPTransport) throws -> JarvisClient {
        let client = JarvisClient(transport: transport, aiConsent: true)
        try client.useOrigin("https://team.example.com")
        return client
    }

    func testTheRequestNonceIsTheSHA256OfTheServerNonce() {
        // SHA-256("abc"), the FIPS 180-4 example.
        XCTAssertEqual(
            AppleNonce(nonce: "abc").requestNonce,
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        XCTAssertNotEqual(AppleNonce(nonce: "abd").requestNonce, AppleNonce(nonce: "abc").requestNonce)
    }

    func testAuthMethodsReadAppleAndTreatAMissingKeyAsOff() throws {
        let now = try JSONDecoder().decode(
            AuthMethods.self, from: Data(#"{"passphrase":true,"google":false,"apple":true}"#.utf8))
        XCTAssertTrue(now.apple)
        XCTAssertFalse(now.google)
        // A server from before Apple sign-in does not send the key.
        let older = try JSONDecoder().decode(
            AuthMethods.self, from: Data(#"{"passphrase":true,"google":true}"#.utf8))
        XCTAssertFalse(older.apple)
        XCTAssertTrue(older.google)
        // And when the server cannot be asked at all, Apple is not offered.
        XCTAssertFalse(AuthMethods().apple)
    }

    func testAuthMethodsReadTheSameWithAndWithoutAPinKey() throws {
        // The server still sends `"pin": false` for builds that expect the
        // key. This build does not read it: there, absent, or even true, the
        // answer decodes to the same thing.
        let without = try JSONDecoder().decode(
            AuthMethods.self, from: Data(#"{"passphrase":false,"google":true,"apple":true}"#.utf8))
        XCTAssertEqual(without, AuthMethods(passphrase: false, google: true, apple: true))
        for pin in ["false", "true", "null", #""yes""#] {
            let with = try JSONDecoder().decode(
                AuthMethods.self, from: Data(#"{"pin":\#(pin),"passphrase":false,"google":true,"apple":true}"#.utf8))
            XCTAssertEqual(with, without, pin)
            XCTAssertEqual(SignInChoices(with).controls, ["Continue with Google", "Continue with Apple"], pin)
        }
        // The canary: a key that is read does change the answer.
        let other = try JSONDecoder().decode(
            AuthMethods.self, from: Data(#"{"pin":false,"passphrase":false,"google":false,"apple":true}"#.utf8))
        XCTAssertNotEqual(other, without)
    }

    func testSignInAsksForANonceSendsTheTokenWithItAndUsesTheBearer() async throws {
        let fake = RecordingTransport()
        fake.handler = { request in
            switch request.url?.path {
            case "/api/app/apple/nonce": return (200, #"{"nonce":"server-nonce-0123456789","expires_in":600}"#)
            case "/api/app/apple": return (200, tokenJSON)
            default: return (200, #"{"leads":[]}"#)
            }
        }
        let client = try client(fake)
        let nonce = try await client.appleNonce()
        XCTAssertEqual(nonce.nonce, "server-nonce-0123456789")
        XCTAssertEqual(fake.requests[0].httpMethod, "POST")

        try await client.signInWithApple(
            AppleCredential(identityToken: "header.claims.signature", authorizationCode: "auth-code"),
            nonce: nonce, deviceName: "")
        let sent = fake.body(1)
        XCTAssertEqual(sent["identity_token"] as? String, "header.claims.signature")
        // The nonce itself goes to the server; only its hash went to Apple.
        XCTAssertEqual(sent["nonce"] as? String, "server-nonce-0123456789")
        XCTAssertEqual(sent["authorization_code"] as? String, "auth-code")
        XCTAssertEqual(sent["platform"] as? String, "ios")
        XCTAssertEqual(sent["device_name"] as? String, "iPhone")
        XCTAssertNil(fake.requests[1].value(forHTTPHeaderField: "Authorization"))
        XCTAssertTrue(client.hasSession)

        _ = try await client.leads()
        XCTAssertEqual(fake.requests[2].value(forHTTPHeaderField: "Authorization"), "Bearer ja1.apple")
    }

    func testARefusedAppleSignInKeepsTheServersSentenceAndNoSession() async throws {
        let fake = RecordingTransport()
        let sentence = "This Apple Account is not on this team yet. Sign in the way you usually do, then link Apple in Settings."
        fake.handler = { request in
            request.url?.path == "/api/app/apple" ? (403, #"{"detail":"\#(sentence)"}"#) : (200, "{}")
        }
        let client = try client(fake)
        do {
            try await client.signInWithApple(
                AppleCredential(identityToken: "a.b.c", authorizationCode: nil),
                nonce: AppleNonce(nonce: "n"), deviceName: "Phone")
            XCTFail("a refusal must throw")
        } catch let error as JarvisError {
            XCTAssertEqual(error.serverMessage, sentence)
        }
        XCTAssertFalse(client.hasSession)
        // No code from Apple: the key is left out, not sent empty.
        XCTAssertNil(fake.body(0)["authorization_code"])
    }

    func testLinkStatusLinkAndUnlink() async throws {
        let fake = RecordingTransport()
        fake.handler = { request in
            switch (request.httpMethod ?? "GET", request.url?.path ?? "") {
            case ("GET", "/api/apple/link"):
                return (200, #"{"enabled":true,"linked":false,"email":null,"linked_at":null,"revocable":false}"#)
            case ("POST", "/api/apple/link"):
                return (200, #"{"enabled":true,"linked":true,"email":"zz77@privaterelay.appleid.com","linked_at":"2026-11-28T10:00:00+00:00","revocable":true}"#)
            case ("DELETE", "/api/apple/link"):
                return (200, #"{"ok":true,"linked":false,"removed":true,"revoked_at_apple":false,"detail":"Jarvis forgot this Apple Account."}"#)
            default:
                return (404, #"{"detail":"Not Found"}"#)
            }
        }
        let client = try client(fake)
        let before = try await client.appleLink()
        XCTAssertEqual(before, AppleLink(enabled: true, linked: false))

        let linked = try await client.linkApple(
            AppleCredential(identityToken: "a.b.c", authorizationCode: "code"), nonce: AppleNonce(nonce: "n1"))
        XCTAssertTrue(linked.linked)
        XCTAssertTrue(linked.revocable)
        XCTAssertEqual(linked.email, "zz77@privaterelay.appleid.com")
        XCTAssertEqual(fake.body(1)["nonce"] as? String, "n1")
        XCTAssertNil(fake.body(1)["device_name"])

        let gone = try await client.unlinkApple()
        XCTAssertTrue(gone.removed)
        XCTAssertFalse(gone.revokedAtApple)
        XCTAssertEqual(gone.detail, "Jarvis forgot this Apple Account.")
        XCTAssertEqual(fake.requests[2].httpMethod, "DELETE")
    }

    func testClosingASignInWithAppleSendsTheProofNotAPin() async throws {
        let fake = RecordingTransport()
        fake.handler = { request in
            request.url?.path == "/api/account/deletion-request"
                ? (200, #"{"ok":true,"deleted":false,"deactivated":true,"deletion":"pending","person_key":"omar","request_id":"adr_1","apple":{"unlinked":true,"revoked_at_apple":false},"detail":"Sign-in is turned off and a deletion request is recorded. Leads, tasks, and messages were not deleted."}"#)
                : (200, "{}")
        }
        let client = try client(fake)
        let receipt = try await client.requestAccountDeletion(
            apple: AppleCredential(identityToken: "a.b.c", authorizationCode: "unused"), nonce: AppleNonce(nonce: "n2"))
        let sent = fake.body(0)
        XCTAssertEqual(sent["confirm"] as? String, "request-account-deletion")
        XCTAssertEqual(sent["apple_identity_token"] as? String, "a.b.c")
        XCTAssertEqual(sent["apple_nonce"] as? String, "n2")
        XCTAssertNil(sent["pin"])
        XCTAssertEqual(receipt.apple, DeletionReceipt.AppleClosure(unlinked: true, revokedAtApple: false))
        // Apple was not told, so the person is told how to finish there.
        XCTAssertTrue(AppleWording.closed(receipt).hasSuffix(AppleWording.removeOnPhone))
        XCTAssertTrue(AppleWording.closed(receipt).hasPrefix(receipt.detail))
    }

    func testClosingWordsStayTheServersWhenAppleWasToldOrWasNeverLinked() throws {
        func receipt(_ apple: String) throws -> DeletionReceipt {
            try JSONDecoder().decode(DeletionReceipt.self, from: Data(
                #"{"ok":true,"deleted":false,"deactivated":true,"deletion":"pending","person_key":"omar","detail":"Sign-in is turned off."\#(apple)}"#.utf8))
        }
        XCTAssertEqual(AppleWording.closed(try receipt(#","apple":{"unlinked":true,"revoked_at_apple":true}"#)), "Sign-in is turned off.")
        XCTAssertEqual(AppleWording.closed(try receipt(#","apple":{"unlinked":false,"revoked_at_apple":false}"#)), "Sign-in is turned off.")
        // A server from before Apple sign-in sends no apple key.
        XCTAssertEqual(AppleWording.closed(try receipt("")), "Sign-in is turned off.")
    }

    func testSignInSubtitleNamesOnlyTheWaysInThisJarvisOffers() {
        var said: [String] = []
        // The operator passphrase is the web's; offered or not, the line is the same.
        for passphrase in [true, false] {
            let googleOnly = AuthMethods(passphrase: passphrase, google: true, apple: false)
            XCTAssertEqual(SignInWording.subtitle(googleOnly), "Continue with Google.")
            XCTAssertEqual(SignInChoices(googleOnly).controls, ["Continue with Google"])

            let appleOnly = AuthMethods(passphrase: passphrase, google: false, apple: true)
            XCTAssertEqual(SignInWording.subtitle(appleOnly), "Continue with Apple.")
            XCTAssertEqual(SignInChoices(appleOnly).controls, ["Continue with Apple"])

            let both = AuthMethods(passphrase: passphrase, google: true, apple: true)
            XCTAssertEqual(SignInWording.subtitle(both), "Continue with Google or Apple.")
            XCTAssertEqual(SignInChoices(both).controls, ["Continue with Google", "Continue with Apple"])

            // Neither: one sentence, and no button.
            let neither = AuthMethods(passphrase: passphrase, google: false, apple: false)
            XCTAssertEqual(SignInWording.subtitle(neither), "This server has no sign-in for the iPhone app.")
            XCTAssertEqual(SignInWording.subtitle(neither), SignInWording.none)
            XCTAssertEqual(SignInChoices(neither).controls, [])

            for methods in [googleOnly, appleOnly, both, neither] {
                said.append(SignInWording.subtitle(methods))
                said += SignInChoices(methods).controls
            }
        }
        XCTAssertEqual(said.count, 16)
        for words in said {
            XCTAssertFalse(words.lowercased().contains("pin"), words)
            XCTAssertFalse(words.lowercased().contains("passphrase"), words)
        }
    }

    func testThePrivacyPolicyLinkIsHTTPSAndNotOnATenant() {
        XCTAssertEqual(AppLinks.privacyPolicy.absoluteString, "https://yamin.io/privacy")
        XCTAssertEqual(AppLinks.privacyPolicy.scheme, "https")
    }
}
