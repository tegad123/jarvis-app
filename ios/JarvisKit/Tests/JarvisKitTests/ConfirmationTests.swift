import XCTest
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import JarvisKit

/// Confirming a deletion with a fresh sign-in: which page the app will
/// open, what it makes of what the sheet came back with, and what it then
/// sends.
final class ConfirmationTests: XCTestCase {
    private func origin(_ address: String = "https://team.example.com") throws -> TenantOrigin {
        try TenantOrigin.parse(address).get()
    }

    private func signedIn(_ fake: RecordingTransport, at address: String = "https://team.example.com") async throws -> JarvisClient {
        let client = JarvisClient(transport: fake, aiConsent: true)
        try client.useOrigin(address)
        let answers = fake.handler
        fake.handler = { _ in (200, phoneTokensJSON) }
        try await client.exchange(code: "one-time", verifier: "v", deviceName: "iPhone")
        fake.handler = answers
        fake.requests = []
        return client
    }

    // MARK: The page that is opened

    func testAStartPageOnTheTenantsOwnOriginIsOpened() throws {
        let team = try origin()
        XCTAssertEqual(
            GoogleConfirmation.startURL("https://team.example.com/app/confirm?ticket=abc", on: team)?.absoluteString,
            "https://team.example.com/app/confirm?ticket=abc")
        // The port HTTPS means, written out, is the same origin.
        XCTAssertEqual(
            GoogleConfirmation.startURL("https://team.example.com:443/app/confirm?ticket=abc", on: team)?.absoluteString,
            "https://team.example.com/app/confirm?ticket=abc")
        // A host is the same host in any case.
        XCTAssertEqual(
            GoogleConfirmation.startURL("HTTPS://Team.Example.com/app/confirm?ticket=abc", on: team)?.absoluteString,
            "https://team.example.com/app/confirm?ticket=abc")
        // The query is the server's, as it wrote it.
        XCTAssertEqual(
            GoogleConfirmation.startURL("https://team.example.com/app/confirm?ticket=a%2Bb&purpose=team-deletion", on: team)?.query,
            "ticket=a%2Bb&purpose=team-deletion")
        XCTAssertEqual(
            GoogleConfirmation.startURL("https://team.example.com/app/confirm", on: team)?.absoluteString,
            "https://team.example.com/app/confirm")

        // A tenant on a port of its own.
        let ported = try origin("https://team.example.com:8443")
        XCTAssertEqual(
            GoogleConfirmation.startURL("https://team.example.com:8443/app/confirm?ticket=abc", on: ported)?.absoluteString,
            "https://team.example.com:8443/app/confirm?ticket=abc")
    }

    func testAStartPageAnywhereElseIsRefused() throws {
        let team = try origin()
        let refused = [
            // Another host, and hosts that only look like this one.
            "https://evil.example/app/confirm?ticket=abc",
            "https://team.example.com.evil.example/app/confirm?ticket=abc",
            "https://evil.example/team.example.com/app/confirm",
            "https://xteam.example.com/app/confirm?ticket=abc",
            // The same host over plain HTTP.
            "http://team.example.com/app/confirm?ticket=abc",
            // Another scheme altogether.
            "jarvis://team.example.com/app/confirm?ticket=abc",
            "javascript://team.example.com/app/confirm",
            // Another page on the right host.
            "https://team.example.com/app/start?ticket=abc",
            "https://team.example.com/app/confirm/",
            "https://team.example.com/app/confirm/extra",
            "https://team.example.com/app/../app/confirm",
            "https://team.example.com/app/%63onfirm",
            "https://team.example.com//evil.example/app/confirm",
            "https://team.example.com/",
            // A name in front of the host: the real host is what follows the @.
            "https://team.example.com@evil.example/app/confirm?ticket=abc",
            "https://team.example.com:443@evil.example/app/confirm",
            "https://evil@team.example.com/app/confirm?ticket=abc",
            "https://evil:secret@team.example.com/app/confirm",
            // Another port.
            "https://team.example.com:8443/app/confirm?ticket=abc",
            // A fragment.
            "https://team.example.com/app/confirm?ticket=abc#/elsewhere",
            // Not an absolute address.
            "/app/confirm?ticket=abc",
            "//team.example.com/app/confirm",
            "team.example.com/app/confirm",
            "",
        ]
        for named in refused {
            XCTAssertNil(GoogleConfirmation.startURL(named, on: team), named)
        }
        // The canary: the list above is refused for what is wrong with each,
        // because the plain address beside them is opened.
        XCTAssertNotNil(GoogleConfirmation.startURL("https://team.example.com/app/confirm?ticket=abc", on: team))

        // On a tenant with a port of its own, the plain port is another origin.
        let ported = try origin("https://team.example.com:8443")
        XCTAssertNil(GoogleConfirmation.startURL("https://team.example.com/app/confirm?ticket=abc", on: ported))
        XCTAssertNil(GoogleConfirmation.startURL("https://team.example.com:443/app/confirm?ticket=abc", on: ported))
    }

