import SwiftUI
import JarvisKit

/// The parts of Settings that exist only on the phone. The web has no twin
/// for these: the App Store asks for the AI notice, for Sign in with Apple
/// and for a way to close an account from inside the app, and only a phone
/// has to remember which Jarvis it talks to. They use the same cards as the
/// rest of Settings.
struct PhoneSettings: View {
    @EnvironmentObject private var model: AppModel

    @State private var apple = AppleLink()

    var body: some View {
        AskConsentSection()
        AppleLinkSection(link: $apple)
        SignInClosureSection(appleLinked: apple.enabled && apple.linked)
        if model.role == "owner" {
            TeamDeletionSection()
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

/// A PIN as the server issues it: letters and digits in three groups, typed
/// on the full keyboard and grouped as on the sign-in screen.
private struct PinEntry: View {
    var placeholder: String
    @Binding var pin: String

    var body: some View {
        JMField(placeholder, text: $pin, secure: true)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .textContentType(.password)
            .onChange(of: pin) { _, typed in
                let formatted = PinFormat.format(typed)
                if formatted != typed { pin = formatted }
            }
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
/// server re-checks who is asking: their PIN, or, for someone whose Apple
/// Account is linked, a fresh Apple sign-in.
private struct SignInClosureSection: View {
    @EnvironmentObject private var model: AppModel
    var appleLinked: Bool

    @State private var pin = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        SettingsSection(
            title: "Your sign-in",
            description: "This turns off your sign-in and records a deletion request. It does not delete leads, tasks, or messages, and it does not delete the team. The only owner cannot do this to themselves.",
            error: error,
            content: {
                PinEntry(placeholder: "Your PIN", pin: $pin)
                JMButton(busy ? "Turning off…" : "Turn off my sign-in") { Task { await close() } }
                    .disabled(!PinFormat.isComplete(pin) || busy)
                if appleLinked {
                    Text("No PIN? Confirm with the Apple Account you sign in with.")
                        .jmText(.bodySm)
                        .foregroundStyle(Color.jmFgSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                    JMButton("Confirm with Apple and turn off") { Task { await closeWithApple() } }
                        .disabled(busy)
                }
            })
    }

    private func close() async {
        busy = true
        error = nil
        defer {
            busy = false
            pin = ""
        }
        do {
            finish(try await model.client.requestAccountDeletion(pin: pin))
            await model.signOut()
        } catch let known as JarvisError {
            // A wrong PIN is a 401 here; it must not read as a signed-out session.
            error = known.serverMessage ?? "That request did not go through."
        } catch {
            self.error = "That request did not go through."
        }
    }

    private func closeWithApple() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            guard let (credential, nonce) = try await model.appleProof() else { return }
            finish(try await model.client.requestAccountDeletion(apple: credential, nonce: nonce))
            await model.signOut()
        } catch let known as JarvisError {
            error = known.serverMessage ?? "That request did not go through."
        } catch is AppleSignInFailed {
            error = AppModel.appleFailed
        } catch {
            self.error = "That request did not go through."
        }
    }

    /// What the sign-in screen says next. When the server could not tell
    /// Apple, the person is told how to remove Jarvis there themselves.
    private func finish(_ receipt: DeletionReceipt) {
        model.status = AppleWording.closed(receipt)
    }
}

/// Deletes the whole team. Owner only; the server asks for the PIN, a typed
/// phrase and a one-time nonce, and refuses anyone else.
private struct TeamDeletionSection: View {
    @EnvironmentObject private var model: AppModel

    @State private var impact: TeamDeletionImpact?
    @State private var typed = ""
    @State private var pin = ""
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
                    PinEntry(placeholder: "Owner PIN", pin: $pin)
                    JMButton(busy ? "Deleting…" : "Delete this team") { Task { await delete(impact) } }
                        .disabled(busy || (impact.nonce ?? "").isEmpty || !PinFormat.isComplete(pin) || typed != impact.phrase)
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

    private func delete(_ impact: TeamDeletionImpact) async {
        busy = true
        error = nil
        defer {
            busy = false
            pin = ""
        }
        do {
            let receipt = try await model.client.deleteTeam(pin: pin, phrase: typed, nonce: impact.nonce ?? "")
            model.status = ([receipt.detail] + receipt.stillExists).joined(separator: " ")
            await model.signOut()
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
