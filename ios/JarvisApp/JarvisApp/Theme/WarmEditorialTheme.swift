import SwiftUI
import JarvisKit

// Concept A — Warm Editorial, light only.
//
// Surfaces, type and spacing follow the approved mock: ivory canvas, white
// cards, hairline borders, editorial serif headings, a solid pill dock.
// Accents are the midnight navy sampled from the app icon
// (AppIcon-1024.png, every corner and the flat background: #101C38).
//   fill #101C38, pressed #0C152A (that navy at 75%, 25% toward black),
//   on-accent #FFFFFF, text #101C38, soft wash 12%.
// No Liquid Glass, no frosted blur, no dark canvas.

enum WarmEditorial {
    static let canvas = Color(hex: 0xF6F1E9)
    static let surface = Color(hex: 0xFFFDF9)
    static let stone = Color(hex: 0xE9E0D1)
    static let stoneSoft = Color(hex: 0xEFE8DC)
    static let ink = Color(hex: 0x2A2823)
    static let taupe = Color(hex: 0x7A7367)
    static let taupeLight = Color(hex: 0x9A9285)
    static let border = Color(hex: 0x2A2823, alpha: 0.09)
    static let borderStrong = Color(hex: 0x2A2823, alpha: 0.14)
    /// Logo navy, sampled from AppIcon-1024.png.
    static let blue = Color(hex: 0x101C38)
    /// Same navy mixed 25% toward black: 16,28,56 × 0.75 → #0C152A.
    static let bluePressed = Color(hex: 0x0C152A)
    /// Ink on the navy fill.
    static let onBlue = Color(hex: 0xFFFFFF)
    /// 12% wash of the logo navy, for chips and quiet highlights.
    static let blueSoft = Color(hex: 0x101C38, alpha: 0.12)
    /// Navy text on the ivory canvas and on the soft wash.
    static let blueSoftText = Color(hex: 0x101C38)
    /// --jm-error
    static let error = Color(hex: 0xEF4444)

    static func serif(_ size: CGFloat, weight: Font.Weight = .medium) -> Font {
        .system(size: size, weight: weight, design: .serif)
    }

    static func sans(_ size: CGFloat, weight: Font.Weight = .regular) -> Font {
        .system(size: size, weight: weight)
    }

    /// The host's first label, uppercased, for the team tag. "jarvis.example" → "JARVIS".
    static func teamTag(host: String?) -> String {
        let label = (host ?? "").split(separator: ".").first.map(String.init) ?? ""
        return label.isEmpty ? "YAMIN" : label.uppercased()
    }
}

extension View {
    /// A solid warm card: white surface, hairline, no blur.
    func warmCard(radius: CGFloat = 16) -> some View {
        background(WarmEditorial.surface, in: RoundedRectangle(cornerRadius: radius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .strokeBorder(WarmEditorial.border, lineWidth: 1))
    }
}

/// The four-point mark on Connect and Sign In, in the brand blue.
struct WarmMark: View {
    var size: CGFloat = 18

    var body: some View {
        Image(systemName: "sparkle")
            .font(.system(size: size, weight: .regular))
            .foregroundStyle(WarmEditorial.blue)
            .accessibilityHidden(true)
    }
}

/// Top-left initials, the Concept A "SH" control. Opens account, channels, and more.
struct WarmAvatarButton: View {
    @EnvironmentObject private var model: AppModel
    var action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(Wording.initials(model.session?.displayName))
                .font(WarmEditorial.sans(11, weight: .semibold))
                .tracking(0.4)
                .foregroundStyle(WarmEditorial.ink)
                .frame(width: 34, height: 34)
                .background(WarmEditorial.surface, in: Circle())
                .overlay(Circle().strokeBorder(WarmEditorial.borderStrong, lineWidth: 1))
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityLabel("Account and channels")
    }
}

/// Top-right team tag. Tapping it opens the channel list.
struct WarmTeamTag: View {
    var title: String
    var action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(WarmEditorial.sans(11, weight: .medium))
                .tracking(0.9)
                .foregroundStyle(WarmEditorial.taupeLight)
                .lineLimit(1)
                .frame(minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityLabel("Channels")
    }
}

enum WarmTab: String, Identifiable, Equatable {
    case tasks, leads, ask, channels, approvals

    var id: String { rawValue }

    var label: String {
        switch self {
        case .tasks: return "Tasks"
        case .leads: return "Leads"
        case .ask: return "Ask"
        case .channels: return "Channels"
        case .approvals: return "Approvals"
        }
    }

