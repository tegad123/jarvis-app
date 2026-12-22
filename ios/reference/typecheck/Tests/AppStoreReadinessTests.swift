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

        let share = try text("Config/ShareExtension.xcconfig")
        XCTAssertEqual(settings(share, "DEVELOPMENT_TEAM"), ["HN5S652G6D"])
        XCTAssertEqual(settings(share, "PRODUCT_BUNDLE_IDENTIFIER"), ["com.34dev.jarvis.ShareExtension"])
        XCTAssertEqual(settings(share, "CODE_SIGN_STYLE"), ["Automatic"])
        XCTAssertEqual(settings(share, "CODE_SIGN_ENTITLEMENTS"), ["Config/ShareExtension.entitlements"])

        // The project file must not repeat them: a target setting would win
        // over the xcconfig and the one obvious place would be a decoy.
        let pbx = try text("JarvisApp.xcodeproj/project.pbxproj")
        for key in ["DEVELOPMENT_TEAM", "PRODUCT_BUNDLE_IDENTIFIER", "CODE_SIGN_STYLE", "CODE_SIGN_ENTITLEMENTS",
                    "CODE_SIGN_IDENTITY", "PROVISIONING_PROFILE", "PROVISIONING_PROFILE_SPECIFIER"] {
            XCTAssertEqual(settings(pbx, key), [], "\(key) is set in project.pbxproj")
        }
        // Both configurations of the app target read the file.
        XCTAssertEqual(pbx.components(separatedBy: "baseConfigurationReference = E10000000000000000000001").count - 1, 2)
        XCTAssertEqual(pbx.components(separatedBy: "baseConfigurationReference = E40000000000000000000001").count - 1, 2)
        // Companion: the same reader does find a setting that is in the project file.
        XCTAssertEqual(settings(pbx, "TARGETED_DEVICE_FAMILY"), ["1", "1", "1", "1"])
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

    func testTheAppEntitlementsKeepPushAppleAndTheAppGroup() throws {
        let entitlements = try plist("Config/JarvisApp.entitlements")
        XCTAssertEqual(Set(entitlements.keys), [
            "aps-environment",
            "com.apple.developer.applesignin",
            "com.apple.security.application-groups",
        ])
        XCTAssertEqual(entitlements["com.apple.developer.applesignin"] as? [String], ["Default"])
        XCTAssertEqual(entitlements["aps-environment"] as? String, "development")
        XCTAssertEqual(entitlements["com.apple.security.application-groups"] as? [String], ["group.com.34dev.jarvis"])
        let share = try plist("Config/ShareExtension.entitlements")
        XCTAssertEqual(Array(share.keys), ["com.apple.security.application-groups"])
        XCTAssertEqual(share["com.apple.security.application-groups"] as? [String], ["group.com.34dev.jarvis"])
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
        XCTAssertEqual(versions.count, 4)
        XCTAssertEqual(Set(versions).count, 1, "Debug and Release disagree on the version")
        // Written the way the App Store Connect record writes it: 1.0.3.
        let parts = versions[0].split(separator: ".", omittingEmptySubsequences: false)
        XCTAssertTrue((2...3).contains(parts.count))
        XCTAssertTrue(parts.allSatisfy { Int($0) != nil })
        XCTAssertGreaterThanOrEqual(Int(parts[0]) ?? 0, 1, "the App Store version starts at 1.0")
        let builds = settings(pbx, "CURRENT_PROJECT_VERSION")
        XCTAssertEqual(builds.count, 4)
        XCTAssertTrue(builds.allSatisfy { (Int($0) ?? 0) >= 1 })
        // HTTPS and the Keychain only: no export paperwork per upload.
        XCTAssertEqual(settings(pbx, "INFOPLIST_KEY_ITSAppUsesNonExemptEncryption"), ["NO", "NO"])
        XCTAssertEqual(settings(pbx, "INFOPLIST_KEY_CFBundleDisplayName"), ["Yamin", "Yamin"])
        XCTAssertEqual(settings(pbx, "INFOPLIST_KEY_CFBundleName"), ["Yamin", "Yamin"])
        XCTAssertEqual(settings(pbx, "CURRENT_PROJECT_VERSION"), ["13", "13", "13", "13"])
        XCTAssertEqual(settings(pbx, "MARKETING_VERSION"), ["1.0.3", "1.0.3", "1.0.3", "1.0.3"])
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
        // The screen decides nothing itself: what is offered is read through
        // SignInChoices (JarvisKit), which DemoTenantSignInTests checks against
        // the demo tenant's own answer.
        XCTAssertTrue(screen.contains("privatevarchoices:SignInChoices{SignInChoices(methods)}"))
        for direct in ["methods.google", "methods.apple", "methods.passphrase"] {
            XCTAssertFalse(screen.contains(direct), "\(direct) is read past SignInChoices")
        }
        // Each button is drawn once, so the checks above cover every one.
        for title in ["\"ContinuewithGoogle\"", "AppleSignInButton("] {
            XCTAssertEqual(screen.components(separatedBy: title).count - 1, 1, title)
        }
        // Google and Apple are the only ways in: the screen has nothing to
        // type into, so no control for the operator passphrase or any other
        // secret.
        for field in ["JMField(", "TextField(", "SecureField("] {
            XCTAssertEqual(screen.components(separatedBy: field).count - 1, 0, field)
        }
        // Companion: the same count does find a field on a screen that has one.
        let connect = try text("JarvisApp/Screens/RootView.swift").filter { !$0.isWhitespace }
        XCTAssertEqual(connect.components(separatedBy: "JMField(").count - 1, 1)
        XCTAssertTrue(screen.contains("Text(\"Yamin\")"))
        XCTAssertTrue(connect.contains("Text(\"Yamin\")"))
        XCTAssertTrue(connect.contains("Enteryourteam’sYaminaddresstocontinue."))
        XCTAssertTrue(connect.contains("ThisphonetalkstooneYaminatatime."))
    }

    func testADeletionIsConfirmedWithAFreshSignInAndOnlyWhereTheServerHasOne() throws {
        let settings = try text("JarvisApp/Screens/PhoneSettings.swift").filter { !$0.isWhitespace }
        // Each confirm button is behind ConfirmChoices (JarvisKit), and drawn once.
        XCTAssertTrue(settings.contains("ifchoices.google{JMButton(ConfirmWording.google)"))
        XCTAssertTrue(settings.contains("ifchoices.apple{JMButton(ConfirmWording.apple)"))
        for title in ["ConfirmWording.google)", "ConfirmWording.apple)"] {
            XCTAssertEqual(settings.components(separatedBy: title).count - 1, 1, title)
        }
        // Both deletions go through the fresh sign-in first, and each has
        // exactly one way to reach the server per kind of confirmation.
        XCTAssertEqual(settings.components(separatedBy: "model.freshSignIn(with:way,for:").count - 1, 2)
        for call in ["deleteOwnAccount(google:", "deleteOwnAccount(apple:", "deleteTeam(google:", "deleteTeam(apple:"] {
            XCTAssertEqual(settings.components(separatedBy: call).count - 1, 1, call)
        }
        // The team's buttons wait for the typed phrase and the nonce.
        XCTAssertTrue(settings.contains("disabled:busy||(impact.nonce??\"\").isEmpty||typed!=impact.phrase"))

        // The Google confirmation opens as a private sheet, and only there.
        let model = try text("JarvisApp/JarvisApp.swift").filter { !$0.isWhitespace }
        XCTAssertEqual(model.components(separatedBy: "ephemeral:true").count - 1, 2)
        XCTAssertEqual(model.components(separatedBy: "announceInterruption:false").count - 1, 1)
        XCTAssertTrue(model.contains("client.googleConfirmation(for:purpose)"))
        let platform = try text("JarvisApp/Platform/Platform.swift")
        XCTAssertTrue(platform.contains("session.prefersEphemeralWebBrowserSession = ephemeral"))
        XCTAssertTrue(platform.contains("callbackScheme: String, ephemeral: Bool = false"))
    }

    // MARK: Google and Apple are the only sign-ins

    /// What in `text` reads as a PIN shown to a person or sent to the
    /// server: the word itself, a `pin` label or JSON key, and the routes
    /// that signed a person in with one.
    ///
    /// One line is not a use. The server answers /api/auth/methods with
    /// `"pin": false` so that an older build can read the answer, and the
    /// preview fixtures are that answer copied out (reference/web/routes.mjs).
    /// So in `fixtures`, and only there, that line as the exporter writes it
    /// is passed over. A `true`, or the same line in any other file, is found.
    private func pinUses(in source: String, fixtures: Bool = false) -> [String] {
        var text = source
        if fixtures {
            text = source.components(separatedBy: "\n")
                .filter { $0.trimmingCharacters(in: .whitespaces) != "\"pin\": false," }
                .joined(separator: "\n")
        }
        var found: [String] = []
        for pattern in [#"\bPIN\b"#, #"\bpin\b"#] where text.range(of: pattern, options: .regularExpression) != nil {
            found.append(pattern)
        }
        for needle in ["\"pin\"", "/api/app/login", "/api/people", "/api/login"] where text.contains(needle) {
            found.append(needle)
        }
        return found
    }

    func testNoShippingSourceShowsOrSendsAPIN() {
        let sources = swiftSources()
        for (name, text) in sources {
            XCTAssertEqual(pinUses(in: text, fixtures: name == "PreviewFixtures.swift"), [], name)
        }
        // Companion: the scan read the files it is about.
        let names = Set(sources.map { $0.0 })
        for expected in ["SignInScreen.swift", "PhoneSettings.swift", "JarvisClient.swift", "Models.swift", "PreviewFixtures.swift"] {
            XCTAssertTrue(names.contains(expected), expected)
        }
    }

    func testThePINScanCanFire() {
        // The canary: each thing the scan looks for is reported when it is there.
        XCTAssertEqual(pinUses(in: #"Text("Enter your PIN to continue.")"#), [#"\bPIN\b"#])
        XCTAssertEqual(pinUses(in: #"let body = ["person_key": who, "pin": typed]"#), [#"\bpin\b"#, "\"pin\""])
        XCTAssertEqual(pinUses(in: "func login(personKey: String, pin: String)"), [#"\bpin\b"#])
        XCTAssertEqual(pinUses(in: #"send(method: "POST", path: "/api/app/login")"#), ["/api/app/login"])
        XCTAssertEqual(pinUses(in: #"send(method: "GET", path: "/api/people")"#), ["/api/people"])
        XCTAssertEqual(pinUses(in: #"send(method: "POST", path: "/api/login")"#), ["/api/login"])
        // And words that only contain the letters are left alone.
        XCTAssertEqual(pinUses(in: #"pinTimeZone() spinner pinned Pins "/api/app/exchange" "/api/team/directory""#), [])

        // The server's own "no" in the preview fixtures is passed over, and
        // nothing wider than that line is.
        let answer = "{\n \"pin\": false,\n \"passphrase\": true,\n \"google\": true\n}"
        XCTAssertEqual(pinUses(in: answer, fixtures: true), [])
        XCTAssertEqual(pinUses(in: answer), [#"\bpin\b"#, "\"pin\""])
        let offered = answer.replacingOccurrences(of: "false", with: "true")
        XCTAssertEqual(pinUses(in: offered, fixtures: true), [#"\bpin\b"#, "\"pin\""])
        XCTAssertEqual(pinUses(in: answer + "\n\"/api/people\": \"\"", fixtures: true), ["/api/people"])
        XCTAssertEqual(pinUses(in: #"{"pin": false, "person_key": "dana"}"#, fixtures: true), [#"\bpin\b"#, "\"pin\""])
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
        let build = try XCTUnwrap(settings(pbx, "CURRENT_PROJECT_VERSION").first)
        XCTAssertTrue(notes.contains("| Version / build | \(version) / \(build) "))
        // Two names: the store's, and the one under the icon.
        let display = try XCTUnwrap(settings(pbx, "INFOPLIST_KEY_CFBundleDisplayName").first)
        XCTAssertEqual(display, "Yamin")
        XCTAssertTrue(notes.contains("| App Store name | Yamin |"))
        XCTAssertTrue(notes.contains("| Name on the home screen | \(display) "))
        XCTAssertTrue(notes.contains("\nYamin is the iPhone app"), "the reviewer notes open with the store name")
        XCTAssertTrue(notes.contains("com.34dev.jarvis.ShareExtension"))
        XCTAssertTrue(notes.contains("group.com.34dev.jarvis"))
        XCTAssertTrue(notes.contains("ShareExtension.appex"))
        XCTAssertTrue(notes.contains("ios/JarvisApp/Config/Signing.xcconfig"))
        // The address the app opens is the one the notes give App Store Connect.
        let models = try String(
            contentsOf: Self.ios.appendingPathComponent("JarvisKit/Sources/JarvisKit/Models.swift"), encoding: .utf8)
        XCTAssertTrue(models.contains("privacyPolicy = URL(string: \"https://yamin.io/privacy\")!"))
        XCTAssertTrue(notes.contains("**Privacy policy URL:** `https://yamin.io/privacy`"))
    }

    func testTheChannelMentionAPersonSeesIsYamin() throws {
        let chat = try text("JarvisApp/Screens/ChatScreen.swift")
        let settings = try text("JarvisApp/Screens/SettingsScreen.swift")
        let shell = try text("JarvisApp/Screens/ShellView.swift")
        let fixtures = try String(
            contentsOf: Self.ios.appendingPathComponent("JarvisKit/Sources/JarvisKit/PreviewFixtures.swift"), encoding: .utf8)
        XCTAssertTrue(chat.contains("Message \\(title) · @yamin to ask Yamin"))
        XCTAssertTrue(chat.contains("Type @yamin when you want Yamin to answer."))
        XCTAssertTrue(chat.contains("name: \"yamin\""))
        XCTAssertTrue(chat.contains("callNames: [String] = [\"yamin\"]"))
        let shell = try text("JarvisApp/Screens/ShellView.swift")
        // The fallback call-name list lives on the shell, which loads the
        // server's names; ChatScreen only defaults to yamin.
        XCTAssertTrue(shell.contains("[\"yamin\", \"jarvis\", \"assistant\"]"))
        XCTAssertFalse(chat.contains("@jarvis"))
        XCTAssertTrue(settings.contains("Only when someone types @yamin"))
        XCTAssertFalse(settings.contains("@jarvis"))
        XCTAssertTrue(fixtures.contains("\"@yamin when is the inspection window?\""))
        XCTAssertFalse(fixtures.contains("@jarvis"))
        // The list row's id stays the internal key. A companion: the same
        // screen still has that key, so this scan can tell a rename from a deletion.
        XCTAssertTrue(chat.contains("id: \"jarvis\""))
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

    // MARK: Share Extension

    func testTheShareExtensionDeclaresABoundedActivationRuleAndTheYaminScheme() throws {
        let shareInfo = try plist("Config/ShareExtension-Info.plist")
        XCTAssertEqual(shareInfo["CFBundleDisplayName"] as? String, "Yamin")
        let extensionDict = try XCTUnwrap(shareInfo["NSExtension"] as? [String: Any])
        XCTAssertEqual(extensionDict["NSExtensionPointIdentifier"] as? String, "com.apple.share-services")
        let attributes = try XCTUnwrap(extensionDict["NSExtensionAttributes"] as? [String: Any])
        let rule = try XCTUnwrap(attributes["NSExtensionActivationRule"] as? [String: Any])
        XCTAssertEqual(rule["NSExtensionActivationSupportsWebURLWithMaxCount"] as? Int, 1)
        XCTAssertEqual(rule["NSExtensionActivationSupportsText"] as? Bool, true)
        XCTAssertEqual(rule["NSExtensionActivationSupportsImageWithMaxCount"] as? Int, 5)
        let raw = try text("Config/ShareExtension-Info.plist")
        XCTAssertFalse(raw.contains("TRUEPREDICATE"))
        let pbx = try text("JarvisApp.xcodeproj/project.pbxproj")
        XCTAssertEqual(settings(pbx, "ASSETCATALOG_COMPILER_APPICON_NAME"), ["AppIcon", "AppIcon", "AppIcon", "AppIcon"])
        XCTAssertTrue(pbx.contains("Assets.xcassets in Resources"))
        XCTAssertTrue(pbx.contains("path = JarvisApp/Assets.xcassets"))

        let appInfo = try plist("Config/JarvisApp-Info.plist")
        let types = try XCTUnwrap(appInfo["CFBundleURLTypes"] as? [[String: Any]])
        let schemes = types.flatMap { $0["CFBundleURLSchemes"] as? [String] ?? [] }
        XCTAssertTrue(schemes.contains("jarvis"), "the sign-in callback scheme stays registered")
        XCTAssertTrue(schemes.contains("yamin"))
        // Companion: a scheme the app does not use is not listed.
        XCTAssertFalse(schemes.contains("https"))
    }
}
