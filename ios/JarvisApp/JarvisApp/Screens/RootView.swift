import SwiftUI
import JarvisKit

/// Which state the app is in: no address yet, checking a kept session,
/// signed out, or in.
struct RootView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        ZStack {
            Color.jmBg.ignoresSafeArea()
            if !model.hasOrigin {
                ConnectScreen()
            } else if model.session != nil {
                ShellView()
            } else if model.checking {
                // App.tsx's `checking`: the background and nothing else.
                Color.clear.accessibilityLabel("Loading")
            } else {
                SignInScreen()
            }
        }
        .preferredColorScheme(.light)
        .tint(Color.jmAccent)
        .task {
            await model.resume()
            model.lookForSharedItem()
        }
        .onOpenURL { url in
            // Sign-in still comes back through the system sheet to jarvis://auth.
            // yamin://share only means a Share Extension payload may be waiting.
            if ShareWording.isShareURL(url) { model.lookForSharedItem() }
        }
        .onChange(of: scenePhase) { _, phase in
            // Recorded so a sign-in sheet that ends here can be told from a
            // Cancel tap. It must not cancel the sheet: the person may be
            // in another app approving a Google prompt.
            Platform.noteForeground(phase)
            if phase == .active {
                Task { await model.resume() }
                model.lookForSharedItem()
            }
        }
    }
}

/// The first screen on a new phone: which Jarvis this is. The web has no
/// such screen, because the browser's address bar is the answer there. It
/// is drawn as the sign-in screen is, since it is the step before it.
struct ConnectScreen: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 0)
            VStack(spacing: 12) {
                WarmMark(size: 18)
                    .padding(.bottom, 4)
                Text("Yamin")
                    .jmText(.wordmark)
                    .foregroundStyle(WarmEditorial.ink)
                    .accessibilityAddTraits(.isHeader)
                Text("Enter your team’s Yamin address to continue.")
                    .font(WarmEditorial.sans(13.5))
                    .foregroundStyle(WarmEditorial.taupe)
                    .multilineTextAlignment(.center)
                    .lineSpacing(3)
                    .frame(maxWidth: 276)
            }
            VStack(spacing: 12) {
                JMField("https://", text: $model.originText, large: true) {
                    model.saveOrigin()
                }
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .keyboardType(.URL)
                .textContentType(.URL)
                .submitLabel(.continue)
                .accessibilityLabel("Yamin address, starting with https")

                JMButton("Continue", kind: .primary, wide: true, tall: true) {
                    model.saveOrigin()
                }
                .disabled(model.originText.trimmingCharacters(in: .whitespaces).isEmpty)

                if let status = model.status {
                    ErrorLine(status)
                }

                Text("This phone talks to one Yamin at a time. Nothing is filled in for you.")
                    .font(WarmEditorial.sans(11.5))
                    .foregroundStyle(WarmEditorial.taupe)
                    .multilineTextAlignment(.center)
                    .lineSpacing(2)
                    .padding(.top, 2)
                    .padding(.horizontal, 10)
            }
            .padding(.top, 40)
            Spacer(minLength: 0)
            Button {
                Platform.open(AppLinks.privacyPolicy)
            } label: {
                Text("Privacy policy")
                    .font(WarmEditorial.sans(12))
                    .underline(true, color: WarmEditorial.taupe.opacity(0.45))
                    .foregroundStyle(WarmEditorial.taupe)
                    .frame(minHeight: 44)
            }
            .buttonStyle(JMPlainStyle())
            .padding(.bottom, 8)
        }
        .padding(.horizontal, 28)
        .padding(.bottom, 28)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(WarmEditorial.canvas.ignoresSafeArea())
    }
}
