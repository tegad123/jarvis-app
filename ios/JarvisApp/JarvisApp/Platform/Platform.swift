import SwiftUI
import JarvisKit

// Everything that needs UIKit or another iOS framework lives in this file,
// so the screens themselves are plain SwiftUI: font registration, the system
// sign-in sheets (web and Apple), the photo and file pickers, the pasteboard,
// opening a link.

/// The Apple sheet ended without a credential and the person did not cancel
/// it: no Apple Account on the phone, or iOS could not finish.
struct AppleSignInFailed: Error {}

/// A photo or document the person picked, ready to upload.
struct PickedFile {
    var filename: String
    var mime: String
    var data: Data
}

/// Why a pick never became a `PickedFile`. Shown in the composer.
enum PhotoPickProblem: Error {
    case message(String)

    var text: String {
        switch self {
        case .message(let text): return text
        }
    }
}

/// Matches the server's per-file cap, so the app can refuse before uploading.
let maxUploadBytes = ChatPhoto.maxUploadBytes

#if canImport(UIKit)
import UIKit
import CoreText
import AuthenticationServices
import CoreTransferable
import ImageIO
import PhotosUI
import QuickLook
import UniformTypeIdentifiers

enum Platform {
    /// Registers the bundled Geist files. Without them text falls back to
    /// the system font and nothing else changes.
    static func registerFonts() {
        for name in ["Geist-Regular", "Geist-Medium", "Geist-SemiBold"] {
            guard let url = Bundle.main.url(forResource: name, withExtension: "ttf") else { continue }
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }
    }

    /// The name the server lists this phone under.
    @MainActor static var deviceName: String {
        UIDevice.current.name
    }

    @MainActor static func open(_ url: URL) {
        UIApplication.shared.open(url, options: [:], completionHandler: nil)
    }

    static func copy(_ text: String) {
        UIPasteboard.general.string = text
    }

    /// The web re-encodes every photo to a JPEG no longer than 2000px on its
    /// long edge (lib/attachments.ts); so does the phone. Nil when the data
    /// is not an image the phone can read.
    ///
    /// `UIImage(data:)` reads JPEG, PNG and screenshots. HEIC from the
    /// library sometimes fails that path, so ImageIO is the fallback and
    /// applies the EXIF transform while it thumbnails.
    static func preparedPhoto(_ data: Data, maxEdge: CGFloat = 2000, quality: CGFloat = 0.85) -> Data? {
        guard let image = UIImage(data: data) ?? imageIOPhoto(data, maxEdge: maxEdge) else { return nil }
        let longest = max(image.size.width, image.size.height)
        guard longest > 0 else { return nil }
        let scale = min(1, maxEdge / longest)
        let size = CGSize(width: max(1, (image.size.width * scale).rounded()), height: max(1, (image.size.height * scale).rounded()))
        let format = UIGraphicsImageRendererFormat.default()
        format.scale = 1
        format.opaque = true
        let renderer = UIGraphicsImageRenderer(size: size, format: format)
        return renderer.jpegData(withCompressionQuality: quality) { _ in
            image.draw(in: CGRect(origin: .zero, size: size))
        }
    }

