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
        VStack(spacing: 0) {
            Spacer(minLength: 0)
            VStack(spacing: 18) {
                CFIcon(name: .sparkle, size: 56)
                    .foregroundStyle(Color.cfFg)
                    .accessibilityLabel("Yamin")
                Text("Yamin")
                    .font(CFType.font(40, .semibold))
                    .tracking(-1.2)
                    .foregroundStyle(Color.cfFg)
                    .accessibilityAddTraits(.isHeader)
                Text("The AI admin for your real-estate team. It drafts, you approve.")
                    .font(CFType.font(17, .regular))
                    .foregroundStyle(Color.cfF2)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 280)
            }
            Spacer(minLength: 0)
            VStack(spacing: 10) {
                if choices.apple {
                    AppleSignInButton(light: model.light) {
                        Task { await apple() }
                    }
                    .disabled(busy)
                    .frame(height: 52)
                }
                if choices.google {
                    JMButton("Continue with Google", kind: .primary, wide: true, tall: true) {
                        Task { await google() }
                    }
                    .disabled(busy)
                }
                if choices.google {
                    Text("You'll choose which Google account to use.")
                        .font(CFType.font(13, .regular))
                        .foregroundStyle(Color.cfF2)
                        .multilineTextAlignment(.center)
                        .padding(.top, 6)
                }
                if let error {
                    ErrorLine(error)
                }
                HStack(spacing: 4) {
                    link("Use a different address") {
                        Task { await model.forgetOrigin() }
                    }
                    Text("·").font(CFType.font(13, .regular)).foregroundStyle(Color.cfF2)
                    link("Privacy policy") {
                        Platform.open(AppLinks.privacyPolicy)
                    }
                }
            }
        }
        .padding(.top, 54)
        .padding(.horizontal, 24)
        .padding(.bottom, 34)
    }

    private func link(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(CFType.font(13, .regular))
                .underline()
                .foregroundStyle(Color.cfF2)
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
