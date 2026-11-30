import SwiftUI

// Chat-first tokens from ios/design/chat-first/DESIGN_NOTES.md.
// The Jarvis Mono scale (JM, Geist) stays for the bubble wrap measurements.

extension Color {
    static let cfBg = Color.jm(dark: 0x0A0A0A, light: 0xFFFFFF)
    static let cfSf = Color.jm(dark: 0x161616, light: 0xF4F4F4)
    static let cfRs = Color.jm(dark: 0x222222, light: 0xE9E9E9)
    static let cfBd = Color.jm(dark: 0x2C2C2C, light: 0xE0E0E0)
    static let cfFg = Color.jm(dark: 0xF5F5F5, light: 0x0D0D0D)
    static let cfF2 = Color.jm(dark: 0xA6A6A6, light: 0x5D5D5D)
    static let cfF3 = Color.jm(dark: 0x8C8C8C, light: 0x6B6B6B)
    static let cfAc = Color.jm(dark: 0x2563EB, light: 0x1D4ED8)
    static let cfOn = Color.jm(dark: 0xFFFFFF, light: 0xFFFFFF)
    static let cfOk = Color.jm(dark: 0x4ADE80, light: 0x15803D)
    static let cfWn = Color.jm(dark: 0xFBBF24, light: 0xB45309)
    static let cfDg = Color.jm(dark: 0xF87171, light: 0xDC2626)
    static let cfScrim = Color.jm(dark: 0x000000, light: 0x000000, darkAlpha: 0.60, lightAlpha: 0.35)
    static let cfHot = Color.jm(dark: 0xF87171, light: 0xDC2626)
    static let cfWarm = Color.jm(dark: 0xFBBF24, light: 0xB45309)
    static let cfCold = Color.jm(dark: 0x7AA7FF, light: 0x1D4ED8)
}

enum CFType {
    static func font(_ size: CGFloat, _ weight: Font.Weight) -> Font {
        .system(size: size, weight: weight)
    }
}

/// A 24-unit icon from the chat-first path table. Filled marks (the sparkle)
/// use fill; everything else is a 1.8 stroke unless a screen asks otherwise.
struct CFIcon: View {
    enum Name {
        case sparkle, menu, compose, plus, send, mail, calendar, search
        case checkCircle, inbox, tasks, person, clock, more, back, members
        case copy, retry, chevronRight, chevronDown, arrowRight, folder, filters, check, warning
    }

    var name: Name
    var size: CGFloat = 22
    var weight: CGFloat = 1.8
    var filled = false

    var body: some View {
        Group {
            if filled || name == .sparkle {
                CFShape(name: name).fill(Color.primary)
            } else {
                CFShape(name: name)
                    .stroke(style: StrokeStyle(lineWidth: weight, lineCap: .round, lineJoin: .round))
            }
        }
        .frame(width: size, height: size)
        .foregroundStyle(Color.primary)
    }
}

private struct CFShape: Shape {
    var name: CFIcon.Name

    func path(in rect: CGRect) -> Path {
        let scale = min(rect.width, rect.height) / 24
        let ox = rect.minX + (rect.width - 24 * scale) / 2
        let oy = rect.minY + (rect.height - 24 * scale) / 2
        return CFShape.svg(CFShape.specs[name] ?? "", scale: scale, ox: ox, oy: oy)
    }

    private static let specs: [CFIcon.Name: String] = [
        .sparkle: "M12 2c.6 5.2 4.8 9.4 10 10-5.2.6-9.4 4.8-10 10-.6-5.2-4.8-9.4-10-10 5.2-.6 9.4-4.8 10-10z",
        .menu: "M4 8h16M4 16h10",
        .compose: "M12 20h9M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z",
        .plus: "M12 5v14M5 12h14",
        .send: "M12 19V5M5 12l7-7 7 7",
        .mail: "M3 6h18v12H3zM3 7l9 6 9-6",
        .calendar: "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4",
        .search: "M11 19a8 8 0 100-16 8 8 0 000 16zM21 21l-4-4",
        .checkCircle: "M12 21a9 9 0 100-18 9 9 0 000 18zM8 12l3 3 5-6",
        .inbox: "M3 13l3-8h12l3 8v6H3zM3 13h5l1 3h6l1-3h5",
        .tasks: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
        .person: "M12 12a4 4 0 100-8 4 4 0 000 8zM4 21a8 8 0 0116 0",
        .clock: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 7v5l3 2",
        .more: "M5 12h.01M12 12h.01M19 12h.01",
        .back: "M15 5l-7 7 7 7",
        .members: "M9 11a3 3 0 100-6 3 3 0 000 6zM3 20a6 6 0 0112 0M17 11a3 3 0 100-6M21 20a6 6 0 00-3-5",
        .copy: "M9 9h11v11H9zM5 15H4V4h11v1",
        .retry: "M20 12a8 8 0 11-2.3-5.7M20 4v5h-5",
        .chevronRight: "M9 5l7 7-7 7",
        .chevronDown: "M6 9l6 6 6-6",
        .arrowRight: "M5 12h14M13 6l6 6-6 6",
        .folder: "M3 6h6l2 2h10v11H3z",
        .filters: "M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4",
        .check: "M5 12l5 5L20 7",
        .warning: "M12 4l9 16H3zM12 10v4M12 17h.01",
    ]

