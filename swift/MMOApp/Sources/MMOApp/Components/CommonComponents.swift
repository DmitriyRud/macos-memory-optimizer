import SwiftUI
import Charts
import MMOCore

// MARK: - Precision Instrumental Theme Toggle (Single Switch, No Text Label)

/// Single-element Dark <-> Light slide toggle mirroring the reference instrumental switch.
/// Rendered as a standalone control with no adjacent text label.
public struct ThemeToggleView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    @Binding var theme: AppTheme
    @State private var isHovered = false

    private var isLight: Bool { theme == .light }
    private var palette: ThemePalette { ThemePalette.palette(for: theme) }

    public init(theme: Binding<AppTheme>) {
        self._theme = theme
    }

    public var body: some View {
        Button {
            withAnimation(.spring(response: 0.22, dampingFraction: 0.85)) {
                theme.toggle()
            }
        } label: {
            ZStack(alignment: .leading) {
                // Recessed track bed
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(isLight ? Color(hex: 0xDDE2EA) : Color(hex: 0x11141B))
                    .overlay(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .strokeBorder(isHovered ? palette.accentBorder : palette.borderStrong, lineWidth: 1)
                    )

                // Vernier micro-ticks + center divider
                Canvas { ctx, size in
                    let tickColor = isLight
                        ? Color(hex: 0x0F172A).opacity(0.20)
                        : Color.white.opacity(0.16)
                    var x: CGFloat = 6
                    while x < size.width - 5 {
                        let rect = CGRect(x: x, y: size.height - 6, width: 1, height: 4)
                        ctx.fill(Path(rect), with: .color(tickColor))
                        x += 6
                    }
                    let centerColor = isLight
                        ? Color(hex: 0x0F172A).opacity(0.14)
                        : Color.white.opacity(0.11)
                    let centerRect = CGRect(x: size.width / 2 - 0.5, y: 5, width: 1, height: 16)
                    ctx.fill(Path(centerRect), with: .color(centerColor))
                }
                .allowsHitTesting(false)

                // Sliding beveled carriage with grip ridges + LED bar
                ZStack {
                    RoundedRectangle(cornerRadius: 4, style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: isLight
                                    ? [Color.white, Color(hex: 0xEFF2F6)]
                                    : [Color(hex: 0x353C4D), Color(hex: 0x242935)],
                                startPoint: .top,
                                endPoint: .bottom
                            )
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 4, style: .continuous)
                                .strokeBorder(
                                    isLight ? Color(hex: 0x0F172A).opacity(0.18) : Color.white.opacity(0.17),
                                    lineWidth: 1
                                )
                        )
                        .shadow(color: Color.black.opacity(isLight ? 0.14 : 0.48), radius: 2, y: 1)

                    HStack {
                        gripRidges
                        Spacer()
                        gripRidges
                    }
                    .padding(.horizontal, 4)

                    // Bottom illuminated LED bar
                    VStack {
                        Spacer()
                        RoundedRectangle(cornerRadius: 1)
                            .fill(isLight ? Color(hex: 0xD97706) : palette.accent)
                            .frame(width: 14, height: 2)
                            .shadow(
                                color: (isLight ? Color(hex: 0xD97706) : palette.accent).opacity(0.75),
                                radius: 3
                            )
                            .padding(.bottom, 1.5)
                    }
                }
                .frame(width: 41, height: 20)
                .offset(x: isLight ? 44 : 3)

                // Fixed moon & sun reticles
                HStack(spacing: 0) {
                    Image(systemName: "moon")
                        .font(textSize.font(size: 10.5, weight: .semibold))
                        .foregroundStyle(isLight ? palette.text3.opacity(0.62) : Color(hex: 0x7CC0FF))
                        .offset(y: isLight ? 0 : -1)
                        .frame(maxWidth: .infinity)

                    Image(systemName: "sun.max")
                        .font(textSize.font(size: 10.5, weight: .semibold))
                        .foregroundStyle(isLight ? Color(hex: 0xB45309) : palette.text3.opacity(0.62))
                        .offset(y: isLight ? -1 : 0)
                        .frame(maxWidth: .infinity)
                }
                .padding(.horizontal, 2)
            }
            .frame(width: 88, height: 26)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .accessibilityLabel(isLight ? "Light theme" : "Dark theme")
        .help(isLight ? "Current theme: light. Click to enable dark mode" : "Current theme: dark. Click to enable light mode")
    }

    private var gripRidges: some View {
        HStack(spacing: 1) {
            Rectangle().fill(isLight ? Color(hex: 0x0F172A).opacity(0.16) : Color.white.opacity(0.18)).frame(width: 1, height: 9)
            Rectangle().fill(isLight ? Color(hex: 0x0F172A).opacity(0.16) : Color.white.opacity(0.18)).frame(width: 1, height: 9)
        }
    }
}

