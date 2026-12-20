import SwiftUI

public enum AppTheme: String, CaseIterable, Sendable {
    case dark
    case light

    public var colorScheme: ColorScheme {
        self == .dark ? .dark : .light
    }

    public mutating func toggle() {
        self = (self == .dark) ? .light : .dark
    }
}

/// Exact palette tokens mirrored from the reference mmo UI specification (Dark default & Light Variant B).
public struct ThemePalette: Sendable {
    public let bgCanvas: Color
    public let bgWindow: Color
    public let bgTitlebar: Color
    public let bgSidebar: Color
    public let bgPopover: Color
    public let bgSurface: Color
    public let bgSurface2: Color
    public let bgSurfaceHover: Color
    public let bgCode: Color
    public let bgInset: Color

    public let border: Color
    public let borderStrong: Color
    public let borderPopover: Color

    public let text1: Color
    public let text2: Color
    public let text3: Color

    public let accent: Color
    public let accentSoft: Color
    public let accentBorder: Color
    public let accentText: Color

    public let ok: Color
    public let okSoft: Color
    public let okBorder: Color
    public let okText: Color

    public let warn: Color
    public let warnSoft: Color
    public let warnBorder: Color
    public let warnText: Color

    public let crit: Color
    public let critSoft: Color
    public let critBorder: Color
    public let critText: Color

    public let unk: Color
    public let unkSoft: Color
    public let unkBorder: Color
    public let unkText: Color

    // Layer 1 resident segment colors
    public let segWired: Color
    public let segComp: Color
    public let segActive: Color
    public let segInactive: Color
    public let segThrottled: Color
    public let segSpec: Color
    public let segFree: Color

    public let chartGrid: Color
    public let chartAxis: Color

    public static func palette(for theme: AppTheme) -> ThemePalette {
        switch theme {
        case .dark: return .dark
        case .light: return .light
        }
    }

    public static let dark = ThemePalette(
        bgCanvas: Color(hex: 0x0F1218),
        bgWindow: Color(hex: 0x161920),
        bgTitlebar: Color(hex: 0x1C2029),
        bgSidebar: Color(hex: 0x13161C),
        bgPopover: Color(hex: 0x1B1E26),
        bgSurface: Color(hex: 0x20242E),
        bgSurface2: Color(hex: 0x272C38),
        bgSurfaceHover: Color(hex: 0x2D3342),
        bgCode: Color(hex: 0x14171E),
        bgInset: Color.black.opacity(0.24),
        border: Color.white.opacity(0.09),
        borderStrong: Color.white.opacity(0.16),
        borderPopover: Color.white.opacity(0.14),
        text1: Color(hex: 0xF2F4F8),
        text2: Color(hex: 0xA5AEBF),
        text3: Color(hex: 0x768096),
        accent: Color(hex: 0x0A84FF),
        accentSoft: Color(hex: 0x0A84FF).opacity(0.16),
        accentBorder: Color(hex: 0x0A84FF).opacity(0.42),
        accentText: Color(hex: 0x66B2FF),
        ok: Color(hex: 0x30D158),
        okSoft: Color(hex: 0x30D158).opacity(0.15),
        okBorder: Color(hex: 0x30D158).opacity(0.38),
        okText: Color(hex: 0x5CE27E),
        warn: Color(hex: 0xFF9F0A),
        warnSoft: Color(hex: 0xFF9F0A).opacity(0.15),
        warnBorder: Color(hex: 0xFF9F0A).opacity(0.42),
        warnText: Color(hex: 0xFFB947),
        crit: Color(hex: 0xFF453A),
        critSoft: Color(hex: 0xFF453A).opacity(0.15),
        critBorder: Color(hex: 0xFF453A).opacity(0.42),
        critText: Color(hex: 0xFF7B72),
        unk: Color(hex: 0xA78BFA),
        unkSoft: Color(hex: 0xA78BFA).opacity(0.15),
        unkBorder: Color(hex: 0xA78BFA).opacity(0.38),
        unkText: Color(hex: 0xC4B5FD),
        segWired: Color(hex: 0xFF6B6B),
        segComp: Color(hex: 0xBF5AF2),
        segActive: Color(hex: 0x0A84FF),
        segInactive: Color(hex: 0x5AC8FA),
        segThrottled: Color(hex: 0xFF9F0A),
        segSpec: Color(hex: 0x64D2FF),
        segFree: Color(hex: 0x30D158),
        chartGrid: Color.white.opacity(0.08),
        chartAxis: Color(hex: 0x7F8A9E)
    )

