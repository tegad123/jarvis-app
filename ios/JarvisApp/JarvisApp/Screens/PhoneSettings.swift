import SwiftUI
import JarvisKit

/// The parts of Settings that exist only on the phone. The web has no twin
/// for these: the App Store asks for the AI notice, for Sign in with Apple
/// and for a way to close an account from inside the app, and only a phone
/// has to remember which Jarvis it talks to. They use the same cards as the
/// rest of Settings.
struct PhoneSettings: View {
    @EnvironmentObject private var model: AppModel
    /// Whether this Jarvis signs people in with Google (GET /api/auth/methods).
    var googleOffered: Bool

    @State private var apple = AppleLink()

    /// What a deletion can be confirmed with here: Google when the tenant
    /// has it, Apple when the tenant has it.
    private var confirm: ConfirmChoices { ConfirmChoices(googleOffered: googleOffered, apple: apple) }

    var body: some View {
        AskConsentSection()
        AppleLinkSection(link: $apple)
        SignInClosureSection(confirm: confirm)
        if model.role == "owner" {
            TeamDeletionSection(confirm: confirm)
        }
        SettingsSection(
            title: "This phone",
            description: "The Jarvis this phone talks to. Using a different address signs you out here.",
            rows: [SettingsRow(id: "address", title: model.client.origin?.host ?? model.originText)],
            actions: {
                JMButton("Use a different address") {
                    Task { await model.forgetOrigin() }
                }
                JMButton("Privacy policy", kind: .ghost) {
                    Platform.open(AppLinks.privacyPolicy)
                }
            })
    }
}

/// The buttons that confirm a deletion: a sign-in done again, now, with
/// Google or with Apple, whichever this Jarvis has. Under them, what a tap
/// does. With neither there is no button, and the line says why.
private struct ConfirmButtons: View {
    var choices: ConfirmChoices
    var purpose: ConfirmationPurpose
    var disabled: Bool
    var onTap: (ConfirmWay) -> Void

    var body: some View {
        if choices.google {
            JMButton(ConfirmWording.google) { onTap(.google) }
                .disabled(disabled)
        }
        if choices.apple {
            JMButton(ConfirmWording.apple) { onTap(.apple) }
                .disabled(disabled)
        }
        Text(choices.controls.isEmpty ? ConfirmWording.none : ConfirmWording.explanation(purpose))
            .jmText(.bodySm)
            .foregroundStyle(Color.jmFgSecondary)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// Sign in with Apple for the signed-in person: link this Apple Account, or
/// unlink it. Shown only where the server has Apple sign-in turned on.
private struct AppleLinkSection: View {
    @EnvironmentObject private var model: AppModel
    @Binding var link: AppleLink

    @State private var busy = false
    @State private var confirm = false
    @State private var error: String?
    @State private var note: String?

    var body: some View {
        // A view even while empty, so the load below runs (see CardSlot).
        CardSlot {
            if link.enabled && model.role != "operator" {
                SettingsSection(
                    title: "Sign in with Apple",
                    description: note ?? AppleWording.description(linked: link.linked),
                    status: StatusCopy(tone: link.linked ? .done : .neutral, label: link.linked ? "Linked" : "Not linked"),
                    rows: link.linked ? [SettingsRow(id: "apple", title: AppleWording.account(link.email))] : [],
                    error: error,
                    showsContent: !link.linked,
                    showsActions: link.linked,
                    content: {
                        AppleSignInButton(light: model.light) {
                            Task { await connect() }
                        }
                        .disabled(busy)
                    },
                    actions: {
                        JMButton(confirm ? "Confirm unlink" : "Unlink") {
                            Task { await unlink() }
                        }
                        .disabled(busy)
                        if confirm {
                            JMButton("Cancel", kind: .ghost) { confirm = false }
                        }
                    })
            }
        }
        .task { await load() }
    }

    private func load() async {
        // A server without Apple sign-in answers 404: no card, and no error.
        if let next = try? await model.client.appleLink() { link = next }
    }

    private func connect() async {
        if busy { return }
        busy = true
        error = nil
        note = nil
        defer { busy = false }
        do {
            guard let (credential, nonce) = try await model.appleProof() else { return }
            link = try await model.client.linkApple(credential, nonce: nonce)
        } catch is AppleSignInFailed {
            error = AppModel.appleFailed
        } catch {
            self.error = model.words(for: error, fallback: "Could not link Apple.")
        }
    }

    private func unlink() async {
        if !confirm {
            confirm = true
            return
        }
        busy = true
        confirm = false
        error = nil
        defer { busy = false }
        do {
            let result = try await model.client.unlinkApple()
            link.linked = false
            link.email = nil
            // When Apple could not be told, the server says how to finish.
            note = result.revokedAtApple ? nil : result.detail
        } catch {
            self.error = model.words(for: error, fallback: "Could not unlink Apple.")
        }
    }
}

/// Whether Ask messages typed on this phone may go to the model.
private struct AskConsentSection: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        let allowed = model.consent
        SettingsSection(
            title: "Ask Jarvis on this phone",
            description: AIDisclosure.text,
            status: StatusCopy(tone: allowed ? .done : .neutral, label: allowed ? "Allowed" : "Not allowed"),
            actions: {
                JMButton(allowed ? "Stop allowing" : "Allow", kind: allowed ? .secondary : .primary) {
                    model.consent = !allowed
                }
            })
    }
}