// MARK: - Pills & Status Dots

public struct StatusDot: View {
    let color: Color
    let size: CGFloat

    public init(color: Color, size: CGFloat = 7) {
        self.color = color
        self.size = size
    }

    public var body: some View {
        Circle()
            .fill(color)
            .frame(width: size, height: size)
    }
}

public struct PillBadge: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    let text: String
    let variant: PillVariant
    let dotColor: Color?
    let monospaced: Bool
    let palette: ThemePalette

    public init(
        _ text: String,
        variant: PillVariant,
        dotColor: Color? = nil,
        monospaced: Bool = false,
        palette: ThemePalette
    ) {
        self.text = text
        self.variant = variant
        self.dotColor = dotColor
        self.monospaced = monospaced
        self.palette = palette
    }

    public var body: some View {
        let colors = variant.colors(in: palette)
        HStack(spacing: 5) {
            if let dotColor {
                StatusDot(color: dotColor, size: 6.5)
            }
            Text(text)
                .font(monospaced ? textSize.font(size: 10.5, weight: .semibold, design: .monospaced) : textSize.font(size: 10.5, weight: .semibold))
                .monospacedDigit()
                .lineLimit(1)
        }
        .foregroundStyle(colors.text)
        .padding(.horizontal, 7)
        .padding(.vertical, 2.5)
        .background(
            Capsule(style: .continuous)
                .fill(colors.bg)
                .overlay(Capsule(style: .continuous).strokeBorder(colors.border, lineWidth: 1))
        )
    }
}

public func pressureVariant(for level: Int?) -> PillVariant {
    switch level {
    case 1: return .ok
    case 2: return .warn
    case 4: return .crit
    default: return .unk
    }
}

public func pressureDotColor(for level: Int?, in p: ThemePalette) -> Color {
    switch level {
    case 1: return p.ok
    case 2: return p.warn
    case 4: return p.crit
    default: return p.unk
    }
}

public func decisionVariant(for decision: String?) -> PillVariant {
    switch decision {
    case "ALLOW": return .ok
    case "DEFER": return .warn
    case "DENY": return .crit
    default: return .unk
    }
}

public func pillVariant(for tone: VerdictTone) -> PillVariant {
    switch tone {
    case .ok: return .ok
    case .warn: return .warn
    case .crit: return .crit
    case .unk: return .unk
    case .neutral: return .neutral
    }
}

public func protectionVariant(for cls: String?) -> PillVariant {
    switch cls {
    case "UNPROTECTED": return .accent
    case "IDENTITY_MISMATCH", "CRITICAL": return .crit
    case "UNKNOWN", "NEEDS_VERIFICATION": return .unk
    default: return .neutral
    }
}

// MARK: - Section Card & Metric Tile

public struct SectionCard<Content: View>: View {
    let palette: ThemePalette
    let content: Content

    public init(palette: ThemePalette, @ViewBuilder content: () -> Content) {
        self.palette = palette
        self.content = content()
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            content
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 9)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(palette.bgSurface)
                .overlay(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: 1)
                )
        )
    }
}

public struct MetricTile: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    let title: String
    let value: String
    let subtitle: String
    let palette: ThemePalette

    public init(title: String, value: String, subtitle: String, palette: ThemePalette) {
        self.title = title
        self.value = value
        self.subtitle = subtitle
        self.palette = palette
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 2.5) {
            Text(title)
                .font(textSize.font(size: 11, weight: .medium))
                .foregroundStyle(palette.text2)
                .lineLimit(1)
            Text(value)
                .font(textSize.font(size: 15, weight: .bold))
                .monospacedDigit()
                .foregroundStyle(palette.text1)
                .lineLimit(1)
            Text(subtitle)
                .font(textSize.font(size: 10))
                .foregroundStyle(palette.text3)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(palette.bgSurface)
                .overlay(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: 1)
                )
        )
    }
}

public struct PlanStripView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    let title: String
    let subtitle: String
    let buttonLabel: String
    let palette: ThemePalette
    let action: () -> Void

    public var body: some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(textSize.font(size: 11.5, weight: .semibold))
                    .foregroundStyle(palette.text1)
                Text(subtitle)
                    .font(textSize.font(size: 10.5))
                    .foregroundStyle(palette.text2)
                    .lineLimit(2)
            }
            Spacer(minLength: 4)
            Button(action: action) {
                Text(buttonLabel)
                    .font(textSize.font(size: 11.5, weight: .semibold))
                    .foregroundStyle(palette.accentText)
                    .padding(.horizontal, 9)
                    .padding(.vertical, 5)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(palette.accentSoft)
                            .overlay(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .strokeBorder(palette.accentBorder, lineWidth: 1)
                            )
                    )
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(palette.bgSurface)
                .overlay(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: 1)
                )
        )
    }
}