    /// Decodes HEIC and other ImageIO types, honouring orientation, at most
    /// `maxEdge` on the long side.
    static func imageIOPhoto(_ data: Data, maxEdge: CGFloat) -> UIImage? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxEdge,
        ]
        guard let cgImage = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
        return UIImage(cgImage: cgImage)
    }

    /// Turns a library pick into a JPEG the upload endpoint accepts.
    /// HEIC is re-encoded; a JPEG/PNG/GIF/WebP that will not re-encode is
    /// kept when the server already allows that type.
    static func pickedPhoto(from raw: Data, filename: String = ChatPhoto.defaultFilename) -> Result<PickedFile, PhotoPickProblem> {
        if raw.isEmpty { return .failure(.message(ChatPhoto.emptyMessage)) }
        if let jpeg = preparedPhoto(raw) {
            if let reason = ChatPhoto.refuseReason(byteCount: jpeg.count) {
                return .failure(.message(reason))
            }
            return .success(PickedFile(filename: filename, mime: ChatPhoto.jpegMIME, data: jpeg))
        }
        if let original = ChatPhoto.originalIfServerAccepts(raw) {
            return .success(PickedFile(filename: original.filename, mime: original.mime, data: raw))
        }
        return .failure(.message(ChatPhoto.unreadableMessage))
    }

    /// Opens the tenant's own sign-in page in the system sheet and waits for
    /// it to come back to the app's scheme. Throws `JarvisError.cancelled`
    /// when the person closes the sheet, and `WebSignInInterrupted` when a
    /// sign-in sheet (not a deletion's private one) ends because the app
    /// left the foreground before Google redirected back.
    ///
    /// `ephemeral` opens a private sheet: it shares no cookies with Safari
    /// or with an earlier sheet and keeps none afterwards. Sign-in and a
    /// deletion both use one, so a Google cookie cannot choose the account.
    /// The sheet staying up while the person approves a 2-step prompt in
    /// another app does not depend on that: the coordinator below is what
    /// keeps it. A private sheet has no saved passwords from Safari.
    ///
    /// `announceInterruption` is the sentence after a sheet that ended
    /// because the app left the foreground. Sign-in says so. A deletion
    /// does not: closing that sheet still means nothing was changed.
    ///
    /// The sheet is owned by `owner`, which the app model holds, not by
    /// this call. See `WebSignInCoordinator`.
    @MainActor static func webSignIn(
        url: URL, callbackScheme: String, ephemeral: Bool = false,
        announceInterruption: Bool = true, owner: WebSignInOwner
    ) async throws -> URL {
        let coordinator = WebSignInCoordinator.shared
        owner.retainer = coordinator
        return try await coordinator.signIn(
            url: url, callbackScheme: callbackScheme, ephemeral: ephemeral,
            announceInterruption: announceInterruption)
    }

    /// Forgets a Google account left in a finished sign-in sheet. Sign-out
    /// calls this so the next sign-in has to show the account chooser.
    @MainActor static func forgetGoogleAccount() {
        WebSignInCoordinator.shared.forgetCachedAccount()
    }

    /// The scene changed. Recorded so a sheet that ends here can be told
    /// from a Cancel tap. This does not cancel the sheet.
    @MainActor static func noteForeground(_ phase: ScenePhase) {
        WebSignInCoordinator.shared.note(phase)
    }

    /// Shows the system Sign in with Apple sheet and waits for its answer.
    /// `requestNonce` is the hash Apple writes into the identity token
    /// (AppleNonce.requestNonce). Only the email is asked for: the server
    /// uses it to find the team member, and Jarvis already has their name.
    /// Throws `JarvisError.cancelled` when the person closes the sheet and
    /// `AppleSignInFailed` when iOS could not finish.
    @MainActor static func appleSignIn(requestNonce: String) async throws -> AppleCredential {
        let flow = AppleSignIn()
        return try await flow.run(requestNonce: requestNonce)
    }

    @MainActor fileprivate static func keyWindow() -> ASPresentationAnchor {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let windows = scenes.flatMap { $0.windows }
        return windows.first { $0.isKeyWindow } ?? windows.first ?? ASPresentationAnchor()
    }
}