    /// SF Symbols that exist on iOS 17.
    var symbol: String {
        switch self {
        case .tasks: return "checkmark.square"
        case .leads: return "person"
        case .ask: return "bubble.left"
        case .channels: return "bubble.left.and.bubble.right"
        case .approvals: return "doc.text"
        }
    }
}

/// The floating pill dock. Solid surface and a hairline: no material, no blur.
struct WarmDock: View {
    var tabs: [WarmTab]
    var selected: WarmTab?
    var approvalCount: Int
    var channelCount: Int = 0
    var onSelect: (WarmTab) -> Void

    var body: some View {
        HStack(spacing: 0) {
            ForEach(tabs) { tab in
                if tab == .ask {
                    askButton(selected: selected == .ask)
                } else {
                    tabButton(tab)
                }
            }
        }
        .padding(.horizontal, 6)
        .frame(height: 62)
        .background(WarmEditorial.surface, in: Capsule())
        .overlay(Capsule().strokeBorder(WarmEditorial.borderStrong, lineWidth: 1))
        .shadow(color: Color(hex: 0x2A2823, alpha: 0.10), radius: 14, x: 0, y: 8)
        .padding(.horizontal, 14)
        .padding(.top, 6)
        .padding(.bottom, 8)
        .background(WarmEditorial.canvas)
    }

    private func tabButton(_ tab: WarmTab) -> some View {
        let on = selected == tab
        return Button { onSelect(tab) } label: {
            VStack(spacing: 3) {
                ZStack(alignment: .topTrailing) {
                    Image(systemName: tab.symbol)
                        .font(.system(size: 18, weight: on ? .semibold : .regular))
                        .frame(width: 24, height: 22)
                    if let badge = tabBadge(tab) {
                        Text(badge > 99 ? "99" : "\(badge)")
                            .font(WarmEditorial.sans(10, weight: .semibold))
                            .monospacedDigit()
                            .foregroundStyle(WarmEditorial.onBlue)
                            .padding(.horizontal, 4)
                            .frame(minWidth: 16, minHeight: 16)
                            .background(WarmEditorial.blue, in: Capsule())
                            .overlay(Capsule().strokeBorder(WarmEditorial.surface, lineWidth: 1.5))
                            .offset(x: 10, y: -6)
                    }
                }
                Text(tab.label)
                    .font(WarmEditorial.sans(10, weight: on ? .semibold : .medium))
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)
            }
            .foregroundStyle(on ? WarmEditorial.ink : WarmEditorial.taupe)
            .frame(maxWidth: .infinity)
            .frame(height: 52)
            .contentShape(Rectangle())
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityLabel(tabAccessibility(tab))
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private func tabBadge(_ tab: WarmTab) -> Int? {
        if tab == .approvals && approvalCount > 0 { return approvalCount }
        if tab == .channels && channelCount > 0 { return channelCount }
        return nil
    }

    private func tabAccessibility(_ tab: WarmTab) -> String {
        if tab == .approvals && approvalCount > 0 {
            return "Approvals, \(approvalCount) waiting"
        }
        if tab == .channels && channelCount > 0 {
            return "Channels, \(channelCount) unread"
        }
        return tab.label
    }

    private func askButton(selected: Bool) -> some View {
        Button { onSelect(.ask) } label: {
            VStack(spacing: 2) {
                Image(systemName: WarmTab.ask.symbol)
                    .font(.system(size: 18, weight: .medium))
                    .foregroundStyle(selected ? WarmEditorial.onBlue : WarmEditorial.ink)
                    .frame(width: 46, height: 46)
                    .background(selected ? WarmEditorial.blue : WarmEditorial.surface, in: Circle())
                    .overlay(Circle().strokeBorder(selected ? WarmEditorial.blue : WarmEditorial.borderStrong, lineWidth: 1))
                    .shadow(
                        color: Color(hex: selected ? 0x101C38 : 0x2A2823, alpha: selected ? 0.28 : 0.12),
                        radius: 8, x: 0, y: 4)
                    .offset(y: -10)
                Text("Ask")
                    .font(WarmEditorial.sans(11, weight: selected ? .semibold : .medium))
                    .foregroundStyle(WarmEditorial.ink)
                    .offset(y: -6)
            }
            .frame(maxWidth: .infinity)
            .contentShape(Rectangle())
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityLabel("Ask Yamin")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}
