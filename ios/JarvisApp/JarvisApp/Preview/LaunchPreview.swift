#if DEBUG
import SwiftUI
import JarvisKit

/// Debug builds only: `-JarvisPreview <nn>` on the launch line opens the
/// app on that numbered #Preview instead of on its own first screen, so the
/// simulator can be photographed next to ios/reference/web/screens without a
/// tenant to sign in to:
///
///     xcrun simctl launch booted com.34dev.jarvis -JarvisPreview 19
///
/// The numbers are the ones in Previews.swift, and each case here is that
/// preview's body. Release builds have neither this file nor the argument.
@MainActor
enum LaunchPreview {
    static var name: String? { UserDefaults.standard.string(forKey: "JarvisPreview") }

    @ViewBuilder static func view(_ name: String) -> some View {
        switch name {
        case "00": Stage(.signedOut, connected: false) { ConnectScreen() }
        case "01": Stage(.signedOut) { SignInScreen() }
        case "04": Stage { ShellView() }
        case "04b": Stage { ShellView(menu: true) }
        case "04c": Stage(.crowded, light: true) { ShellView(menu: true, revealListEnd: true) }
        case "05":
            Stage {
                SheetStage {
                    NewChannelSheet(
                        mode: .create, categories: [SelectOption(value: "cat-listings", label: "Listings")],
                        busy: false, error: nil, onSubmit: { _, _ in }, onClose: {})
                }
            }
        case "05b":
            Stage {
                SheetStage {
                    CategorySheet(
                        mode: .new, categories: [], busy: false, error: nil,
                        onSave: { _ in }, onDelete: {}, onClose: {})
                }
            }
        case "06": Stage { ShellView(route: .thread("direct-dana")) }
        case "06b": Stage(.empty) { ShellView(route: .thread("direct-dana")) }
        case "07": Stage { ShellView(route: .thread("ch-alder")) }
        case "08":
            Stage {
                SheetStage {
                    MembersSheet(
                        channelName: "128 Alder Ave", members: ["dana", "omar"], people: previewPeople,
                        personKey: "dana", canManage: true, busy: false, error: nil,
                        onAdd: { _ in }, onRemove: { _ in }, onClose: {})
                }
            }
        case "09": Stage { ShellView(route: .thread("ch-marsh")) }
        case "09b": Stage { SheetStage { ConsentSheet(onAllow: {}, onClose: {}) } }
        case "10": Stage { ShellView(route: .nav(.feed)) }
        case "11": Stage { ShellView(route: .nav(.approvals)) }
        case "12": Stage { ShellView(route: .nav(.inbox)) }
        case "12b": Stage { ShellView(route: .nav(.channels)) }
        case "13": Stage { ShellView(route: .nav(.tasks)) }
        case "14": Stage { TasksScreen(people: previewPeople, composing: true) }
        case "15": Stage { ShellView(route: .nav(.leads)) }
        case "16": Stage { LeadsScreen(people: previewPeople, composing: true) }
        case "17": Stage { LeadsScreen(people: previewPeople, open: "ld-1") }
        case "19": Stage { ShellView(route: .nav(.settings)) }
        case "19m": Stage(.member) { ShellView(route: .nav(.settings)) }
        case "20": Stage(light: true) { ShellView() }
        case "21": Stage(light: true) { ShellView(route: .thread("direct-dana")) }
        case "22": Stage(light: true) { ShellView(route: .nav(.leads)) }
        case "22b": Stage(light: true) { ShellView(route: .nav(.settings)) }
        case "23": Stage(.member) { ShellView() }
        case "23b": Stage(.member) { ShellView(route: .nav(.channels)) }
        case "23c": Stage(.member) { ShellView(menu: true) }
        default:
            // Never another screen in its place: a picture of the wrong
            // screen would pass for the one that was asked for.
            Stage {
                EmptyState(
                    icon: nil, title: "No preview is named “\(name)”",
                    text: "The names are the numbers in Preview/Previews.swift, such as 04 or 22b.")
            }
        }
    }
}
#endif
