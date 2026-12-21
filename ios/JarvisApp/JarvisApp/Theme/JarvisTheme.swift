import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

// Warm Editorial surfaces. The accent is the midnight navy sampled from
// AppIcon-1024.png (#101C38). Both branches are the same warm palette:
// this redesign is light only.

// MARK: - Colour

extension Color {
    /// Canvas. Ivory, not white and not black.
    static let jmBg = Color.jm(dark: 0xF6F1E9, light: 0xF6F1E9)
    /// Cards and assistant bubbles.
    static let jmPanel = Color.jm(dark: 0xFFFDF9, light: 0xFFFDF9)
    /// Stone wells, secondary fills.
    static let jmPanelRaised = Color.jm(dark: 0xEFE8DC, light: 0xEFE8DC)
    /// Hairline, rgba(42, 40, 35, 0.09).
    static let jmBorder = Color.jm(dark: 0x2A2823, light: 0x2A2823, darkAlpha: 0.09, lightAlpha: 0.09)
    /// Stronger hairline, rgba(42, 40, 35, 0.14).
    static let jmBorderStrong = Color.jm(dark: 0x2A2823, light: 0x2A2823, darkAlpha: 0.14, lightAlpha: 0.14)
    /// Ink.
    static let jmFg = Color.jm(dark: 0x2A2823, light: 0x2A2823)
    /// Taupe.
    static let jmFgSecondary = Color.jm(dark: 0x7A7367, light: 0x7A7367)
    /// Ink on a dark fill. Kept for marks that sit on ink.
    static let jmOnFg = Color.jm(dark: 0xFFFDF9, light: 0xFFFDF9)
    /// Logo navy #101C38, sampled from AppIcon-1024.png.
    static let jmAccent = Color.jm(dark: 0x101C38, light: 0x101C38)
    /// Pressed navy #0C152A: #101C38 at 75% (25% toward black).
    static let jmAccentPressed = Color.jm(dark: 0x0C152A, light: 0x0C152A)
    /// White on the navy fill.
    static let jmOnAccent = Color.jm(dark: 0xFFFFFF, light: 0xFFFFFF)
    /// Navy used as text on the ivory canvas.
    static let jmAccentText = Color.jm(dark: 0x101C38, light: 0x101C38)
    /// 12% wash of #101C38.
    static let jmAccentSoft = Color.jm(dark: 0x101C38, light: 0x101C38, darkAlpha: 0.12, lightAlpha: 0.12)
    /// Navy text on that wash.
    static let jmAccentSoftText = Color.jm(dark: 0x101C38, light: 0x101C38)
    /// --jm-error
    static let jmError = Color.jm(dark: 0xEF4444, light: 0xEF4444)
    /// --jm-scrim
    static let jmScrim = Color.jm(dark: 0x2A2823, light: 0x2A2823, darkAlpha: 0.32, lightAlpha: 0.32)
    /// Soft warm shadow.
    static let jmShadow = Color.jm(dark: 0x2A2823, light: 0x2A2823, darkAlpha: 0.12, lightAlpha: 0.12)

    /// The open-house tracker's own temperature swatches (jm/LeadRow).
    static let jmHot = Color(hex: 0xFFC7CE)
    static let jmWarm = Color(hex: 0xFFEB9C)
    static let jmCold = Color(hex: 0xBDD7EE)

    init(hex: UInt32, alpha: Double = 1) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: alpha)
    }

    /// One colour with a dark and a light value. Dark is the web's default.
    static func jm(dark: UInt32, light: UInt32, darkAlpha: Double = 1, lightAlpha: Double = 1) -> Color {
        #if canImport(UIKit)
        return Color(uiColor: UIColor { traits in
            let isLight = traits.userInterfaceStyle == .light
            let hex = isLight ? light : dark
            return UIColor(
                red: CGFloat((hex >> 16) & 0xFF) / 255,
                green: CGFloat((hex >> 8) & 0xFF) / 255,
                blue: CGFloat(hex & 0xFF) / 255,
                alpha: CGFloat(isLight ? lightAlpha : darkAlpha))
        })
        #else
        return Color(hex: dark, alpha: darkAlpha)
        #endif
    }
}

// MARK: - Space, radius, size, motion

enum JM {
    /// --jm-space-*: a 4pt scale. `s8` is 32 and `s12` is 48, as on the web.
    enum Space {
        static let s1: CGFloat = 4
        static let s2: CGFloat = 8
        static let s3: CGFloat = 12
        static let s4: CGFloat = 16
        static let s5: CGFloat = 20
        static let s6: CGFloat = 24
        static let s8: CGFloat = 32
        static let s12: CGFloat = 48
    }

