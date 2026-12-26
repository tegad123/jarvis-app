import SwiftUI
import JarvisKit

@main
struct JarvisApp: App {
    @StateObject private var model = AppModel()
    #if canImport(UIKit)
    @UIApplicationDelegateAdaptor(PushAppDelegate.self) private var pushDelegate
    #endif

    init() {
        Platform.registerFonts()
    }

    var body: some Scene {
        WindowGroup {
            #if DEBUG
            if let name = LaunchPreview.name {
                LaunchPreview.view(name)
            } else {
                RootView()
                    .environmentObject(model)
            }
            #else
            RootView()
                .environmentObject(model)
            #endif
        }
    }
}

/// What the whole app shares: the tenant address, the client, who is signed
/// in, and the light or dark choice.
@MainActor
final class AppModel: ObservableObject {
    @Published var originText: String
    @Published var session: SessionInfo?
    /// True from launch until the server has said whether the session kept
    /// in the Keychain still stands: the web's blank "checking" page, shown
    /// instead of a sign-in screen that would only flash by.
    @Published private(set) var checking = false
    /// A sentence for the first screen, such as a deletion receipt.
    @Published var status: String?
    /// A tapped notification's screen, for the shell to open.
    @Published var pushRoute: PushRoute?
    /// A share the Share Extension left in the App Group container, waiting
    /// for a signed-in shell to route it. Nil when nothing is pending.
    @Published var pendingShare: SharePayload?
    /// Light unless the person chose dark.
    @Published var light: Bool {
        didSet { UserDefaults.standard.set(light ? "light" : "dark", forKey: Self.themeKey) }
    }
    let client: JarvisClient
    /// Keeps the Google sign-in sheet alive across an app switch. The
    /// property is the retain; the sheet itself lives on the coordinator
    /// this owner holds.
    let webSignIn: WebSignInOwner
    /// Launch and a return to the front can both ask to resume. They share
    /// one check so two refreshes cannot spend the same token.
    private var resumeInFlight: Task<Void, Never>?

    init() {
        webSignIn = .shared
        let saved = UserDefaults.standard.string(forKey: Self.originKey) ?? ""
        originText = saved
        // Light is the primary theme. A saved "dark" stays dark.
        light = UserDefaults.standard.string(forKey: Self.themeKey) != "dark"
        let consent = UserDefaults.standard.bool(forKey: Self.consentKey)
        client = JarvisClient(
            transport: URLSessionTransport(), aiConsent: consent, sessionStore: DeviceSessionStore.make())
        if let parsed = try? Self.apply(saved, to: client) { originText = parsed }
        checking = client.restoreSession()
        PushBridge.shared.onToken = { [weak self] token in Task { await self?.registerPush(token) } }
        PushBridge.shared.onTap = { [weak self] route in self?.pushRoute = route }
        pushRoute = PushBridge.shared.takeWaiting()
        lookForSharedItem()
    }

    /// For previews: a client that is already pointed somewhere, and
    /// optionally someone already signed in.
    init(client: JarvisClient, session: SessionInfo?, light: Bool = false) {
        webSignIn = .shared
        self.client = client
        self.session = session
        self.light = light
        originText = client.origin?.url.absoluteString ?? ""
    }

    var hasOrigin: Bool { client.origin != nil }

    var role: String { session?.role ?? "member" }
    var personKey: String? { session?.personKey }
    var isManager: Bool { Roles.canManageTeam(session?.role) }

    var consent: Bool {
        get { client.aiConsent }
        set {
            objectWillChange.send()
            client.aiConsent = newValue
            UserDefaults.standard.set(newValue, forKey: Self.consentKey)
        }
    }

    func saveOrigin() {
        do {
            originText = try Self.apply(originText, to: client)
            UserDefaults.standard.set(originText, forKey: Self.originKey)
            session = nil
            status = nil
        } catch let error as OriginError {
            status = Self.originMessage(error)
        } catch {
            status = "That address could not be used."
        }
    }

    func forgetOrigin() async {
        await client.logout()
        client.clearOrigin()
        session = nil
        Platform.forgetGoogleAccount()
        originText = ""
        UserDefaults.standard.removeObject(forKey: Self.originKey)
        ShareStore.appGroup()?.clearChannels()
    }

    /// Signs out here, at the server, in the Keychain, and in the Google
    /// sheet. The next Google sign-in is a private sheet, and the server
    /// asks Google for the account chooser.
    func signOut() async {
        await client.logout()
        session = nil
        Platform.forgetGoogleAccount()
        ShareStore.appGroup()?.clearChannels()
    }

    /// Reads a payload the Share Extension saved. Does nothing when the App
    /// Group is missing or nothing is pending, so a normal launch is unchanged.
    func lookForSharedItem() {
        guard pendingShare == nil else { return }
        pendingShare = ShareStore.appGroup()?.loadPending()
    }