    func testTheClientAsksForTheStartPageAndRefusesOneThatIsNotItsOwn() async throws {
        let fake = RecordingTransport()
        fake.handler = { _ in (200, #"{"start_url":"https://team.example.com/app/confirm?ticket=t1","expires_in":120}"#) }
        let client = try await signedIn(fake)

        let account = try await client.googleConfirmation(for: .accountDeletion)
        XCTAssertEqual(account.absoluteString, "https://team.example.com/app/confirm?ticket=t1")
        XCTAssertEqual(fake.requests.count, 1)
        XCTAssertEqual(fake.requests[0].httpMethod, "POST")
        XCTAssertEqual(fake.requests[0].url?.absoluteString, "https://team.example.com/api/account/confirm/google")
        XCTAssertEqual(fake.requests[0].value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")
        XCTAssertEqual(fake.body(0) as? [String: String], ["purpose": "account-deletion"])

        _ = try await client.googleConfirmation(for: .teamDeletion)
        XCTAssertEqual(fake.body(1) as? [String: String], ["purpose": "team-deletion"])

        // A page that is not this tenant's is refused in words, and the
        // phone stays signed in.
        for foreign in [
            "https://evil.example/app/confirm?ticket=t1",
            "http://team.example.com/app/confirm?ticket=t1",
            "https://team.example.com@evil.example/app/confirm?ticket=t1",
            "https://team.example.com/app/start?ticket=t1",
        ] {
            fake.handler = { _ in (200, #"{"start_url":"\#(foreign)","expires_in":120}"#) }
            do {
                _ = try await client.googleConfirmation(for: .accountDeletion)
                XCTFail("expected a refusal for \(foreign)")
            } catch let error as JarvisError {
                XCTAssertEqual(error.serverMessage, ConfirmWording.notThisJarvis, foreign)
                XCTAssertFalse(error.isUnauthorized)
            }
        }
        XCTAssertTrue(client.hasSession)
        XCTAssertEqual(
            ConfirmWording.notThisJarvis,
            "This server sent a confirmation page that is not its own. Nothing was opened and nothing was changed.")
    }

    func testTheServersRefusalToStartAConfirmationIsShownInItsWords() async throws {
        let fake = RecordingTransport()
        let client = try await signedIn(fake)
        let refusals: [(Int, String)] = [
            (404, "Google sign-in is not set up on this Jarvis."),
            (409, "This account has no Google account linked to confirm with."),
            (403, "Only the account owner can do that."),
            (422, "purpose must be account-deletion or team-deletion."),
            (429, "Too many tries. Wait a few minutes."),
        ]
        for (status, sentence) in refusals {
            fake.handler = { _ in (status, #"{"detail":"\#(sentence)"}"#) }
            do {
                _ = try await client.googleConfirmation(for: .teamDeletion)
                XCTFail("expected \(status)")
            } catch let error as JarvisError {
                XCTAssertEqual(error.serverMessage, sentence)
            }
        }
        XCTAssertTrue(client.hasSession)
        XCTAssertEqual(fake.requests.count, refusals.count)
    }

    // MARK: What the sheet came back with

    private func read(_ callback: String, asked: ConfirmationPurpose = .accountDeletion) -> Result<GoogleProof, ConfirmationRefused> {
        GoogleConfirmation.read(callback: URL(string: callback)!, asked: asked)
    }

    private let fallback = "Google did not confirm it was you. Nothing was changed. Try again."

    func testAProofForWhatWasAskedIsAccepted() {
        XCTAssertEqual(
            read("jarvis://auth?proof=p-123_abc&purpose=account-deletion&dated=1"),
            .success(GoogleProof(proof: "p-123_abc", dated: true)))
        XCTAssertEqual(
            read("jarvis://auth?proof=p-123_abc&purpose=account-deletion&dated=0"),
            .success(GoogleProof(proof: "p-123_abc", dated: false)))
        XCTAssertEqual(
            read("jarvis://auth?proof=p-456&purpose=team-deletion&dated=1", asked: .teamDeletion),
            .success(GoogleProof(proof: "p-456", dated: true)))
        // The order the server writes them in does not matter, nor a field
        // this build does not know.
        XCTAssertEqual(
            read("jarvis://auth?dated=1&later=x&purpose=account-deletion&proof=p%2D789"),
            .success(GoogleProof(proof: "p-789", dated: true)))
        // Dated only when the server says so.
        XCTAssertEqual(
            read("jarvis://auth?proof=p&purpose=account-deletion"),
            .success(GoogleProof(proof: "p", dated: false)))
        XCTAssertEqual(
            read("jarvis://auth?proof=p&purpose=account-deletion&dated=true"),
            .success(GoogleProof(proof: "p", dated: false)))
    }

    func testAProofForAnotherPurposeIsRefused() {
        let failed = Result<GoogleProof, ConfirmationRefused>.failure(
            ConfirmationRefused(reason: "failed", message: fallback))
        XCTAssertEqual(read("jarvis://auth?proof=p&purpose=team-deletion&dated=1", asked: .accountDeletion), failed)
        XCTAssertEqual(read("jarvis://auth?proof=p&purpose=account-deletion&dated=1", asked: .teamDeletion), failed)
        XCTAssertEqual(read("jarvis://auth?proof=p&dated=1"), failed)
        XCTAssertEqual(read("jarvis://auth?proof=p&purpose=&dated=1"), failed)
        XCTAssertEqual(read("jarvis://auth?proof=p&purpose=Account-Deletion&dated=1"), failed)
        // The first of a repeated name is the one read.
        XCTAssertEqual(read("jarvis://auth?proof=p&purpose=team-deletion&purpose=account-deletion"), failed)
        // The canary: the same proof with the purpose that was asked is taken.
        XCTAssertEqual(
            read("jarvis://auth?proof=p&purpose=team-deletion&dated=1", asked: .teamDeletion),
            .success(GoogleProof(proof: "p", dated: true)))
    }

    func testARefusalCarriesTheServersSentence() {
        // The redirect is form-encoded: a blank is "+", and the rest percent-encoded.
        XCTAssertEqual(
            read("jarvis://auth?confirm_error=wrong_account&message=That+is+not+the+Google+account+linked+to+you.+Nothing+was+changed.&purpose=account-deletion"),
            .failure(ConfirmationRefused(
                reason: "wrong_account",
                message: "That is not the Google account linked to you. Nothing was changed.")))
        XCTAssertEqual(
            read("jarvis://auth?confirm_error=stale&message=That%20sign-in%20was%20too%20long%20ago%2C%20so%20it%20does%20not%20count.%201%2B1&purpose=team-deletion", asked: .teamDeletion),
            .failure(ConfirmationRefused(
                reason: "stale", message: "That sign-in was too long ago, so it does not count. 1+1")))
        for reason in ["wrong_account", "stale", "undated", "account_off", "failed", "something_newer"] {
            // No sentence, or an empty one: the app's own.
            XCTAssertEqual(
                read("jarvis://auth?confirm_error=\(reason)&purpose=account-deletion"),
                .failure(ConfirmationRefused(reason: reason, message: fallback)), reason)
            XCTAssertEqual(
                read("jarvis://auth?confirm_error=\(reason)&message=&purpose=account-deletion"),
                .failure(ConfirmationRefused(reason: reason, message: fallback)), reason)
        }
        // A refusal is a refusal whatever purpose it names, and wins over a
        // proof sent beside it.
        XCTAssertEqual(
            read("jarvis://auth?confirm_error=stale&message=Too+late.&purpose=team-deletion", asked: .accountDeletion),
            .failure(ConfirmationRefused(reason: "stale", message: "Too late.")))
        XCTAssertEqual(
            read("jarvis://auth?proof=p&purpose=account-deletion&dated=1&confirm_error=stale&message=Too+late."),
            .failure(ConfirmationRefused(reason: "stale", message: "Too late.")))
        XCTAssertEqual(ConfirmWording.googleFailed, fallback)
    }

    func testASignInCodeOrNothingAtAllConfirmsNothing() {
        let failed = Result<GoogleProof, ConfirmationRefused>.failure(
            ConfirmationRefused(reason: "failed", message: fallback))
        // What a sign-in comes back with. It signs a phone in; it is not proof.
        XCTAssertEqual(read("jarvis://auth?code=one-time-code"), failed)
        XCTAssertEqual(read("jarvis://auth?code=one-time-code&purpose=account-deletion&dated=1"), failed)
        XCTAssertEqual(read("jarvis://auth?code=one-time-code&proof=p&purpose=account-deletion&dated=1"), failed)
        // Neither a proof nor a refusal.
        XCTAssertEqual(read("jarvis://auth"), failed)
        XCTAssertEqual(read("jarvis://auth?"), failed)
        XCTAssertEqual(read("jarvis://auth?purpose=account-deletion&dated=1"), failed)
        XCTAssertEqual(read("jarvis://auth?proof=&purpose=account-deletion&dated=1"), failed)
        XCTAssertEqual(read("jarvis://auth?proof&purpose=account-deletion"), failed)
        XCTAssertEqual(read("jarvis://auth?error=access_denied"), failed)
        // Not the app's own address.
        XCTAssertEqual(read("https://team.example.com/auth?proof=p&purpose=account-deletion&dated=1"), failed)
        XCTAssertEqual(read("other://auth?proof=p&purpose=account-deletion&dated=1"), failed)
        // The canary: the same proof on the app's address is taken.
        XCTAssertEqual(
            read("jarvis://auth?proof=p&purpose=account-deletion&dated=1"),
            .success(GoogleProof(proof: "p", dated: true)))
    }

    // MARK: What is sent

    private let pendingReceipt = #"""
    {"ok":true,"deleted":false,"deactivated":true,"deletion":"pending","person_key":"dana","request_id":"adr_1","apple":null,"confirmed_with":{"by":"google","sign_in_time_checked":true},"detail":"Sign-in is turned off and a deletion request is recorded. Leads, tasks, and messages were not deleted."}
    """#

    private let teamReceipt = #"""
    {"ok":true,"action":"team-deleted","deleted_local":true,"sign_in_blocked":true,"removed":["accounts"],"still_exists":["The Gmail mailbox was not deleted or disconnected at Google."],"confirmed_with":{"by":"apple","sign_in_time_checked":true},"detail":"This team's records stored by this Jarvis were deleted, and sign-in is off."}
    """#

    func testNeitherDeletionSendsAPINHoweverItIsConfirmed() async throws {
        let proof = GoogleProof(proof: "proof-1", dated: true)
        let apple = AppleCredential(identityToken: "apple.identity.token", authorizationCode: "ignored")
        var bodies: [[String: Any]] = []

        // Each call ends the session when it works, so each has a client of its own.
        let fake = RecordingTransport()
        fake.handler = { [pendingReceipt] _ in (200, pendingReceipt) }
        var client = try await signedIn(fake)
        let byGoogle = try await client.requestAccountDeletion(google: proof)
        XCTAssertEqual(byGoogle.confirmedWith, ConfirmedWith(by: "google", signInTimeChecked: true))
        XCTAssertFalse(client.hasSession)
        XCTAssertEqual(fake.requests[0].url?.path, "/api/account/deletion-request")
        XCTAssertEqual(fake.requests[0].value(forHTTPHeaderField: "Authorization"), "Bearer ja1.first")
        XCTAssertEqual(fake.body(0) as? [String: String], [
            "confirm": "request-account-deletion", "google_proof": "proof-1",
        ])
        bodies.append(fake.body(0))

        client = try await signedIn(fake)
        _ = try await client.requestAccountDeletion(apple: apple, nonce: AppleNonce(nonce: "apple-nonce-1"))
        XCTAssertEqual(fake.requests[0].url?.path, "/api/account/deletion-request")
        XCTAssertEqual(fake.body(0) as? [String: String], [
            "confirm": "request-account-deletion",
            "apple_identity_token": "apple.identity.token", "apple_nonce": "apple-nonce-1",
        ])
        bodies.append(fake.body(0))

        fake.handler = { [teamReceipt] _ in (200, teamReceipt) }
        client = try await signedIn(fake)
        _ = try await client.deleteTeam(google: proof, phrase: "delete team", nonce: "nonce-1")
        XCTAssertEqual(fake.requests[0].url?.path, "/api/account/tenant-deletion")
        XCTAssertEqual(fake.requests[0].httpMethod, "POST")
        XCTAssertEqual(fake.requests[0].value(forHTTPHeaderField: "X-Jarvis-Confirm"), "delete-tenant")
        XCTAssertEqual(fake.body(0) as? [String: String], [
            "confirm": "delete team", "nonce": "nonce-1", "google_proof": "proof-1",
        ])
        XCTAssertFalse(client.hasSession)
        bodies.append(fake.body(0))

        client = try await signedIn(fake)
        let byApple = try await client.deleteTeam(
            apple: apple, appleNonce: AppleNonce(nonce: "apple-nonce-2"), phrase: "delete team", nonce: "nonce-2")
        XCTAssertEqual(byApple.confirmedWith, ConfirmedWith(by: "apple", signInTimeChecked: true))
        XCTAssertEqual(fake.requests[0].value(forHTTPHeaderField: "X-Jarvis-Confirm"), "delete-tenant")
        XCTAssertEqual(fake.body(0) as? [String: String], [
            "confirm": "delete team", "nonce": "nonce-2",
            "apple_identity_token": "apple.identity.token", "apple_nonce": "apple-nonce-2",
        ])
        bodies.append(fake.body(0))

        XCTAssertEqual(bodies.count, 4)
        for body in bodies {
            XCTAssertFalse(body.isEmpty)
            XCTAssertNil(body["pin"])
            XCTAssertFalse(body.keys.contains { $0.lowercased().contains("pin") }, "\(body.keys.sorted())")
            // One confirmation, never both.
            XCTAssertNotEqual(body["google_proof"] == nil, body["apple_identity_token"] == nil)
        }
    }

    func testAReceiptReadsWithOrWithoutHowItWasConfirmed() throws {
        func account(_ confirmed: String) throws -> DeletionReceipt {
            let body = #"{"ok":true,"deleted":false,"deactivated":true,"deletion":"pending","person_key":"dana","detail":"d"\#(confirmed)}"#
            return try JSONDecoder().decode(DeletionReceipt.self, from: Data(body.utf8))
        }
        func team(_ confirmed: String) throws -> TeamDeletionReceipt {
            let body = #"{"ok":true,"action":"team-deleted","deleted_local":true,"sign_in_blocked":true,"removed":[],"still_exists":[],"detail":"d"\#(confirmed)}"#
            return try JSONDecoder().decode(TeamDeletionReceipt.self, from: Data(body.utf8))
        }
        let undated = #","confirmed_with":{"by":"google","sign_in_time_checked":false}"#
        XCTAssertEqual(try account(undated).confirmedWith, ConfirmedWith(by: "google", signInTimeChecked: false))
        XCTAssertEqual(try team(undated).confirmedWith, ConfirmedWith(by: "google", signInTimeChecked: false))

        // An older server does not send it, and a shape this build does not
        // know is not a reason to misread a deletion that happened.
        for unread in ["", #","confirmed_with":null"#, #","confirmed_with":"google""#, #","confirmed_with":{"by":"google"}"#] {
            let request = try account(unread)
            XCTAssertNil(request.confirmedWith, unread)
            XCTAssertEqual(request.deletion, "pending")
            XCTAssertEqual(request.personKey, "dana")
            let deleted = try team(unread)
            XCTAssertNil(deleted.confirmedWith, unread)
            XCTAssertEqual(deleted.action, "team-deleted")
            XCTAssertTrue(deleted.deletedLocal)
        }
    }

    // MARK: What Settings offers

    func testAConfirmButtonIsShownOnlyForWhatCanConfirm() {
        let linked = AppleLink(enabled: true, linked: true, email: "dana@example.com")
        let unlinked = AppleLink(enabled: true, linked: false)
        let off = AppleLink(enabled: false, linked: false)

        XCTAssertEqual(ConfirmChoices(googleOffered: true, apple: linked).controls, ["Confirm with Google", "Confirm with Apple"])
        XCTAssertEqual(ConfirmChoices(googleOffered: true, apple: off).controls, ["Confirm with Google"])
        XCTAssertEqual(ConfirmChoices(googleOffered: false, apple: linked).controls, ["Confirm with Apple"])
        XCTAssertEqual(ConfirmChoices(googleOffered: false, apple: off).controls, [])
        // Apple is offered where the tenant has it, linked yet or not: the
        // server says in its own words when the account is not the linked one.
        XCTAssertEqual(ConfirmChoices(googleOffered: false, apple: unlinked).controls, ["Confirm with Apple"])
        XCTAssertEqual(ConfirmChoices(googleOffered: false, apple: AppleLink()).controls, [])
    }

    func testTheConfirmWordsSayWhatHappensAndNameNoPIN() {
        XCTAssertEqual(
            ConfirmWording.explanation(.accountDeletion),
            "You sign in again to confirm it is you. Nothing is changed until you do. Once you have, your sign-in is turned off.")
        XCTAssertEqual(
            ConfirmWording.explanation(.selfDeletion),
            "You sign in again to confirm it is you. Nothing is changed until you do. Once you have, your account is deleted and the messages you wrote are deleted. The team’s leads, tasks, and other people’s messages stay.")
        XCTAssertEqual(
            ConfirmWording.explanation(.teamDeletion),
            "You sign in again to confirm it is you. Nothing is changed until you do. Once you have, the team is deleted.")
        XCTAssertEqual(
            ConfirmWording.none,
            "This server has no Google or Apple sign-in to confirm with, so this is not available.")
        let shown = [
            ConfirmWording.google, ConfirmWording.apple, ConfirmWording.none, ConfirmWording.googleFailed,
            ConfirmWording.notThisJarvis,
            ConfirmWording.explanation(.accountDeletion), ConfirmWording.explanation(.selfDeletion),
            ConfirmWording.explanation(.teamDeletion),
        ]
        for words in shown {
            XCTAssertFalse(words.lowercased().contains("pin"), words)
            XCTAssertFalse(words.lowercased().contains("password"), words)
        }
    }

    // MARK: The previews answer the same calls

    func testThePreviewAnswersBothDeletionsThroughTheClient() async throws {
        let proof = GoogleProof(proof: "preview-proof", dated: true)
        let apple = AppleCredential(identityToken: "preview.apple.token", authorizationCode: nil)

        // The start page is on the preview's own address, so the client takes it.
        let owner = PreviewTransport.client(.owner)
        let start = try await owner.googleConfirmation(for: .teamDeletion)
        XCTAssertEqual(start.absoluteString, "https://jarvis.example/app/confirm?ticket=preview-ticket")

        let impact = try await owner.teamDeletionChallenge()
        XCTAssertEqual(impact.phrase, PreviewTransport.teamPhrase)
        XCTAssertEqual(impact.nonce, PreviewTransport.teamNonce)
        XCTAssertFalse(impact.removes.isEmpty)
        XCTAssertFalse(impact.notRemoved.isEmpty)

        // The wrong phrase, and a nonce that is not the one handed out, are refused.
        func refused(_ status: Int, _ call: () async throws -> Void) async {
            do {
                try await call()
                XCTFail("expected \(status)")
            } catch JarvisError.http(let got, _) {
                XCTAssertEqual(got, status)
            } catch {
                XCTFail("\(error)")
            }
        }
        await refused(422) { _ = try await owner.deleteTeam(google: proof, phrase: "delete", nonce: PreviewTransport.teamNonce) }
        await refused(409) { _ = try await owner.deleteTeam(google: proof, phrase: PreviewTransport.teamPhrase, nonce: "another") }
        await refused(422) {
            _ = try await owner.deleteTeam(google: GoogleProof(proof: "", dated: false), phrase: PreviewTransport.teamPhrase, nonce: PreviewTransport.teamNonce)
        }

        let gone = try await owner.deleteTeam(google: proof, phrase: PreviewTransport.teamPhrase, nonce: PreviewTransport.teamNonce)
        XCTAssertEqual(gone.action, "team-deleted")
        XCTAssertFalse(gone.stillExists.isEmpty)
        XCTAssertEqual(gone.confirmedWith?.by, "google")

        let byApple = try await PreviewTransport.client(.owner).deleteTeam(
            apple: apple, appleNonce: AppleNonce(nonce: "n"), phrase: PreviewTransport.teamPhrase, nonce: PreviewTransport.teamNonce)
        XCTAssertEqual(byApple.confirmedWith?.by, "apple")

        // Closing a sign-in is for anyone; deleting the team is the owner's.
        let member = PreviewTransport.client(.member)
        let memberStart = try await member.googleConfirmation(for: .accountDeletion)
        XCTAssertEqual(memberStart.path, GoogleConfirmation.path)
        let closed = try await member.requestAccountDeletion(google: proof)
        XCTAssertEqual(closed.deletion, "pending")
        XCTAssertEqual(closed.personKey, PreviewTransport.session(.member)?.personKey)
        XCTAssertEqual(closed.confirmedWith?.by, "google")
        let closedByApple = try await PreviewTransport.client(.owner).requestAccountDeletion(apple: apple, nonce: AppleNonce(nonce: "n"))
        XCTAssertEqual(closedByApple.personKey, PreviewTransport.session(.owner)?.personKey)
        XCTAssertEqual(closedByApple.confirmedWith?.by, "apple")

        let other = PreviewTransport.client(.member)
        await refused(403) { _ = try await other.googleConfirmation(for: .teamDeletion) }
        await refused(403) { _ = try await other.teamDeletionChallenge() }
        await refused(403) {
            _ = try await other.deleteTeam(google: proof, phrase: PreviewTransport.teamPhrase, nonce: PreviewTransport.teamNonce)
        }

        let memberDelete = PreviewTransport.client(.member)
        let selfImpact = try await memberDelete.selfDeletionChallenge()
        XCTAssertEqual(selfImpact.phrase, PreviewTransport.selfPhrase)
        XCTAssertEqual(selfImpact.nonce, PreviewTransport.selfNonce)
        XCTAssertFalse(selfImpact.removes.isEmpty)
        await refused(422) {
            _ = try await memberDelete.deleteOwnAccount(google: proof, phrase: "please", nonce: PreviewTransport.selfNonce)
        }
        let erased = try await memberDelete.deleteOwnAccount(
            google: proof, phrase: PreviewTransport.selfPhrase, nonce: PreviewTransport.selfNonce)
        XCTAssertEqual(erased.action, "account-deleted")
        XCTAssertTrue(erased.deleted)
        XCTAssertFalse(erased.stillExists.isEmpty)
        XCTAssertFalse(memberDelete.hasSession)

        let ownerSelf = PreviewTransport.client(.owner)
        await refused(403) { _ = try await ownerSelf.selfDeletionChallenge() }
        await refused(403) {
            _ = try await ownerSelf.deleteOwnAccount(
                google: proof, phrase: PreviewTransport.selfPhrase, nonce: PreviewTransport.selfNonce)
        }

        let signedOut = PreviewTransport.client(.signedOut)
        await refused(401) { _ = try await signedOut.googleConfirmation(for: .accountDeletion) }
        await refused(401) { _ = try await signedOut.requestAccountDeletion(google: proof) }
    }
}