/// One run of the Sign in with Apple sheet.
private final class AppleSignIn: NSObject, ASAuthorizationControllerDelegate,
    ASAuthorizationControllerPresentationContextProviding {
    private var controller: ASAuthorizationController?
    private var anchor: ASPresentationAnchor?
    private var continuation: CheckedContinuation<AppleCredential, Error>?
    private let lock = NSLock()

    @MainActor func run(requestNonce: String) async throws -> AppleCredential {
        anchor = Platform.keyWindow()
        let request = ASAuthorizationAppleIDProvider().createRequest()
        request.requestedScopes = [.email]
        request.nonce = requestNonce
        let controller = ASAuthorizationController(authorizationRequests: [request])
        controller.delegate = self
        controller.presentationContextProvider = self
        self.controller = controller
        return try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<AppleCredential, Error>) in
            self.continuation = continuation
            controller.performRequests()
        }
    }

    func authorizationController(
        controller: ASAuthorizationController, didCompleteWithAuthorization authorization: ASAuthorization
    ) {
        guard let credential = authorization.credential as? ASAuthorizationAppleIDCredential,
              let tokenData = credential.identityToken,
              let token = String(data: tokenData, encoding: .utf8), !token.isEmpty else {
            finish(.failure(AppleSignInFailed()))
            return
        }
        let code = credential.authorizationCode.flatMap { String(data: $0, encoding: .utf8) }
        finish(.success(AppleCredential(identityToken: token, authorizationCode: code)))
    }

    func authorizationController(controller: ASAuthorizationController, didCompleteWithError error: Error) {
        if let known = error as? ASAuthorizationError, known.code == .canceled {
            finish(.failure(JarvisError.cancelled))
        } else {
            finish(.failure(AppleSignInFailed()))
        }
    }

    private func finish(_ result: Result<AppleCredential, Error>) {
        lock.lock()
        let waiting = continuation
        continuation = nil
        lock.unlock()
        waiting?.resume(with: result)
    }

    func presentationAnchor(for controller: ASAuthorizationController) -> ASPresentationAnchor {
        // Set in run(), before the sheet starts.
        anchor!
    }
}

/// Apple's own "Continue with Apple" button, as the App Store asks for: the
/// system control, black on the light theme and white on the dark one, at
/// the height and shape of the buttons beside it.
struct AppleSignInButton: View {
    var light: Bool
    var action: () -> Void

    var body: some View {
        AppleIDButton(style: light ? .black : .white, action: action)
            .frame(maxWidth: .infinity)
            .frame(height: 52)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            // The style is fixed when the control is made.
            .id(light)
            .accessibilityLabel("Continue with Apple")
    }
}

private struct AppleIDButton: UIViewRepresentable {
    var style: ASAuthorizationAppleIDButton.Style
    var action: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(action: action) }

    func makeUIView(context: Context) -> ASAuthorizationAppleIDButton {
        let button = ASAuthorizationAppleIDButton(authorizationButtonType: .continue, authorizationButtonStyle: style)
        // The app's buttons are capsules.
        button.cornerRadius = JM.Size.touch / 2
        button.addTarget(context.coordinator, action: #selector(Coordinator.tapped), for: .touchUpInside)
        return button
    }

    func updateUIView(_ button: ASAuthorizationAppleIDButton, context: Context) {
        context.coordinator.action = action
    }

    final class Coordinator: NSObject {
        var action: () -> Void

        init(action: @escaping () -> Void) { self.action = action }

        @objc func tapped() { action() }
    }
}

/// The system sign-in sheet, for the life of the app.
///
/// `ASWebAuthenticationSession.presentationContextProvider` is weak, and the
/// session cancels itself (`canceledLogin`) when it is released. The old
/// owner was a `WebSignIn` local of the sign-in task. Leaving the app — to
/// approve a Google 2-step prompt in Gmail or the Google app — suspends
/// that task, the local is released, the sheet is torn down, and Google's
/// redirect never reaches the server. The person comes back to the sign-in
/// screen with nothing said.
///
/// This object is that owner instead. `WebSignInOwner`, which the app model
/// holds, retains it, and so does `shared`. A scene-phase change records
/// the trip and does not call `cancel()`. The anchor window is the one
/// captured while the app was in front; it is not looked up again while the
/// sheet is up, because during the switch nothing is the key window and a
/// fresh anchor is an unattached window the system also treats as a cancel.
///
/// SwiftUI's `WebAuthenticationSession` environment action (iOS 16.4) was
/// not used. The deployment target is iOS 17.0, and the only way that API
/// can open a private session (`preferredBrowserSession`) is iOS 17.4.
/// `prefersEphemeralWebBrowserSession` stays explicit here. Sign-in and a
/// deletion both pass true: a shared Safari cookie was signing the last
/// Google account back in with no chooser. The 2-step switch still works,
/// because this object, not the cookie store, is what keeps the sheet.
private final class WebSignInCoordinator: NSObject, ASWebAuthenticationPresentationContextProviding {
    static let shared = WebSignInCoordinator()