/// Turns off the caller's own sign-in and records a deletion request. The
/// server re-checks who is asking: a sign-in done at that moment, with
/// Google or with the Apple Account linked to them.
private struct SignInClosureSection: View {
    @EnvironmentObject private var model: AppModel
    var confirm: ConfirmChoices

    @State private var busy = false
    @State private var error: String?

    var body: some View {
        SettingsSection(
            title: "Your sign-in",
            description: "This turns off your sign-in and records a deletion request. It does not delete leads, tasks, or messages, and it does not delete the team. The only owner cannot do this to themselves.",
            error: error,
            content: {
                ConfirmButtons(choices: confirm, purpose: .accountDeletion, disabled: busy) { way in
                    Task { await close(with: way) }
                }
            })
    }

    /// The fresh sign-in first, then the request with what it came back
    /// with. Closing the sheet stops here and says nothing.
    private func close(with way: ConfirmWay) async {
        if busy { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            guard let fresh = try await model.freshSignIn(with: way, for: .accountDeletion) else { return }
            let receipt: DeletionReceipt
            switch fresh {
            case .google(let proof):
                receipt = try await model.client.requestAccountDeletion(google: proof)
            case .apple(let credential, let nonce):
                receipt = try await model.client.requestAccountDeletion(apple: credential, nonce: nonce)
            }
            // What the sign-in screen says next. When the server could not
            // tell Apple, the person is told how to remove Jarvis there
            // themselves.
            model.status = AppleWording.closed(receipt)
            await model.signOut()
        } catch let failed as FreshSignInFailed {
            error = failed.message
        } catch let known as JarvisError {
            // A confirmation the server turns away is a 401 here; it must
            // not read as a signed-out session.
            error = known.serverMessage ?? "That request did not go through."
        } catch {
            self.error = "That request did not go through."
        }
    }
}

/// Deletes the whole team. Owner only; the server asks for a sign-in by the
/// owner done at that moment, a typed phrase and a one-time nonce, and
/// refuses anyone else.
private struct TeamDeletionSection: View {
    @EnvironmentObject private var model: AppModel
    var confirm: ConfirmChoices

    @State private var impact: TeamDeletionImpact?
    @State private var typed = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        SettingsSection(
            title: "Delete this team",
            description: "This permanently deletes this team’s records stored in Jarvis: every member’s sign-in, leads, tasks, chats, and messages. It is not the same as turning off your own sign-in.",
            error: error,
            content: {
                if let impact {
                    lines(impact.removes, color: .jmFg)
                    lines(impact.notRemoved, color: .jmFgSecondary)
                    Text("Type \(impact.phrase) to confirm. There is no one-tap delete.")
                        .jmText(.bodySm)
                        .foregroundStyle(Color.jmFgSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                    JMField(impact.phrase, text: $typed)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .accessibilityLabel("Confirmation phrase")
                    ConfirmButtons(
                        choices: confirm, purpose: .teamDeletion,
                        disabled: busy || (impact.nonce ?? "").isEmpty || typed != impact.phrase
                    ) { way in
                        Task { await delete(impact, with: way) }
                    }
                } else if error == nil {
                    LoadingLine()
                }
            })
        .task { await load() }
    }

    @ViewBuilder
    private func lines(_ items: [String], color: Color) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: JM.Space.s1) {
                ForEach(items.numbered) { item in
                    Text(item.value)
                        .jmText(.bodySm)
                        .foregroundStyle(color)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func load() async {
        do {
            impact = try await model.client.teamDeletionChallenge()
        } catch {
            self.error = model.words(for: error, fallback: "Could not load team deletion.")
        }
    }

    /// The fresh sign-in first, then the deletion with what it came back
    /// with. Closing the sheet stops here and says nothing.
    private func delete(_ impact: TeamDeletionImpact, with way: ConfirmWay) async {
        if busy { return }
        busy = true
        error = nil
        defer { busy = false }
        let phrase = typed
        let nonce = impact.nonce ?? ""
        do {
            guard let fresh = try await model.freshSignIn(with: way, for: .teamDeletion) else { return }
            let receipt: TeamDeletionReceipt
            switch fresh {
            case .google(let proof):
                receipt = try await model.client.deleteTeam(google: proof, phrase: phrase, nonce: nonce)
            case .apple(let credential, let appleNonce):
                receipt = try await model.client.deleteTeam(
                    apple: credential, appleNonce: appleNonce, phrase: phrase, nonce: nonce)
            }
            model.status = ([receipt.detail] + receipt.stillExists).joined(separator: " ")
            await model.signOut()
        } catch let failed as FreshSignInFailed {
            error = failed.message
        } catch let known as JarvisError {
            // The nonce works once: a refusal needs a fresh one.
            let said = known.serverMessage ?? "That request did not go through. Nothing here was treated as deleted."
            self.impact = nil
            await load()
            error = said
        } catch {
            self.error = "That request did not go through. Nothing here was treated as deleted."
        }
    }
}