    /// Photos copied into the App Group, prepared the same way a picked photo is.
    func shareFiles(for payload: SharePayload) -> [PickedFile] {
        guard let store = ShareStore.appGroup() else { return [] }
        return payload.imagePaths.compactMap { path in
            guard let data = store.imageData(relativePath: path) else { return nil }
            let jpeg = Platform.preparedPhoto(data)
            let bytes = jpeg ?? data
            guard bytes.count <= maxUploadBytes else { return nil }
            let raw = (path as NSString).lastPathComponent
            let filename: String
            if jpeg != nil {
                let base = (raw as NSString).deletingPathExtension
                filename = (base.isEmpty ? "photo" : base) + ".jpg"
            } else {
                filename = raw.isEmpty ? "photo.jpg" : raw
            }
            return PickedFile(filename: filename, mime: jpeg == nil ? "application/octet-stream" : "image/jpeg", data: bytes)
        }
    }

    func cacheShareChannels(_ threads: [ThreadItem]) {
        let channels = threads.filter { !$0.direct }.map { ShareChannel(id: $0.threadId, name: $0.name) }
        try? ShareStore.appGroup()?.saveChannels(channels)
    }

    /// Drops the App Group payload and its temp files so the share cannot
    /// fire twice. Call after the shell has put the content on screen.
    func finishShare() {
        ShareStore.appGroup()?.clearPending()
        pendingShare = nil
    }

    /// Notifications for whoever is signed in. The token iOS hands back goes
    /// to the server with this phone's session; signing out drops it there.
    func enablePush() async {
        guard session != nil else { return }
        await Platform.enablePush()
    }

    private func registerPush(_ token: Data) async {
        guard session != nil else { return }
        do {
            try await client.registerPushToken(token, environment: Platform.pushEnvironment)
        } catch {
            // A 401 signs out (words does that). Anything else is tried again
            // on the next launch, which asks iOS for the token again.
            _ = words(for: error, fallback: "")
        }
    }

    /// Asks the server about a session restored from the Keychain, as the
    /// web asks about its cookie on load. A 401 removes it (JarvisKit does
    /// that) and shows sign-in. If the server cannot be reached the saved
    /// tokens stay, and the shell opens on who those tokens name; the next
    /// successful call fills in the rest. A second resume while one is in
    /// flight waits for that check rather than starting another.
    func resume() async {
        if let resumeInFlight {
            await resumeInFlight.value
            return
        }
        let task = Task { await self.finishResume() }
        resumeInFlight = task
        await task.value
        resumeInFlight = nil
    }

    private func finishResume() async {
        defer { checking = false }
        guard session == nil, client.hasSession else { return }
        do {
            session = try await client.session()
        } catch let error as JarvisError where error.isUnauthorized {
            session = nil
        } catch {
            // Offline, a timeout, or a reply that could not be read: the
            // Keychain copy is still good until the server says otherwise.
            if client.hasSession {
                session = client.restoredSession()
            }
        }
    }

    /// Google sign-in through the system sheet (app/devices.py): the tenant's
    /// own page signs the person in and hands back a one-time code, which is
    /// traded for this phone's tokens. Returns a sentence when it fails and
    /// nil when it worked or the person closed the sheet. Leaving the app
    /// before Google redirects back returns `WebSignInWording.interrupted`.
    func signInWithGoogle() async -> String? {
        let proof = PKCE()
        do {
            let start = try client.appStartURL(challenge: proof.challenge)
            let callback = try await Platform.webSignIn(
                url: start, callbackScheme: JarvisClient.appCallbackScheme, ephemeral: true, owner: webSignIn)
            guard let code = PKCE.code(fromCallback: callback) else { return Self.googleFailed }
            try await client.exchange(code: code, verifier: proof.verifier, deviceName: Platform.deviceName)
            session = try await client.session()
            return nil
        } catch is WebSignInInterrupted {
            return WebSignInWording.interrupted
        } catch JarvisError.cancelled {
            return nil
        } catch let error as JarvisError {
            if error.isUnauthorized { return Self.googleFailed }
            return error.serverMessage ?? "Something went wrong. Try again."
        } catch {
            return "Could not reach Yamin."
        }
    }

    /// Sign in with Apple (app/apple_signin.py). The server issues a one-time
    /// nonce, iOS shows Apple's sheet, and the identity token Apple signs is
    /// traded for this phone's tokens. Who the Apple Account is on this team
    /// is the server's decision. Returns a sentence when it fails and nil
    /// when it worked or the person closed the sheet.
    func signInWithApple() async -> String? {
        do {
            let nonce = try await client.appleNonce()
            let credential = try await Platform.appleSignIn(requestNonce: nonce.requestNonce)
            try await client.signInWithApple(credential, nonce: nonce, deviceName: Platform.deviceName)
            session = try await client.session()
            return nil
        } catch JarvisError.cancelled {
            return nil
        } catch let error as JarvisError {
            return error.serverMessage ?? "Something went wrong. Try again."
        } catch is AppleSignInFailed {
            return Self.appleFailed
        } catch {
            return "Could not reach Yamin."
        }
    }