    private var session: ASWebAuthenticationSession?
    private var anchor: ASPresentationAnchor?
    private var continuation: CheckedContinuation<URL, Error>?
    private var lifecycle = WebSignInLifecycle()
    private var announceInterruption = true

    /// Starts a sheet, or throws `JarvisError.badResponse` when one is
    /// already up. The one that is up is left alone.
    @MainActor func signIn(
        url: URL, callbackScheme: String, ephemeral: Bool, announceInterruption: Bool = true
    ) async throws -> URL {
        if lifecycle.held { throw JarvisError.badResponse }
        // Held before the await, so a scene change during start() is
        // recorded against this sheet and a second tap cannot replace it.
        lifecycle.start()
        self.announceInterruption = announceInterruption
        anchor = Platform.keyWindow()

        return try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<URL, Error>) in
            self.continuation = continuation
            // The callback keeps the session alive until it has finished
            // with it. Releasing it inside the callback is what cancels
            // the sheet.
            let held = HeldSession()
            let session = ASWebAuthenticationSession(url: url, callbackURLScheme: callbackScheme) { callback, error in
                let finish = {
                    WebSignInCoordinator.shared.complete(callback: callback, error: error)
                    // Drop the callback's own retain next turn, after this
                    // call has returned. Dropping it here can deallocate
                    // the session inside its callback.
                    DispatchQueue.main.async { held.session = nil }
                }
                // Read the foreground on the turn iOS ended the sheet, not
                // a turn later, or a cancel from the switch looks like a
                // tap after the app is already back.
                if Thread.isMainThread {
                    finish()
                } else {
                    DispatchQueue.main.async(execute: finish)
                }
            }
            held.session = session
            // Private for sign-in and for a deletion. Set before the anchor
            // provider: iOS ignores the flag if it is set afterwards, and a
            // shared Safari cookie then signs the last Google account back
            // in with no chooser. The server also sends prompt=select_account.
            session.prefersEphemeralWebBrowserSession = ephemeral
            session.presentationContextProvider = self
            // On this object, which outlives the task, before start().
            self.session = session
            if !session.start() {
                self.complete(callback: nil, error: JarvisError.badResponse)
                held.session = nil
            }
        }
    }

    /// Drops a finished sheet. Does not cancel one that is up: a scene
    /// change must leave it alone. Cookies for Google are removed from this
    /// app's jar so a later private sheet cannot be handed the last account.
    @MainActor func forgetCachedAccount() {
        guard !lifecycle.held else { return }
        session = nil
        anchor = nil
        let jar = HTTPCookieStorage.shared
        for cookie in jar.cookies ?? [] {
            let domain = cookie.domain.lowercased()
            if domain.contains("google.") || domain.contains("youtube.") || domain.contains("gstatic.") {
                jar.deleteCookie(cookie)
            }
        }
    }

    /// Records a scene change. Never cancels the sheet.
    @MainActor func note(_ phase: ScenePhase) {
        lifecycle.scenePhase(AppForeground(phase))
        guard lifecycle.held, phase == .active, lifecycle.leftForeground else { return }
        let token = lifecycle.returnToken
        Task { @MainActor in
            self.lifecycle.noteStillHeldAfterReturn(token: token)
        }
    }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        // The window captured at start. Not looked up again: mid-switch
        // there is no key window, and a new one is not in the scene.
        anchor ?? ASPresentationAnchor()
    }

    /// Resumes the waiting sign-in once. Main thread: it reads whether the
    /// app is in front.
    private func complete(callback: URL?, error: Error?) {
        guard let waiting = continuation else { return }
        continuation = nil

        let active = UIApplication.shared.applicationState == .active
        let canceled = (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin
        let end = lifecycle.end(canceledLogin: canceled, applicationActive: active)
        let announce = self.announceInterruption
        lifecycle.finish()
        session = nil
        anchor = nil

        let result: Result<URL, Error>
        if let callback {
            result = .success(callback)
        } else if let end {
            switch WebSignInFailure.forSheet(end, announceInterruption: announce) {
            case .interrupted:
                result = .failure(WebSignInInterrupted())
            case .cancelled:
                result = .failure(JarvisError.cancelled)
            }
        } else {
            result = .failure(error ?? JarvisError.badResponse)
        }
        waiting.resume(with: result)
    }
}