    /// The subset of SVG path data the mockup icons use.
    static func svg(_ d: String, scale: CGFloat = 1, ox: CGFloat = 0, oy: CGFloat = 0) -> Path {
        var path = Path()
        var i = d.startIndex
        var command: Character = "M"
        var current = CGPoint.zero
        var start = CGPoint.zero
        func number() -> CGFloat? {
            while i < d.endIndex, d[i] == " " || d[i] == "," { i = d.index(after: i) }
            guard i < d.endIndex else { return nil }
            let sign: CGFloat = d[i] == "-" ? -1 : 1
            if d[i] == "-" || d[i] == "+" { i = d.index(after: i) }
            var saw = false
            var value: CGFloat = 0
            while i < d.endIndex, d[i].isNumber {
                saw = true
                value = value * 10 + CGFloat(d[i].wholeNumberValue ?? 0)
                i = d.index(after: i)
            }
            if i < d.endIndex, d[i] == "." {
                i = d.index(after: i)
                var place: CGFloat = 0.1
                while i < d.endIndex, d[i].isNumber {
                    saw = true
                    value += CGFloat(d[i].wholeNumberValue ?? 0) * place
                    place *= 0.1
                    i = d.index(after: i)
                }
            }
            return saw ? sign * value : nil
        }
        func mapped(_ point: CGPoint) -> CGPoint {
            CGPoint(x: ox + point.x * scale, y: oy + point.y * scale)
        }
        func point(relative: Bool) -> CGPoint? {
            guard let x = number(), let y = number() else { return nil }
            return relative ? CGPoint(x: current.x + x, y: current.y + y) : CGPoint(x: x, y: y)
        }
        while i < d.endIndex {
            let ch = d[i]
            if ch.isLetter {
                command = ch
                i = d.index(after: i)
            }
            switch command {
            case "M", "m":
                guard let p = point(relative: command == "m") else { return path }
                path.move(to: mapped(p))
                current = p
                start = p
                command = command == "m" ? "l" : "L"
            case "L", "l":
                guard let p = point(relative: command == "l") else { return path }
                path.addLine(to: mapped(p))
                current = p
            case "H", "h":
                guard let x = number() else { return path }
                current.x = command == "h" ? current.x + x : x
                path.addLine(to: mapped(current))
            case "V", "v":
                guard let y = number() else { return path }
                current.y = command == "v" ? current.y + y : y
                path.addLine(to: mapped(current))
            case "C", "c":
                let relative = command == "c"
                guard let c1 = point(relative: relative), let c2 = point(relative: relative), let end = point(relative: relative) else { return path }
                path.addCurve(to: mapped(end), control1: mapped(c1), control2: mapped(c2))
                current = end
            case "A", "a":
                // Endpoint of the arc. The radii make a circle; a line keeps the stroke readable.
                _ = number(); _ = number(); _ = number(); _ = number(); _ = number()
                guard let end = point(relative: command == "a") else { return path }
                path.addLine(to: mapped(end))
                current = end
            case "Z", "z":
                path.closeSubpath()
                current = start
            default:
                i = d.index(after: i)
            }
        }
        return path
    }
}

struct CFIconButton: View {
    var name: CFIcon.Name
    var label: String
    var size: CGFloat = 22
    var filled = false
    var action: () -> Void

    var body: some View {
        Button(action: action) {
            CFIcon(name: name, size: size, filled: filled)
                .foregroundStyle(Color.cfFg)
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityLabel(label)
    }
}

/// The chat-first bar: 44pt side buttons, 17/600 title or 16/600 plus a 12pt subtitle.
struct CFBar<Trailing: View>: View {
    var title: String
    var subtitle: String?
    var titleTracking: CGFloat = 0
    var hairline = false
    var leading: CFIcon.Name = .menu
    var leadingLabel = "Menu"
    var onLeading: () -> Void
    @ViewBuilder var trailing: () -> Trailing

    var body: some View {
        HStack(spacing: 0) {
            CFIconButton(name: leading, label: leadingLabel, action: onLeading)
            VStack(spacing: 0) {
                Text(title)
                    .font(CFType.font(subtitle == nil ? 17 : 16, .semibold))
                    .tracking(titleTracking)
                    .foregroundStyle(Color.cfFg)
                    .lineLimit(1)
                if let subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .font(CFType.font(12, .regular))
                        .foregroundStyle(Color.cfF2)
                        .lineLimit(1)
                }
            }
            .frame(maxWidth: .infinity)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isHeader)
            trailing()
        }
        .padding(.horizontal, 8)
        .padding(.bottom, hairline ? 8 : 0)
        .overlay(alignment: .bottom) {
            if hairline { Rectangle().fill(Color.cfBd).frame(height: 1) }
        }
    }
}

