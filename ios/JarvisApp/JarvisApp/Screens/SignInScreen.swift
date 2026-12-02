import SwiftUI
import JarvisKit

/// Sign-in, as jm/SignIn/SignIn.tsx and screens/Login.tsx draw it: the
/// name, one line under it, and a button for each way in.
///
/// Three things differ from the web. "Continue with Apple" is here, under
/// Google, when the server offers it: the App Store asks for it beside any
/// other sign-in service. Each button shows only when this Jarvis offers
/// that way in (GET /api/auth/methods), so nobody taps into a dead end;
/// when it offers the phone neither, the line says so and there is no
/// button. And the web's "Operator access" link is not here: the server
/// never signs a phone in on the operator passphrase (app/devices.py). In
/// its place are the way back to the address screen and the privacy policy.
struct SignInScreen: View {
    @EnvironmentObject private var model: AppModel

    @State private var methods = AuthMethods()
    /// False until the server has said what it offers, so a button it does
    /// not offer is never drawn first and then taken away.
    @State private var loaded = false
    @State private var busy = false
    @State private var error: String?

    private var choices: SignInChoices { SignInChoices(methods) }

    var body: some View {
        ScrollView {
            if loaded {
                column
                    .frame(maxWidth: JM.Size.signIn)
                    .padding(.horizontal, JM.Space.s4)
                    .padding(.vertical, JM.Space.s12)
                    .frame(maxWidth: .infinity)
            }
        }
        .scrollBounceBehavior(.basedOnSize)
        .background(Color.jmBg.ignoresSafeArea())
        .task { await load() }
    }

    @ViewBuilder
    private var column: some View {
        VStack(spacing: JM.Space.s3) {
            VStack(spacing: JM.Space.s2) {
                Text("Jarvis")
                    .jmText(.display)
                    .foregroundStyle(Color.jmFg)
                    .accessibilityAddTraits(.isHeader)
                Text(SignInWording.subtitle(methods))
                    .jmText(.bodySm)
                    .foregroundStyle(Color.jmFgSecondary)
                    .multilineTextAlignment(.center)
            }
            .padding(.bottom, JM.Space.s5)

            if choices.google {
                JMButton("Continue with Google", kind: .primary, wide: true, tall: true) {
                    Task { await google() }
                }
                .disabled(busy)
            }

            if choices.apple {
                AppleSignInButton(light: model.light) {
                    Task { await apple() }
                }
                .disabled(busy)
            }

            if let error {
                ErrorLine(error)
            }

            link("Use a different address") {
                Task { await model.forgetOrigin() }
            }
            .padding(.top, JM.Space.s4)

            link("Privacy policy") {
                Platform.open(AppLinks.privacyPolicy)
            }
        }
    }

    private func link(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .jmText(.caption)
                .foregroundStyle(Color.jmFgSecondary)
                .padding(.horizontal, JM.Space.s1)
                .padding(.vertical, 2)
        }
        .buttonStyle(JMPlainStyle())
    }

    private func load() async {
        methods = await model.client.authMethods()
        if let status = model.status {
            error = status
            model.status = nil
        }
        loaded = true
    }

    private func google() async {
        if busy { return }
        error = nil
        busy = true
        defer { busy = false }
        if let problem = await model.signInWithGoogle() {
            error = problem
        }
    }

    private func apple() async {
        if busy { return }
        error = nil
        busy = true
        defer { busy = false }
        if let problem = await model.signInWithApple() {
            error = problem
        }
    }
}
