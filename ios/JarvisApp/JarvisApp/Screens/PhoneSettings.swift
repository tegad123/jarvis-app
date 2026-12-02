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
        if model.role == "owner" {
            OwnerAccountSection()
            TeamDeletionSection(confirm: confirm)
        } else if model.role == "member" || model.role == "admin" {
            SelfDeletionSection(confirm: confirm)
        }
        SettingsSection(
            title: "This phone",
            description: "The Yamin this phone talks to. Using a different address signs you out here.",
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
            title: "Ask Yamin on this phone",
            description: AIDisclosure.text,
            status: StatusCopy(tone: allowed ? .done : .neutral, label: allowed ? "Allowed" : "Not allowed"),
            actions: {
                JMButton(allowed ? "Stop allowing" : "Allow", kind: allowed ? .secondary : .primary) {
                    model.consent = !allowed
                }
            })
    }
}

/// Shown to an owner instead of deleting only their account. The team
/// deletion below is how their account goes. Transferring ownership is not
/// a control in the app.
private struct OwnerAccountSection: View {
    var body: some View {
        SettingsSection(
            title: "Your account",
            description: "You own this team, so this phone will not delete only your account. Delete the team below, which removes your account with it. To leave without closing the team, ownership has to move to someone else first. That transfer is not in the app: whoever runs the host promotes another owner. After you are no longer an owner, delete your account from this screen.")
    }
}

/// Permanently deletes the signed-in person's own account and personal data.
/// A member or an admin. The server re-checks who is asking: the typed
/// phrase, then a sign-in done at that moment.
private struct SelfDeletionSection: View {
    @EnvironmentObject private var model: AppModel
    var confirm: ConfirmChoices

    @State private var impact: SelfDeletionImpact?
    @State private var typed = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        SettingsSection(
            title: "Delete your account",
            description: "This permanently deletes your sign-in, the personal data this team stores for you, and the messages you wrote. Leads, tasks, and other people’s messages stay with the team. It does not delete the team.",
            error: error,
            content: {
                if let impact {
                    deletionLines(impact.removes, color: .jmFg)
                    deletionLines(impact.notRemoved, color: .jmFgSecondary)
                    Text("Type \(impact.phrase) to confirm. There is no one-tap delete.")
                        .jmText(.bodySm)
                        .foregroundStyle(Color.jmFgSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                    JMField(impact.phrase, text: $typed)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .accessibilityLabel("Confirmation phrase")
                    ConfirmButtons(
                        choices: confirm, purpose: .selfDeletion,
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

    private func load() async {
        do {
            impact = try await model.client.selfDeletionChallenge()
        } catch {
            self.error = model.words(for: error, fallback: "Could not load account deletion.")
        }
    }

    /// The fresh sign-in first, then the deletion with what it came back
    /// with. Closing the sheet stops here and says nothing.
    private func delete(_ impact: SelfDeletionImpact, with way: ConfirmWay) async {
        if busy { return }
        busy = true
        error = nil
        defer { busy = false }
        let phrase = typed
        let nonce = impact.nonce ?? ""
        do {
            guard let fresh = try await model.freshSignIn(with: way, for: .selfDeletion) else { return }
            let receipt: SelfDeletionReceipt
            switch fresh {
            case .google(let proof):
                receipt = try await model.client.deleteOwnAccount(google: proof, phrase: phrase, nonce: nonce)
            case .apple(let credential, let appleNonce):
                receipt = try await model.client.deleteOwnAccount(
                    apple: credential, appleNonce: appleNonce, phrase: phrase, nonce: nonce)
            }
            model.status = accountDeleted(receipt)
            await model.signOut()
        } catch let failed as FreshSignInFailed {
            error = failed.message
        } catch let known as JarvisError {
            let said = known.serverMessage ?? "That request did not go through. Nothing here was treated as deleted."
            self.impact = nil
            await load()
            error = said
        } catch {
            self.error = "That request did not go through. Nothing here was treated as deleted."
        }
    }
}

/// The server's sentence, plus what is left when Apple was not told.
private func accountDeleted(_ receipt: SelfDeletionReceipt) -> String {
    let base = ([receipt.detail] + receipt.stillExists).joined(separator: " ")
    guard let apple = receipt.apple, apple.unlinked, !apple.revokedAtApple else { return base }
    return base + " Apple was not told. " + AppleWording.removeOnPhone
}

@ViewBuilder
private func deletionLines(_ items: [String], color: Color) -> some View {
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
            description: "This permanently deletes this team’s records stored in Yamin: every member’s sign-in, leads, tasks, chats, and messages. It is not the same as deleting only your own account.",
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