/// Holds the sheet for the length of its own callback. The callback cannot
/// name the session while the session is being created.
private final class HeldSession {
    var session: ASWebAuthenticationSession?
}

/// Bytes from the photo library. `Data.self` asks for `public.data`, which
/// a HEIC or Live Photo item often does not advertise, so the load returns
/// nil and the pick vanishes. These representations match the image types
/// the library actually provides.
private struct LibraryPhoto: Transferable {
    let data: Data

    static var transferRepresentation: some TransferRepresentation {
        DataRepresentation(importedContentType: .image) { LibraryPhoto(data: $0) }
        DataRepresentation(importedContentType: .jpeg) { LibraryPhoto(data: $0) }
        DataRepresentation(importedContentType: .png) { LibraryPhoto(data: $0) }
        DataRepresentation(importedContentType: .heic) { LibraryPhoto(data: $0) }
        DataRepresentation(importedContentType: .gif) { LibraryPhoto(data: $0) }
        DataRepresentation(importedContentType: .webP) { LibraryPhoto(data: $0) }
        DataRepresentation(importedContentType: .tiff) { LibraryPhoto(data: $0) }
        DataRepresentation(importedContentType: .bmp) { LibraryPhoto(data: $0) }
    }
}

/// The composer's plus button: a photo from the library or a file.
struct AttachmentPicker<Label: View>: View {
    var disabled: Bool
    var onPick: (PickedFile) -> Void
    var onProblem: (String) -> Void
    @ViewBuilder var label: () -> Label

    @State private var showPhotos = false
    @State private var showFiles = false
    @State private var photo: PhotosPickerItem?

    /// What the server stores: its image and document allowlist.
    private static var fileTypes: [UTType] {
        let named = [
            "com.microsoft.word.doc",
            "org.openxmlformats.wordprocessingml.document",
            "com.microsoft.excel.xls",
            "org.openxmlformats.spreadsheetml.sheet",
        ].compactMap { UTType($0) }
        return [.jpeg, .png, .gif, .webP, .heic, .pdf, .plainText, .commaSeparatedText] + named
    }

    var body: some View {
        Menu {
            Button("Photo library") { presentPhotos() }
            Button("Choose a file") { presentFiles() }
        } label: {
            label()
        }
        .disabled(disabled)
        .accessibilityLabel("Add a photo or file")
        // Present from a sibling, not from the Menu: the menu's dismissal
        // otherwise cancels the picker on the same turn and the pick is lost.
        .background {
            Color.clear
                .photosPicker(
                    isPresented: $showPhotos, selection: $photo, matching: .images,
                    preferredItemEncoding: .compatible)
                .fileImporter(isPresented: $showFiles, allowedContentTypes: Self.fileTypes) { result in
                    switch result {
                    case .success(let url):
                        readFile(url)
                    case .failure(let error):
                        let cancelled = (error as NSError).code == NSUserCancelledError
                        if !cancelled { onProblem("That file could not be read.") }
                    }
                }
                .onChange(of: photo) { _, item in
                    guard let item else { return }
                    photo = nil
                    Task { await readPhoto(item) }
                }
        }
    }

