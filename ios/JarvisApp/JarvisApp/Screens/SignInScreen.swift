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

    /// Apple is on from the first frame. A slow or failed methods call must
    /// not leave a blank screen, and App Review expects Apple beside Google.
    @State private var methods = AuthMethods(passphrase: false, google: true, apple: true)
    @State private var busy = false
    @State private var error: String?

    private var choices: SignInChoices { SignInChoices(methods) }

    var body: some View {
        column
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(WarmEditorial.canvas.ignoresSafeArea())
            .task { await load() }
    }

    @ViewBuilder
    private var column: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 0)
            VStack(spacing: 12) {
                WarmMark(size: 18)
                    .padding(.bottom, 4)
                    .accessibilityLabel("Yamin")
                Text("Yamin")
                    .jmText(.wordmark)
                    .foregroundStyle(WarmEditorial.ink)
                    .accessibilityAddTraits(.isHeader)
                Text("The AI admin for your real-estate team. It drafts, you approve.")
                    .font(WarmEditorial.sans(13.5))
                    .foregroundStyle(WarmEditorial.taupe)
                    .multilineTextAlignment(.center)
                    .lineSpacing(3)
                    .frame(maxWidth: 276)
            }
            Spacer(minLength: 0)
            VStack(spacing: 12) {
                if choices.apple {
                    AppleSignInButton(light: true) {
                        Task { await apple() }
                    }
                    .disabled(busy)
                    .frame(height: 52)
                }
                if choices.google {
                    JMButton("Continue with Google", wide: true, cfSignIn: true) {
                        Task { await google() }
                    }
                    .disabled(busy)
                }
                if choices.google {
                    Text("You'll choose which Google account to use.")
                        .font(WarmEditorial.sans(11.5))
                        .foregroundStyle(WarmEditorial.taupe)
                        .multilineTextAlignment(.center)
                        .padding(.top, 2)
                }
                if let error {
                    ErrorLine(error)
                }
            }
            .padding(.bottom, 28)
            HStack(spacing: 8) {
                link("Use a different address") {
                    Task { await model.forgetOrigin() }
                }
                Text("·")
                    .font(WarmEditorial.sans(12))
                    .foregroundStyle(WarmEditorial.taupeLight)
                link("Privacy policy") {
                    Platform.open(AppLinks.privacyPolicy)
                }
            }
            .padding(.bottom, 6)
        }
        .padding(.horizontal, 28)
        .padding(.bottom, 34)
    }

    private func link(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(WarmEditorial.sans(12))
                .underline(true, color: WarmEditorial.taupe.opacity(0.45))
                .foregroundStyle(WarmEditorial.taupe)
                .padding(.horizontal, 4)
                .frame(minHeight: 44)
        }
        .buttonStyle(JMPlainStyle())
    }

    private func load() async {
        #if DEBUG
        if let stub = model.client.previewAuthMethods() {
            methods = stub.showingApple()
            applyStatus()
            return
        }
        #endif
        if let fetched = await Self.within(seconds: 2, { await model.client.authMethods() }) {
            methods = fetched.showingApple()
        }
        applyStatus()
    }

    private func applyStatus() {
        if let status = model.status {
            error = status
            model.status = nil
        }
    }

    /// The methods call, or nil when it has not answered in time. The column
    /// is already on screen; a timeout leaves the Apple button up.
    private static func within(seconds: Double, _ work: @escaping () async -> AuthMethods) async -> AuthMethods? {
        await withTaskGroup(of: AuthMethods?.self) { group in
            group.addTask { await work() }
            group.addTask {
                try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
                return nil
            }
            let first = await group.next() ?? nil
            group.cancelAll()
            return first
        }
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