    /// --jm-radius-*
    enum Radius {
        static let tail: CGFloat = 6
        static let sm: CGFloat = 10
        static let md: CGFloat = 14
        static let lg: CGFloat = 16
        static let xl: CGFloat = 18
        static let composer: CGFloat = 26
    }

    /// --jm-size-*
    enum Size {
        static let control: CGFloat = 36
        static let controlSm: CGFloat = 28
        static let touch: CGFloat = 44
        static let composer: CGFloat = 52
        static let thumb: CGFloat = 80
        static let sheet: CGFloat = 480
        static let signIn: CGFloat = 360
        static let page: CGFloat = 760
        static let chat: CGFloat = 720
        /// A bubble is at most this share of the column.
        static let bubble: CGFloat = 0.8
    }

    /// --jm-opacity-disabled
    static let disabledOpacity: Double = 0.35

    /// --jm-duration-*, in seconds
    enum Motion {
        static let press: Double = 0.1
        static let tick: Double = 0.18
        static let sheet: Double = 0.24
        static let dots: Double = 1.2
        static let dotOffset: Double = 0.16
        static let live: Double = 2.0
        /// --jm-ease-out: cubic-bezier(0.2, 0, 0, 1)
        static func easeOut(_ duration: Double) -> Animation {
            .timingCurve(0.2, 0, 0, 1, duration: duration)
        }
    }
}

// MARK: - Type

/// Geist, the one Jarvis Mono typeface, at the three weights the system uses.
enum JMWeight {
    case regular, medium, semibold

    var fontName: String {
        switch self {
        case .regular: return "Geist-Regular"
        case .medium: return "Geist-Medium"
        case .semibold: return "Geist-SemiBold"
        }
    }
}

/// One step of the type scale: size, line height, weight and tracking (in em).
struct JMTextStyle {
    var size: CGFloat
    var line: CGFloat
    var weight: JMWeight
    var tracking: CGFloat = 0
    /// Editorial headings use the system serif. Body and UI stay sans.
    var serif = false

    /// --jm-type-display
    static let display = JMTextStyle(size: 28, line: 34, weight: .semibold, tracking: -0.02)
    /// --jm-type-title
    static let title = JMTextStyle(size: 20, line: 26, weight: .semibold, tracking: -0.01)
    /// Screen titles in the Warm Editorial scale.
    static let editorial = JMTextStyle(size: 32, line: 36, weight: .medium, tracking: -0.02, serif: true)
    /// The Yamin wordmark on Connect and Sign In.
    static let wordmark = JMTextStyle(size: 46, line: 50, weight: .medium, tracking: -0.02, serif: true)
    /// --jm-type-heading
    static let heading = JMTextStyle(size: 16, line: 22, weight: .semibold, tracking: -0.005)
    /// --jm-type-body
    static let body = JMTextStyle(size: 15, line: 22, weight: .regular)
    /// --jm-type-body-sm
    static let bodySm = JMTextStyle(size: 14, line: 20, weight: .regular)
    /// --jm-type-label
    static let label = JMTextStyle(size: 14, line: 20, weight: .medium)
    /// --jm-type-caption
    static let caption = JMTextStyle(size: 12, line: 16, weight: .regular)
    /// --jm-type-pairing
    static let pairing = JMTextStyle(size: 28, line: 36, weight: .medium, tracking: 0.04)

    /// Geist's own line is 1.3 em (ascent 1005 + descent 295 over 1000).
    private static let naturalLine: CGFloat = 1.3

    func font(_ override: JMWeight? = nil) -> Font {
        if serif {
            return .system(size: size, weight: .medium, design: .serif)
        }
        return Font.custom((override ?? weight).fontName, size: size)
    }

    /// What has to be added to the font's own line to reach the token's.
    var leading: CGFloat {
        max(0, line - size * JMTextStyle.naturalLine)
    }
}

private struct JMTextModifier: ViewModifier {
    var style: JMTextStyle
    var weight: JMWeight?

    func body(content: Content) -> some View {
        content
            .font(style.font(weight))
            .tracking(style.size * style.tracking)
            .lineSpacing(style.leading)
            .padding(.vertical, style.leading / 2)
    }
}

extension View {
    /// Sets text in a step of the type scale, with the web's line height.
    func jmText(_ style: JMTextStyle, weight: JMWeight? = nil) -> some View {
        modifier(JMTextModifier(style: style, weight: weight))
    }

    /// The font alone, for a field whose height the control already fixes.
    func jmFont(_ style: JMTextStyle, weight: JMWeight? = nil) -> some View {
        font(style.font(weight)).tracking(style.size * style.tracking)
    }

    /// --jm-shadow-float: 0 12px 32px
    func jmFloatShadow() -> some View {
        shadow(color: .jmShadow, radius: 16, x: 0, y: 12)
    }
}