extension CFBar where Trailing == EmptyView {
    init(title: String, subtitle: String? = nil, titleTracking: CGFloat = 0, hairline: Bool = false,
         leading: CFIcon.Name = .menu, leadingLabel: String = "Menu", onLeading: @escaping () -> Void) {
        self.init(title: title, subtitle: subtitle, titleTracking: titleTracking, hairline: hairline,
                  leading: leading, leadingLabel: leadingLabel, onLeading: onLeading, trailing: { EmptyView() })
    }
}

struct CFDraftCard: View {
    var title: String
    var subtitle: String
    var showsWell: Bool
    var review: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            if showsWell {
                CFIcon(name: .mail, size: 18)
                    .foregroundStyle(Color.cfFg)
                    .frame(width: 36, height: 36)
                    .background(Color.cfSf, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(CFType.font(15, .semibold))
                    .foregroundStyle(Color.cfFg)
                    .lineLimit(1)
                Text(subtitle)
                    .font(CFType.font(13, .regular))
                    .foregroundStyle(Color.cfF2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Button(action: review) {
                Text("Review")
                    .font(CFType.font(13, .semibold))
                    .foregroundStyle(Color.cfOn)
                    .padding(.horizontal, 12)
                    .frame(height: 32)
                    .background(Color.cfAc, in: Capsule())
            }
            .buttonStyle(JMPlainStyle())
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(Color.cfBd, lineWidth: 1))
    }
}

/// The 22pt accent count used on drawer rows and mention badges.
struct CFCount: View {
    var text: String

    var body: some View {
        Text(text)
            .font(CFType.font(12, .semibold))
            .monospacedDigit()
            .foregroundStyle(Color.cfOn)
            .padding(.horizontal, 7)
            .frame(minWidth: 22, minHeight: 22)
            .background(Color.cfAc, in: Capsule())
            .fixedSize()
    }
}

/// Inbox and Tasks: a 44pt track with equal segments. Settings keeps both
/// labels at 600; the others drop the unselected label to 500.
struct CFSegment: View {
    var options: [String]
    var selected: String
    var uniformWeight = false
    var onSelect: (String) -> Void

    var body: some View {
        HStack(spacing: 0) {
            ForEach(options, id: \.self) { option in
                let on = option == selected
                Button {
                    onSelect(option)
                } label: {
                    Text(option)
                        .font(CFType.font(14, on || uniformWeight ? .semibold : .medium))
                        .foregroundStyle(on ? Color.cfFg : Color.cfF2)
                        .lineLimit(1)
                        .frame(maxWidth: .infinity)
                        .frame(height: 36)
                        .background(
                            on ? Color.cfRs : Color.clear,
                            in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                }
                .buttonStyle(JMPlainStyle())
                .accessibilityAddTraits(on ? .isSelected : [])
            }
        }
        .padding(4)
        .frame(height: 44)
        .background(Color.cfSf, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
    }
}

struct CFChoice: Identifiable, Equatable {
    var id: String
    var title: String
}

/// Leads and Activity: a horizontal row of 36pt chips. Selected is the accent.
/// The row scrolls so the last chip is reachable; the board clips it.
struct CFChipRow: View {
    var choices: [CFChoice]
    var selected: String
    var onSelect: (String) -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(choices) { choice in
                    let on = choice.id == selected
                    Button {
                        onSelect(choice.id)
                    } label: {
                        Text(choice.title)
                            .font(CFType.font(14, on ? .semibold : .medium))
                            .foregroundStyle(on ? Color.cfOn : Color.cfFg)
                            .lineLimit(1)
                            .padding(.horizontal, 14)
                            .frame(height: 36)
                            .background(on ? Color.cfAc : Color.cfSf, in: Capsule())
                    }
                    .buttonStyle(JMPlainStyle())
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
        }
    }
}

/// "Read 14 emails · 3 steps" over an assistant reply that ran tools.
struct CFActivityChip: View {
    var title: String
    var open: Bool
    var action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                CFIcon(name: .sparkle, size: 16)
                Text(title)
                    .font(CFType.font(14, .regular))
                    .foregroundStyle(Color.cfF2)
                CFIcon(name: .chevronRight, size: 14, weight: 2)
                    .rotationEffect(.degrees(open ? 90 : 0))
            }
            .foregroundStyle(Color.cfF2)
            .frame(minHeight: 32, alignment: .leading)
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityValue(open ? "Expanded" : "Collapsed")
    }
}

/// Copy and Try again under an assistant reply.
struct CFReplyActions: View {
    var onCopy: () -> Void
    var onRetry: () -> Void

    var body: some View {
        HStack(spacing: 0) {
            icon(.copy, "Copy", onCopy)
            icon(.retry, "Try again", onRetry)
        }
        .foregroundStyle(Color.cfF3)
        .padding(.leading, -12)
    }

    private func icon(_ name: CFIcon.Name, _ label: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            CFIcon(name: name, size: 17)
                .frame(width: 44, height: 36)
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityLabel(label)
    }
}

/// Yamin's mark in a channel: a 32pt accent circle.
struct CFYaminAvatar: View {
    var body: some View {
        CFIcon(name: .sparkle, size: 16)
            .foregroundStyle(Color.cfOn)
            .frame(width: 32, height: 32)
            .background(Color.cfAc, in: Circle())
            .accessibilityHidden(true)
    }
}