    public static let light = ThemePalette(
        bgCanvas: Color(hex: 0xE8EBF0),
        bgWindow: Color(hex: 0xF5F6F8),
        bgTitlebar: Color(hex: 0xECEEF2),
        bgSidebar: Color(hex: 0xEBEDF2),
        bgPopover: Color(hex: 0xFAFBFD),
        bgSurface: Color(hex: 0xFFFFFF),
        bgSurface2: Color(hex: 0xF1F3F6),
        bgSurfaceHover: Color(hex: 0xE7EBF1),
        bgCode: Color(hex: 0xF0F2F6),
        bgInset: Color(hex: 0x0F172A).opacity(0.045),
        border: Color(hex: 0x0F172A).opacity(0.10),
        borderStrong: Color(hex: 0x0F172A).opacity(0.18),
        borderPopover: Color(hex: 0x0F172A).opacity(0.14),
        text1: Color(hex: 0x1D1D1F),
        text2: Color(hex: 0x4B5059),
        text3: Color(hex: 0x6C727F),
        accent: Color(hex: 0x0066CC),
        accentSoft: Color(hex: 0x0066CC).opacity(0.10),
        accentBorder: Color(hex: 0x0066CC).opacity(0.34),
        accentText: Color(hex: 0x0055B3),
        ok: Color(hex: 0x1A7F37),
        okSoft: Color(hex: 0x1A7F37).opacity(0.11),
        okBorder: Color(hex: 0x1A7F37).opacity(0.34),
        okText: Color(hex: 0x146C2E),
        warn: Color(hex: 0xB25000),
        warnSoft: Color(hex: 0xB25000).opacity(0.10),
        warnBorder: Color(hex: 0xB25000).opacity(0.35),
        warnText: Color(hex: 0x964200),
        crit: Color(hex: 0xC41E3A),
        critSoft: Color(hex: 0xC41E3A).opacity(0.10),
        critBorder: Color(hex: 0xC41E3A).opacity(0.35),
        critText: Color(hex: 0xA6142E),
        unk: Color(hex: 0x6D28D9),
        unkSoft: Color(hex: 0x6D28D9).opacity(0.10),
        unkBorder: Color(hex: 0x6D28D9).opacity(0.32),
        unkText: Color(hex: 0x5B21B6),
        segWired: Color(hex: 0xDC3545),
        segComp: Color(hex: 0x8B3DFF),
        segActive: Color(hex: 0x0066CC),
        segInactive: Color(hex: 0x3898EC),
        segThrottled: Color(hex: 0xD97706),
        segSpec: Color(hex: 0x0EA5E9),
        segFree: Color(hex: 0x1A7F37),
        chartGrid: Color(hex: 0x0F172A).opacity(0.08),
        chartAxis: Color(hex: 0x5E6573)
    )
}

public extension Color {
    init(hex: UInt32, opacity: Double = 1.0) {
        let r = Double((hex >> 16) & 0xFF) / 255.0
        let g = Double((hex >> 8) & 0xFF) / 255.0
        let b = Double(hex & 0xFF) / 255.0
        self.init(.sRGB, red: r, green: g, blue: b, opacity: opacity)
    }
}

public enum PillVariant {
    case ok, warn, crit, unk, accent, neutral

    public func colors(in p: ThemePalette) -> (bg: Color, border: Color, text: Color) {
        switch self {
        case .ok: return (p.okSoft, p.okBorder, p.okText)
        case .warn: return (p.warnSoft, p.warnBorder, p.warnText)
        case .crit: return (p.critSoft, p.critBorder, p.critText)
        case .unk: return (p.unkSoft, p.unkBorder, p.unkText)
        case .accent: return (p.accentSoft, p.accentBorder, p.accentText)
        case .neutral: return (p.bgSurface2, p.border, p.text2)
        }
    }
}

enum TextSize: String, CaseIterable {
    case xs = "XS", s = "S", m = "M", l = "L", xl = "XL"

    static let defaultsKey = "textSize"

    var scale: CGFloat {
        switch self {
        case .xs: 0.85
        case .s: 0.92
        case .m: 1
        case .l: 1.08
        case .xl: 1.16
        }
    }

    var popoverWidth: CGFloat { round(448 * scale) }
    var historyWindowWidth: CGFloat { round(1320 * scale) }
    var planWindowWidth: CGFloat { round(1320 * scale) }
    var sidebarWidth: CGFloat { round(248 * scale) }

    func font(size: CGFloat, weight: Font.Weight = .regular, design: Font.Design = .default) -> Font {
        .system(size: size * scale, weight: weight, design: design)
    }
}