    /// The menu is still dismissing on the turn the button fires. Opening
    /// the picker then makes it flash and close with nothing selected.
    private func presentPhotos() {
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 80_000_000)
            showPhotos = true
        }
    }

    private func presentFiles() {
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 80_000_000)
            showFiles = true
        }
    }

    @MainActor
    private func readPhoto(_ item: PhotosPickerItem) async {
        do {
            let raw = try await loadPhotoBytes(item)
            switch Platform.pickedPhoto(from: raw) {
            case .success(let file):
                deliver(file)
            case .failure(let problem):
                onProblem(problem.text)
            }
        } catch {
            onProblem(ChatPhoto.unreadableMessage)
        }
    }

    private func loadPhotoBytes(_ item: PhotosPickerItem) async throws -> Data {
        // A type the item does not advertise throws or returns nil. Try the
        // image representations first, then a last Data fallback, and only
        // then fail so the composer can say so.
        do {
            if let picked = try await item.loadTransferable(type: LibraryPhoto.self), !picked.data.isEmpty {
                return picked.data
            }
        } catch {
            // Fall through to Data.self.
        }
        do {
            if let raw = try await item.loadTransferable(type: Data.self), !raw.isEmpty {
                return raw
            }
        } catch {
            // Reported below.
        }
        throw PhotoPickProblem.message(ChatPhoto.unreadableMessage)
    }

    private func readFile(_ url: URL) {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let raw: Data
        do {
            raw = try Data(contentsOf: url)
        } catch {
            onProblem("That file could not be read.")
            return
        }
        let type = UTType(filenameExtension: url.pathExtension)
        if type?.conforms(to: .image) == true || ChatPhoto.sniffMIME(raw) != nil {
            let name = ChatPhoto.jpegFilename(from: url.lastPathComponent)
            switch Platform.pickedPhoto(from: raw, filename: name) {
            case .success(let file):
                deliver(file)
            case .failure(let problem):
                onProblem(problem.text)
            }
            return
        }
        deliver(PickedFile(
            filename: url.lastPathComponent,
            mime: type?.preferredMIMEType ?? "application/octet-stream",
            data: raw))
    }

    private func deliver(_ file: PickedFile) {
        if let reason = ChatPhoto.refuseReason(byteCount: file.data.count) {
            onProblem(reason)
        } else {
            onPick(file)
        }
    }
}

extension View {
    /// Shows a stored file full screen: the phone's version of the web
    /// opening an attachment in a new tab.
    func jmFilePreview(_ url: Binding<URL?>) -> some View {
        quickLookPreview(url)
    }
}

/// A picture fetched from the tenant with this session, such as a thumbnail.
struct DataImage: View {
    var data: Data

    var body: some View {
        if let image = UIImage(data: data) {
            Image(uiImage: image).resizable().scaledToFill()
        } else {
            Color.jmPanelRaised
        }
    }
}

#else

// The Linux type-check has no UIKit. These stand in so the screens compile;
// they are never part of an iOS build.
enum Platform {
    static func registerFonts() {}
    @MainActor static var deviceName: String { "iPhone" }
    @MainActor static func open(_ url: URL) {}
    static func copy(_ text: String) {}
    static func preparedPhoto(_ data: Data) -> Data? { nil }
    @MainActor static func webSignIn(
        url: URL, callbackScheme: String, ephemeral: Bool = false,
        announceInterruption: Bool = true, owner: WebSignInOwner
    ) async throws -> URL {
        _ = (owner, ephemeral, announceInterruption)
        throw JarvisError.cancelled
    }

    @MainActor static func forgetGoogleAccount() {}
    @MainActor static func noteForeground(_: ScenePhase) {}
    @MainActor static func appleSignIn(requestNonce: String) async throws -> AppleCredential {
        throw AppleSignInFailed()
    }
}

struct AppleSignInButton: View {
    var light: Bool
    var action: () -> Void

    var body: some View {
        Button("Continue with Apple", action: action)
    }
}

struct AttachmentPicker<Label: View>: View {
    var disabled: Bool
    var onPick: (PickedFile) -> Void
    var onProblem: (String) -> Void
    @ViewBuilder var label: () -> Label

    var body: some View {
        label()
    }
}

extension View {
    func jmFilePreview(_ url: Binding<URL?>) -> some View {
        self
    }
}

struct DataImage: View {
    var data: Data

    var body: some View {
        Color.jmPanelRaised
    }
}

#endif