    /// A fresh Apple sign-in for a confirmation or a link, with its nonce.
    /// Nil when the person closed the sheet.
    func appleProof() async throws -> (AppleCredential, AppleNonce)? {
        do {
            let nonce = try await client.appleNonce()
            let credential = try await Platform.appleSignIn(requestNonce: nonce.requestNonce)
            return (credential, nonce)
        } catch JarvisError.cancelled {
            return nil
        }
    }

    /// The sign-in that confirms a deletion (app/reauth.py): the person
    /// signs in again, now, with Google or with Apple, and what comes back
    /// goes to the server with the deletion. This step changes nothing.
    ///
    /// Google runs on the tenant's own confirmation page in a private sheet,
    /// one that holds no Google cookies, so the person signs in to Google
    /// from nothing rather than being waved through on a session left open.
    ///
    /// Nil when the person closed the sheet, and when the session turned out
    /// to be gone (the sign-in screen is then the message). Throws
    /// `FreshSignInFailed` with the sentence to show for anything else.
    func freshSignIn(with way: ConfirmWay, for purpose: ConfirmationPurpose) async throws -> FreshSignIn? {
        do {
            switch way {
            case .google:
                let start = try await client.googleConfirmation(for: purpose)
                let callback = try await Platform.webSignIn(
                    url: start, callbackScheme: JarvisClient.appCallbackScheme,
                    ephemeral: true, announceInterruption: false, owner: webSignIn)
                return .google(try GoogleConfirmation.read(callback: callback, asked: purpose).get())
            case .apple:
                guard let (credential, nonce) = try await appleProof() else { return nil }
                return .apple(credential, nonce)
            }
        } catch JarvisError.cancelled {
            return nil
        } catch let refused as ConfirmationRefused {
            throw FreshSignInFailed(message: refused.message)
        } catch is AppleSignInFailed {
            throw FreshSignInFailed(message: Self.appleFailed)
        } catch {
            guard let said = words(for: error, fallback: "That did not go through. Nothing was changed.") else {
                return nil
            }
            throw FreshSignInFailed(message: said)
        }
    }

    /// The sentence to show for a failed call: the server's own when it sent
    /// one, else `fallback`. A 401 signs the person out and returns nil,
    /// because the sign-in screen is the message. (JarvisKit has by then
    /// dropped the session it was holding, and the copy in the Keychain.)
    func words(for error: Error, fallback: String) -> String? {
        guard let known = error as? JarvisError else { return "Could not reach Yamin." }
        if known.isUnauthorized {
            session = nil
            return nil
        }
        switch known {
        case .http(_, let message):
            // JarvisKit's own stand-in for a reply with no sentence in it.
            return message.isEmpty || message.hasPrefix("The server answered") ? fallback : message
        case .consentRequired:
            return "Turn on Ask in Settings before sending a message."
        case .cancelled:
            return nil
        case .noOrigin, .badResponse:
            return fallback
        }
    }

    /// For a list that could not load: the screen's own sentence, and under
    /// it the server's or the status. Nil after a 401, which signs out.
    func problem(for error: Error, message: String, offline: String? = nil) -> LoadProblem? {
        guard let known = error as? JarvisError else {
            return LoadProblem(message: offline ?? message, detail: nil)
        }
        if known.isUnauthorized {
            session = nil
            return nil
        }
        guard case .http(let status, let sentence) = known else {
            return LoadProblem(message: message, detail: nil)
        }
        let plain = sentence.isEmpty || sentence.hasPrefix("The server answered")
        return LoadProblem(message: message, detail: plain ? "HTTP \(status)" : sentence)
    }

    static let appleFailed = "Apple sign-in did not finish. Check that this iPhone is signed in to an Apple Account, then try again."

    static let googleFailed = "That Google account isn't on this Yamin. Ask the owner to add your email, or try another account."

    private static let originKey = "jarvis.tenantOrigin"
    private static let consentKey = "jarvis.aiConsent"
    private static let themeKey = "jarvis-mono-theme"

    @discardableResult
    private static func apply(_ raw: String, to client: JarvisClient) throws -> String {
        try client.useOrigin(raw)
        return client.origin?.url.absoluteString ?? raw
    }

    private static func originMessage(_ error: OriginError) -> String {
        switch error {
        case .empty: return "Enter the tenant's HTTPS address."
        case .notHTTPS: return "The address has to start with https://."
        case .missingHost: return "That address has no host."
        case .credentialsInURL: return "Don't put a name or password in the address."
        case .hasQueryOrFragment: return "Use only the site address, with no ? or #."
        }
    }
}

/// The two sign-ins that can confirm a deletion.
enum ConfirmWay {
    case google
    case apple
}

/// A sign-in done a moment ago, ready to send with a deletion.
enum FreshSignIn {
    case google(GoogleProof)
    case apple(AppleCredential, AppleNonce)
}

/// The sign-in that was to confirm a deletion did not happen. `message` is
/// the sentence to show. Nothing was changed.
struct FreshSignInFailed: Error {
    var message: String
}

/// What an ErrorState shows when a screen's data did not arrive.
struct LoadProblem: Equatable {
    var message: String
    var detail: String?
}