// MARK: - Wrapping Flow Layout (prevents legend item truncation)

public struct FlowLayout: Layout {
    public var horizontalSpacing: CGFloat = 10
    public var verticalSpacing: CGFloat = 4

    public init(horizontalSpacing: CGFloat = 10, verticalSpacing: CGFloat = 4) {
        self.horizontalSpacing = horizontalSpacing
        self.verticalSpacing = verticalSpacing
    }

    public func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        var rowWidth: CGFloat = 0
        var rowHeight: CGFloat = 0
        var totalHeight: CGFloat = 0
        var maxRowWidth: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if rowWidth > 0 && rowWidth + horizontalSpacing + size.width > maxWidth {
                totalHeight += rowHeight + verticalSpacing
                maxRowWidth = max(maxRowWidth, rowWidth)
                rowWidth = size.width
                rowHeight = size.height
            } else {
                rowWidth = rowWidth == 0 ? size.width : rowWidth + horizontalSpacing + size.width
                rowHeight = max(rowHeight, size.height)
            }
        }
        totalHeight += rowHeight
        maxRowWidth = max(maxRowWidth, rowWidth)
        return CGSize(width: maxRowWidth, height: totalHeight)
    }

    public func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX
        var y = bounds.minY
        var rowHeight: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if x > bounds.minX && x + size.width > bounds.maxX {
                x = bounds.minX
                y += rowHeight + verticalSpacing
                rowHeight = 0
            }
            subview.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + horizontalSpacing
            rowHeight = max(rowHeight, size.height)
        }
    }
}

// MARK: - Popover 2-Hour Sparkline (Swift Charts)

public struct PopoverSparklineChart: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    let samples: [HistorySample]
    let palette: ThemePalette

    public var body: some View {
        let now = Date()
        let start = now.addingTimeInterval(-2 * 60 * 60)
        let maxSwap = max(Double(1024 * 1024 * 1024), Double(samples.compactMap(\.swapUsedBytes).max() ?? 0))

        VStack(spacing: 4) {
            if samples.count < 2 {
                ZStack {
                    RoundedRectangle(cornerRadius: 4)
                        .fill(palette.bgInset)
                    Text("\(MMOFormat.noData) · \(samples.count) sample\(samples.count == 1 ? "" : "s") (1 per 60 s)")
                        .font(textSize.font(size: 10.5))
                        .foregroundStyle(palette.text3)
                }
                .frame(height: 54)
            } else {
                Chart {
                    // Pressure status strip along bottom (0..8 scale band)
                    ForEach(samples) { s in
                        BarMark(
                            x: .value("Time", s.timestamp),
                            yStart: .value("Base", 0),
                            yEnd: .value("Band", 8),
                            width: .fixed(2.5)
                        )
                        .foregroundStyle(pressureDotColor(for: s.pressureLevel, in: palette).opacity(0.85))
                    }

                    // memorystatus_level (%) line
                    ForEach(samples.filter { $0.memorystatusLevel != nil }) { s in
                        LineMark(
                            x: .value("Time", s.timestamp),
                            y: .value("Level", Double(s.memorystatusLevel ?? 0)),
                            series: .value("Series", "msl")
                        )
                        .foregroundStyle(palette.accent)
                        .lineStyle(StrokeStyle(lineWidth: 1.8))
                    }

                    // Swap usage (normalized to 10..85 visual band)
                    ForEach(samples.filter { $0.swapUsedBytes != nil }) { s in
                        let normalized = 12.0 + (Double(s.swapUsedBytes ?? 0) / maxSwap) * 65.0
                        LineMark(
                            x: .value("Time", s.timestamp),
                            y: .value("Swap", normalized),
                            series: .value("Series", "swap")
                        )
                        .foregroundStyle(palette.segComp)
                        .lineStyle(StrokeStyle(lineWidth: 1.4, dash: [3, 2]))
                    }
                }
                .chartXScale(domain: start...now)
                .chartYScale(domain: 0...100)
                .chartXAxis(.hidden)
                .chartYAxis {
                    AxisMarks(values: [25, 55, 85]) { _ in
                        AxisGridLine(stroke: StrokeStyle(lineWidth: 0.75))
                            .foregroundStyle(palette.chartGrid)
                    }
                }
                .frame(height: 54)
            }

            HStack {
                Text("−2 h")
                Spacer()
                Text("−1 h")
                Spacer()
                Text("−30 m")
                Spacer()
                if let lastMsl = samples.last?.memorystatusLevel {
                    Text("now · \(lastMsl)%")
                } else {
                    Text("now")
                }
            }
            .font(textSize.font(size: 10))
            .monospacedDigit()
            .foregroundStyle(palette.text3)
        }
    }
}
