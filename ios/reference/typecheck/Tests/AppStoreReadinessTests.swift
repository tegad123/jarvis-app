import XCTest

/// What App Review and App Store Connect check before a person does, read
/// from the project's own files: who signs the app, its entitlements, its
/// privacy manifest, its version, its icon, and that nothing unfinished is
/// drawn. Each scan has a companion that proves it can find something.
final class AppStoreReadinessTests: XCTestCase {
    private static let ios = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()
    private static let project = ios.appendingPathComponent("JarvisApp")

    private func text(_ path: String) throws -> String {
        try String(contentsOf: Self.project.appendingPathComponent(path), encoding: .utf8)
    }

    private func plist(_ path: String) throws -> [String: Any] {
        let data = try Data(contentsOf: Self.project.appendingPathComponent(path))
        return try XCTUnwrap(PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any])
    }

    /// `KEY = value` lines of an xcconfig or a pbxproj, comments dropped.
    private func settings(_ source: String, _ key: String) -> [String] {
        source.split(separator: "\n").compactMap { raw in
            let line = raw.trimmingCharacters(in: .whitespaces)
            guard !line.hasPrefix("//"), line.hasPrefix(key + " = ") else { return nil }
            return line.dropFirst(key.count + 3).trimmingCharacters(in: CharacterSet(charactersIn: "; \""))
        }
    }

    /// Every file under `root` whose name ends with one of `suffixes`.
    private func files(under root: URL, suffixes: [String]) -> [URL] {
        guard let walker = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil) else { return [] }
        return walker.compactMap { $0 as? URL }.filter { url in
            !url.path.contains("/.build/") && !url.path.contains("/Generated/")
                && suffixes.contains { url.lastPathComponent.hasSuffix($0) }
        }
    }

    private func swiftSources() -> [(String, String)] {
        let roots = [Self.project.appendingPathComponent("JarvisApp"), Self.ios.appendingPathComponent("JarvisKit/Sources")]
        return roots.flatMap { files(under: $0, suffixes: [".swift"]) }.compactMap { url in
            (try? String(contentsOf: url, encoding: .utf8)).map { (url.lastPathComponent, $0) }
        }
    }

    private func sourcesMentioning(_ needle: String, skipping: Set<String> = []) -> [String] {
        swiftSources().filter { !skipping.contains($0.0) && $0.1.contains(needle) }.map { $0.0 }.sorted()
    }

    // MARK: Signing

    func testTheTeamAndBundleIDAreSetOnceInTheXcconfig() throws {
        let config = try text("Config/Signing.xcconfig")
        XCTAssertEqual(settings(config, "DEVELOPMENT_TEAM"), ["HN5S652G6D"])
        XCTAssertEqual(settings(config, "PRODUCT_BUNDLE_IDENTIFIER"), ["com.34dev.jarvis"])
        XCTAssertEqual(settings(config, "CODE_SIGN_STYLE"), ["Automatic"])
        XCTAssertEqual(settings(config, "CODE_SIGN_ENTITLEMENTS"), ["Config/JarvisApp.entitlements"])

        // The project file must not repeat them: a target setting would win
        // over the xcconfig and the one obvious place would be a decoy.
        let pbx = try text("JarvisApp.xcodeproj/project.pbxproj")
        for key in ["DEVELOPMENT_TEAM", "PRODUCT_BUNDLE_IDENTIFIER", "CODE_SIGN_STYLE", "CODE_SIGN_ENTITLEMENTS",
                    "CODE_SIGN_IDENTITY", "PROVISIONING_PROFILE", "PROVISIONING_PROFILE_SPECIFIER"] {
            XCTAssertEqual(settings(pbx, key), [], "\(key) is set in project.pbxproj")
        }
        // Both configurations of the app target read the file.
        XCTAssertEqual(pbx.components(separatedBy: "baseConfigurationReference = E10000000000000000000001").count - 1, 2)
        // Companion: the same reader does find a setting that is in the project file.
        XCTAssertEqual(settings(pbx, "TARGETED_DEVICE_FAMILY"), ["1", "1"])
    }

    func testNoPlaceholderBundleIDIsLeft() throws {
        let hits = files(under: Self.ios, suffixes: [".swift", ".pbxproj", ".xcconfig", ".xcscheme", ".md"]).filter { url in
            url.lastPathComponent != "AppStoreReadinessTests.swift"
                && ((try? String(contentsOf: url, encoding: .utf8))?.contains("com.example.jarvis") ?? false)
        }
        XCTAssertEqual(hits.map { $0.lastPathComponent }, [])
    }

    func testNoCertificateProfileOrKeyIsInTheRepository() {
        let secrets = files(under: Self.ios, suffixes: [".p12", ".cer", ".p8", ".pem", ".mobileprovision", ".provisionprofile"])
        XCTAssertEqual(secrets.map { $0.lastPathComponent }, [])
        // Companion: the walk does see files here.
        XCTAssertFalse(files(under: Self.ios, suffixes: [".xcconfig"]).isEmpty)
    }

    func testTheOnlyEntitlementIsSignInWithApple() throws {
        let entitlements = try plist("Config/JarvisApp.entitlements")
        XCTAssertEqual(Array(entitlements.keys), ["com.apple.developer.applesignin"])
        XCTAssertEqual(entitlements["com.apple.developer.applesignin"] as? [String], ["Default"])
    }

    func testThereIsNoInAppPurchaseCode() {
        XCTAssertEqual(sourcesMentioning("StoreKit"), [])
        XCTAssertEqual(sourcesMentioning("SKPayment"), [])
        // Companion: an import that is there is found.
        XCTAssertTrue(sourcesMentioning("import AuthenticationServices").contains("Platform.swift"))
    }

    // MARK: Info.plist values

    func testVersionBuildAndExportCompliance() throws {
        let pbx = try text("JarvisApp.xcodeproj/project.pbxproj")
        let versions = settings(pbx, "MARKETING_VERSION")
        XCTAssertEqual(versions.count, 2)
        XCTAssertEqual(Set(versions).count, 1, "Debug and Release disagree on the version")
        // Written the way the App Store Connect record writes it: 1.0.
        let parts = versions[0].split(separator: ".", omittingEmptySubsequences: false)
        XCTAssertEqual(parts.count, 2)
        XCTAssertTrue(parts.allSatisfy { Int($0) != nil })
        XCTAssertGreaterThanOrEqual(Int(parts[0]) ?? 0, 1, "the App Store version starts at 1.0")
        let builds = settings(pbx, "CURRENT_PROJECT_VERSION")
        XCTAssertEqual(builds.count, 2)
        XCTAssertTrue(builds.allSatisfy { (Int($0) ?? 0) >= 1 })
        // HTTPS and the Keychain only: no export paperwork per upload.
        XCTAssertEqual(settings(pbx, "INFOPLIST_KEY_ITSAppUsesNonExemptEncryption"), ["NO", "NO"])
        XCTAssertEqual(settings(pbx, "INFOPLIST_KEY_CFBundleDisplayName"), ["Jarvis", "Jarvis"])
    }

    func testUsageStringsMatchWhatTheAppTouches() throws {
        let pbx = try text("JarvisApp.xcodeproj/project.pbxproj")
        // Save Image in the file preview's share sheet adds to the library.
        XCTAssertEqual(settings(pbx, "INFOPLIST_KEY_NSPhotoLibraryAddUsageDescription").count, 2)
        // Nothing records, films, locates or reads contacts, so no string
        // may claim it does, and no code may need one.
        for key in ["NSMicrophoneUsageDescription", "NSCameraUsageDescription", "NSSpeechRecognitionUsageDescription",
                    "NSLocationWhenInUseUsageDescription", "NSContactsUsageDescription", "NSUserTrackingUsageDescription",
                    "NSFaceIDUsageDescription"] {
            XCTAssertFalse(pbx.contains(key), "\(key) is declared")
        }
        for api in ["AVAudioRecorder", "AVCaptureSession", "SFSpeechRecognizer", "AVSpeechSynthesizer", "CLLocationManager",
                    "CNContactStore", "ATTrackingManager", "LAContext", "UIImagePickerController"] {
            XCTAssertEqual(sourcesMentioning(api), [], "\(api) needs a usage string or to go")
        }
    }

    // MARK: Privacy manifest

    func testThePrivacyManifestDeclaresTheRequiredReasonAPIsTheCodeUses() throws {
        let manifest = try plist("JarvisApp/PrivacyInfo.xcprivacy")
        XCTAssertEqual(manifest["NSPrivacyTracking"] as? Bool, false)
        XCTAssertEqual((manifest["NSPrivacyTrackingDomains"] as? [String])?.count, 0)
        let declared = (manifest["NSPrivacyAccessedAPITypes"] as? [[String: Any]] ?? []).reduce(into: [String: [String]]()) {
            $0[$1["NSPrivacyAccessedAPIType"] as? String ?? ""] = $1["NSPrivacyAccessedAPITypeReasons"] as? [String]
        }
        XCTAssertEqual(declared["NSPrivacyAccessedAPICategoryUserDefaults"], ["CA92.1"])

        // Apple's required-reason categories, by a name that gives each away.
        let uses: [String: [String]] = [
            "NSPrivacyAccessedAPICategoryUserDefaults": ["UserDefaults"],
            "NSPrivacyAccessedAPICategoryFileTimestamp": [
                "creationDate", "modificationDate", "contentModificationDateKey", "creationDateKey", "getattrlist(", "fstat(", "lstat(",
            ],
            "NSPrivacyAccessedAPICategorySystemBootTime": ["systemUptime", "mach_absolute_time"],
            "NSPrivacyAccessedAPICategoryDiskSpace": [
                "volumeAvailableCapacity", "systemFreeSize", "systemSize", "statfs(", "statvfs(",
            ],
            "NSPrivacyAccessedAPICategoryActiveKeyboards": ["activeInputModes"],
        ]
        var used: Set<String> = []
        for (category, names) in uses where names.contains(where: { !sourcesMentioning($0).isEmpty }) {
            used.insert(category)
        }
        XCTAssertEqual(used, Set(declared.keys), "the manifest and the code disagree")
        // Companion: the scan is not empty-handed. The app does use UserDefaults.
        XCTAssertTrue(used.contains("NSPrivacyAccessedAPICategoryUserDefaults"))
    }

    func testCollectedDataTypesAreAppFunctionalityOnly() throws {
        let manifest = try plist("JarvisApp/PrivacyInfo.xcprivacy")
        let rows = manifest["NSPrivacyCollectedDataTypes"] as? [[String: Any]] ?? []
        XCTAssertEqual(
            Set(rows.compactMap { $0["NSPrivacyCollectedDataType"] as? String }),
            ["NSPrivacyCollectedDataTypeName", "NSPrivacyCollectedDataTypeEmailAddress", "NSPrivacyCollectedDataTypeUserID",
             "NSPrivacyCollectedDataTypeOtherUserContent", "NSPrivacyCollectedDataTypePhotosorVideos"])
        for row in rows {
            XCTAssertEqual(row["NSPrivacyCollectedDataTypeTracking"] as? Bool, false)
            XCTAssertEqual(row["NSPrivacyCollectedDataTypeLinked"] as? Bool, true)
            XCTAssertEqual(row["NSPrivacyCollectedDataTypePurposes"] as? [String], ["NSPrivacyCollectedDataTypePurposeAppFunctionality"])
        }
    }

    // MARK: What the reviewer can tap

    func testNothingUnfinishedIsDrawn() {
        // The web's voice notes, read-aloud and browser take-over have no
        // screen on the phone. Their icons exist in JarvisKit's table (it is
        // the web's whole icon set); no screen may draw one.
        let table: Set<String> = ["IconPaths.swift"]
        for icon in ["Icon(.mic", "icon: .mic", "Icon(.speaker", "icon: .speaker", "icon: .speakerOff", "Icon(.globe", "icon: .globe"] {
            XCTAssertEqual(sourcesMentioning(icon, skipping: table), [], "\(icon) is drawn")
        }
        for words in ["Voice note", "Read aloud", "Take over", "Coming soon", "coming soon"] {
            XCTAssertEqual(sourcesMentioning("\"\(words)"), [], "\"\(words)…\" is on a screen")
        }
        // Companion: an icon that is drawn is found the same way.
        XCTAssertEqual(sourcesMentioning("icon: .stop", skipping: table), ["ChatScreen.swift"])
    }

    func testEverySignInButtonIsBehindWhatTheServerOffers() throws {
        let screen = try text("JarvisApp/Screens/SignInScreen.swift").filter { !$0.isWhitespace }
        XCTAssertTrue(screen.contains("ifchoices.google{JMButton(\"ContinuewithGoogle\""))
        XCTAssertTrue(screen.contains("ifchoices.apple{AppleSignInButton("))
        XCTAssertTrue(screen.contains("ifchoices.pinLink{link("))
        XCTAssertTrue(screen.contains("ifpinOpen&&choices.pin{"))
        // The screen decides nothing itself: what is offered is read through
        // SignInChoices (JarvisKit), which DemoTenantSignInTests checks against
        // the demo tenant's own answer.
        XCTAssertTrue(screen.contains("privatevarchoices:SignInChoices{SignInChoices(methods)}"))
        for direct in ["methods.google", "methods.apple", "methods.pin", "methods.passphrase"] {
            XCTAssertFalse(screen.contains(direct), "\(direct) is read past SignInChoices")
        }
        // Each button is drawn once, so the checks above cover every one.
        for title in ["\"ContinuewithGoogle\"", "AppleSignInButton(", "\"SigninwithPIN\""] {
            XCTAssertEqual(screen.components(separatedBy: title).count - 1, 1, title)
        }
        // No control for the operator passphrase: no secure field but the PIN's.
        XCTAssertEqual(screen.components(separatedBy: "JMField(").count - 1, 1)
        XCTAssertTrue(screen.contains("JMField(\"PIN\""))
    }

    func testThePrivacyPolicyIsLinkedBeforeAndAfterSignIn() {
        XCTAssertEqual(
            sourcesMentioning("AppLinks.privacyPolicy", skipping: ["Models.swift"]),
            ["PhoneSettings.swift", "RootView.swift", "SignInScreen.swift"])
    }

    func testAppleSignInUsesTheSystemButtonAndAsksOnlyForTheEmail() throws {
        let platform = try text("JarvisApp/Platform/Platform.swift")
        XCTAssertTrue(platform.contains("ASAuthorizationAppleIDButton(authorizationButtonType: .continue"))
        XCTAssertTrue(platform.contains("request.requestedScopes = [.email]"))
        XCTAssertTrue(platform.contains("request.nonce = requestNonce"))
        XCTAssertFalse(platform.contains(".fullName"))
    }

    // MARK: The submission notes

    func testTheSubmissionNotesSayWhatTheBuildSays() throws {
        let notes = try String(contentsOf: Self.ios.appendingPathComponent("APP_STORE.md"), encoding: .utf8)
        let config = try text("Config/Signing.xcconfig")
        let pbx = try text("JarvisApp.xcodeproj/project.pbxproj")
        let team = try XCTUnwrap(settings(config, "DEVELOPMENT_TEAM").first)
        let bundle = try XCTUnwrap(settings(config, "PRODUCT_BUNDLE_IDENTIFIER").first)
        let version = try XCTUnwrap(settings(pbx, "MARKETING_VERSION").first)
        XCTAssertTrue(notes.contains("| Apple team ID | `\(team)` |"))
        XCTAssertTrue(notes.contains("| Bundle ID | `\(bundle)` "))
        XCTAssertTrue(notes.contains("| Version / build | \(version) / "))
        // Two names: the store's, and the one under the icon.
        let display = try XCTUnwrap(settings(pbx, "INFOPLIST_KEY_CFBundleDisplayName").first)
        XCTAssertEqual(display, "Jarvis")
        XCTAssertTrue(notes.contains("| App Store name | Jarvis for Teams |"))
        XCTAssertTrue(notes.contains("| Name on the home screen | \(display) "))
        XCTAssertTrue(notes.contains("\nJarvis for Teams is the iPhone app"), "the reviewer notes open with the store name")
        XCTAssertTrue(notes.contains("ios/JarvisApp/Config/Signing.xcconfig"))
        // The address the app opens is the one the notes give App Store Connect.
        let models = try String(
            contentsOf: Self.ios.appendingPathComponent("JarvisKit/Sources/JarvisKit/Models.swift"), encoding: .utf8)
        XCTAssertTrue(models.contains("privacyPolicy = URL(string: \"https://yamin.io/privacy\")!"))
        XCTAssertTrue(notes.contains("**Privacy policy URL:** `https://yamin.io/privacy`"))
        // The notes hold a template, never a login.
        XCTAssertTrue(notes.contains("[PIN]"))
        XCTAssertNil(notes.range(of: "[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}", options: .regularExpression))
    }

    // MARK: Icon

    func testTheAppIconIsOne1024SquareWithNoAlpha() throws {
        let folder = "JarvisApp/Assets.xcassets/AppIcon.appiconset/"
        let png = [UInt8](try Data(contentsOf: Self.project.appendingPathComponent(folder + "AppIcon-1024.png")))
        XCTAssertEqual(Array(png[0..<8]), [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
        func be(_ at: Int) -> Int { png[at..<at + 4].reduce(0) { $0 << 8 | Int($1) } }
        XCTAssertEqual(be(16), 1024)
        XCTAssertEqual(be(20), 1024)
        // Colour type 2 is RGB. 4 and 6 carry alpha, which App Store Connect refuses.
        XCTAssertEqual(png[25], 2)
        XCTAssertFalse(String(decoding: png, as: UTF8.self).contains("tRNS"))
        let contents = try text(folder + "Contents.json")
        XCTAssertTrue(contents.contains("\"size\" : \"1024x1024\""))
        XCTAssertTrue(contents.contains("\"platform\" : \"ios\""))
    }
}
