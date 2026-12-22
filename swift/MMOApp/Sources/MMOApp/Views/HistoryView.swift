import SwiftUI
import Charts
import MMOCore

/// Screen B: Instruments-style Memory Pressure History window,
/// matching `mmo-ui-en-history-dark.png` and `mmo-ui-en-history-light.png`.
public struct HistoryView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    @Bindable var state: AppState
    let onBack: () -> Void
    let onOpenPlan: () -> Void

    @State private var titlebarHeight: CGFloat = 0
    @State private var sidebarContentHeight: CGFloat = 0
    @State private var workspaceContentHeight: CGFloat = 0
    @State private var maxContentSize: CGSize = ScreenBounds.maxWindowContentSize()

    private var p: ThemePalette { state.palette }

    public var body: some View {
        let range = state.selectedHistoryRange
        let samples = state.samples(for: range)
        let now = Date()
        let start = now.addingTimeInterval(-range.durationSeconds)
        let f01Count = samples.filter(\.isF01Triggered).count

        let availableBodyHeight = max(240, maxContentSize.height - titlebarHeight)
        let sidebarNeedsScroll = sidebarContentHeight > availableBodyHeight
        let workspaceNeedsScroll = workspaceContentHeight > availableBodyHeight
        let desiredHeight = titlebarHeight + max(sidebarContentHeight, workspaceContentHeight)

        VStack(spacing: 0) {
            titlebar
                .onMeasuredHeightChange { titlebarHeight = $0 }
            HStack(spacing: 0) {
                sidebar(samples: samples, f01Count: f01Count, needsScroll: sidebarNeedsScroll)
                Divider().overlay(p.border)
                mainWorkspace(
                    samples: samples,
                    start: start,
                    now: now,
                    range: range,
                    f01Count: f01Count,
                    needsScroll: workspaceNeedsScroll
                )
            }
        }
        .background(
            WindowAutoSizer(
                desiredContentSize: CGSize(width: textSize.historyWindowWidth, height: desiredHeight),
                onMaxContentSizeChange: { maxContentSize = $0 }
            )
        )
        .background(p.bgWindow)
        .foregroundStyle(p.text1)
        .font(textSize.font(size: 13))
        .preferredColorScheme(state.theme.colorScheme)
        .onEscapeKey(perform: onBack)
    }

    // MARK: - Titlebar

    private var titlebar: some View {
        HStack(spacing: 10) {
            Button(action: onBack) {
                Text("← Back")
                    .font(textSize.font(size: 12, weight: .semibold))
                    .foregroundStyle(p.text1)
                    .padding(.horizontal, 9)
                    .padding(.vertical, 4.5)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(p.bgSurface)
                            .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(p.borderStrong, lineWidth: 1))
                    )
            }
            .buttonStyle(.plain)

            Text("mmo — History")
                .font(textSize.font(size: 13.5, weight: .bold))
                .foregroundStyle(p.text1)

            Text("session + jsonl · memory every 60 s")
                .font(textSize.font(size: 11.5, design: .monospaced))
                .foregroundStyle(p.text3)
                .lineLimit(1)

            Spacer(minLength: 8)

            // Range switcher: 15 min / 1 h / 2 h
            HStack(spacing: 2) {
                ForEach(HistoryRange.allCases) { r in
                    let active = state.selectedHistoryRange == r
                    Button {
                        state.selectedHistoryRange = r
                    } label: {
                        Text(r.buttonTitle)
                            .font(textSize.font(size: 11.5, weight: .medium))
                            .foregroundStyle(active ? p.text1 : p.text2)
                            .padding(.horizontal, 9)
                            .padding(.vertical, 4)
                            .background(
                                RoundedRectangle(cornerRadius: 5, style: .continuous)
                                    .fill(active ? p.bgSurface : Color.clear)
                            )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(2)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(p.bgSurface2)
                    .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(p.border, lineWidth: 1))
            )

            Button(action: onOpenPlan) {
                Text("M2 decisions and S1 plan →")
                    .font(textSize.font(size: 12, weight: .medium))
                    .foregroundStyle(p.text1)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(p.bgSurface2)
                            .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(p.border, lineWidth: 1))
                    )
            }
            .buttonStyle(.plain)

            ThemeToggleView(theme: $state.theme)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .background(p.bgTitlebar)
        .overlay(alignment: .bottom) {
            Rectangle().fill(p.border).frame(height: 1)
        }
    }

    // MARK: - Instruments Sidebar (248 pt)

    private func sidebar(samples: [HistorySample], f01Count: Int, needsScroll: Bool) -> some View {
        let last = samples.last
        let poRates = HistorySample.rateSeries(samples, keyPath: \.pageouts)
        let soRates = HistorySample.rateSeries(samples, keyPath: \.swapouts)
        let lastPO = poRates.last ?? nil
        let lastSO = soRates.last ?? nil

        return ScrollView(.vertical, showsIndicators: needsScroll) {
            VStack(alignment: .leading, spacing: 14) {
                // Track focus list
                VStack(alignment: .leading, spacing: 5) {
                    Text("INSTRUMENTS · TRACKS")
                        .font(textSize.font(size: 10, weight: .bold))
                        .tracking(0.5)
                        .foregroundStyle(p.text3)
                        .padding(.horizontal, 6)

                    sidebarTrackButton(
                        track: .pressure,
                        title: "Layer 3 · Pressure",
                        badge: last.map { PillBadge(MMOFormat.pressureName(for: $0.pressureLevel), variant: pressureVariant(for: $0.pressureLevel), palette: p) }
                            ?? PillBadge(MMOFormat.noData, variant: .unk, palette: p),
                        subtitle: last.map {
                            let lv = $0.pressureLevel.map(String.init) ?? MMOFormat.noData
                            let ms = $0.memorystatusLevel.map { "\($0)%" } ?? MMOFormat.noData
                            return "level \(lv) · memorystatus \(ms)"
                        } ?? MMOFormat.noData
                    )

                    sidebarTrackButton(
                        track: .swap,
                        title: "Layer 4 · Swap / Pageouts",
                        trailingText: last.map { MMOFormat.bytes($0.swapUsedBytes) } ?? MMOFormat.noData,
                        subtitle: samples.count > 1
                            ? "pageouts \(MMOFormat.rate(lastPO)) · swapouts \(MMOFormat.rate(lastSO))"
                            : "rates need 2 samples"
                    )

                    sidebarTrackButton(
                        track: .layer1,
                        title: "Layer 1 · Pages",
                        badge: last.map { s in
                            PillBadge(s.isF01Triggered ? "F-01" : "VALID", variant: s.isF01Triggered ? .warn : .ok, palette: p)
                        } ?? PillBadge(MMOFormat.noData, variant: .unk, palette: p),
                        subtitle: last.map { s in
                            guard let residual = s.residualPages, let tol = s.residualTolerance else {
                                return "residual \(MMOFormat.signedInteger(s.residualPages)) pages (tolerance: \(MMOFormat.noData))"
                            }
                            return "residual \(MMOFormat.signedInteger(residual)) pages (\(tol.contains(residual) ? "within" : "outside") \(tol.label))"
                        } ?? MMOFormat.noData
                    )
                }

                // Collector metadata card
                VStack(alignment: .leading, spacing: 5) {
                    Text("COLLECTOR · MMO COLLECT")
                        .font(textSize.font(size: 10, weight: .bold))
                        .tracking(0.5)
                        .foregroundStyle(p.text3)
                        .padding(.horizontal, 6)

                    VStack(spacing: 6) {
                        let snap = state.jsonlSnapshot
                        kvRow("Mode", "Foreground · RO", mono: false)
                        kvRow("Daily files", snap.map { "\($0.dailyFiles.count) file\($0.dailyFiles.count == 1 ? "" : "s")" } ?? MMOFormat.noData, mono: false)
                        kvRow("Window samples", "\(samples.count)", mono: false)
                        if let selfUsage = snap?.latestRecord?.collectorSelf {
                            kvRow(
                                "collector_self",
                                "\(MMOFormat.bytes(selfUsage.footprintBytes)) · pid \(String(selfUsage.pid))",
                                mono: true
                            )
                        } else {
                            kvRow("collector_self", "No data (JSONL only)", mono: false, muted: true)
                        }
                        if let prof = state.profileResult?.data {
                            kvRow("Build macOS", "\(prof.build ?? MMOFormat.noData) · \(prof.buildVerified ? "verified" : "unverified")", mono: true)
                        } else {
                            kvRow("Build macOS", state.memoryResult?.envelope.build ?? MMOFormat.noData, mono: true)
                        }
                    }
                    .padding(10)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(p.bgSurface)
                            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border, lineWidth: 1))
                    )
                }

                // Observation limits card
                VStack(alignment: .leading, spacing: 5) {
                    Text("OBSERVATION LIMITS")
                        .font(textSize.font(size: 10, weight: .bold))
                        .tracking(0.5)
                        .foregroundStyle(p.text3)
                        .padding(.horizontal, 6)

                    let mem = state.memoryResult?.data
                    let tol = mem?.levels.layer1.residualTolerance
                    let gc = state.servicesResult?.data?.graphComplete ?? state.planResult?.data?.graphComplete
                    let btm = state.profileResult?.data?.capabilities.btm
                    let rb = state.planResult?.data?.hasExactRollback ?? false
                    let l5Omitted = mem?.levels.layer5.omitted ?? true

                    VStack(alignment: .leading, spacing: 5) {
                        Text("F-01: \(f01Count) session samples outside \(tol?.label ?? MMOFormat.noData) pages (admission M1).")
                            .font(textSize.font(size: 10.5))
                            .foregroundStyle(p.warnText)
                        Text("graph_complete=\(gc.map(String.init) ?? MMOFormat.noData)")
                            .font(textSize.font(size: 10.5, design: .monospaced))
                            .foregroundStyle(p.text2)
                        Text("BTM=\(btm == true ? "available" : "UNKNOWN")")
                            .font(textSize.font(size: 10.5, design: .monospaced))
                            .foregroundStyle(p.text2)
                        Text("exact_rollback=\(String(rb))")
                            .font(textSize.font(size: 10.5, design: .monospaced))
                            .foregroundStyle(p.text2)
                        Text("Layer 5: \(l5Omitted ? "omitted from admission" : "present").")
                            .font(textSize.font(size: 10.5))
                            .foregroundStyle(p.text3)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(p.bgSurface)
                            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border, lineWidth: 1))
                    )
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 12)
            .fixedSize(horizontal: false, vertical: true)
            .onMeasuredHeightChange { sidebarContentHeight = $0 }
        }
        .scrollDisabled(!needsScroll)
        .frame(width: textSize.sidebarWidth)
        .background(p.bgSidebar)
    }

    private func sidebarTrackButton(
        track: HistoryTrack,
        title: String,
        badge: PillBadge? = nil,
        trailingText: String? = nil,
        subtitle: String
    ) -> some View {
        let focused = state.focusedTrack == track
        return Button {
            state.focusedTrack = track
        } label: {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(title)
                        .font(textSize.font(size: 11.5, weight: .semibold))
                        .foregroundStyle(p.text1)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    if let badge {
                        badge
                    } else if let trailingText {
                        Text(trailingText)
                            .font(textSize.font(size: 11))
                            .monospacedDigit()
                            .foregroundStyle(p.text2)
                    }
                }
                Text(subtitle)
                    .font(textSize.font(size: 10.5))
                    .monospacedDigit()
                    .foregroundStyle(p.text3)
                    .lineLimit(2)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 7)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(focused ? p.accentSoft : Color.clear)
                    .overlay(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .strokeBorder(focused ? p.accentBorder : Color.clear, lineWidth: 1)
                    )
            )
        }
        .buttonStyle(.plain)
    }

    private func kvRow(_ key: String, _ val: String, mono: Bool, muted: Bool = false) -> some View {
        HStack {
            Text(key)
                .font(textSize.font(size: 10.5))
                .foregroundStyle(p.text3)
            Spacer(minLength: 4)
            Text(val)
                .font(mono ? textSize.font(size: 10.5, weight: .semibold, design: .monospaced) : textSize.font(size: 10.5, weight: .semibold))
                .monospacedDigit()
                .foregroundStyle(muted ? p.text3 : p.text1)
                .lineLimit(1)
        }
    }

    // MARK: - Main Instruments Workspace

    private func mainWorkspace(
        samples: [HistorySample],
        start: Date,
        now: Date,
        range: HistoryRange,
        f01Count: Int,
        needsScroll: Bool
    ) -> some View {
        ScrollView(.vertical, showsIndicators: needsScroll) {
            VStack(spacing: 11) {
                kpiStrip(samples: samples)
                synchronizedChartsPanel(samples: samples, start: start, now: now, range: range, f01Count: f01Count)
                bottomSplitGrid
            }
            .padding(12)
            .fixedSize(horizontal: false, vertical: true)
            .onMeasuredHeightChange { workspaceContentHeight = $0 }
        }
        .scrollDisabled(!needsScroll)
    }

    private func kpiStrip(samples: [HistorySample]) -> some View {
        let ad = state.admissionResult?.data
        let admExit = state.admissionResult?.exitCode
        let verdictText = ad.map { "\($0.decision) / \($0.reason)" } ?? MMOFormat.noData
        let verdictColor: Color = switch ad?.decision {
        case "ALLOW": p.okText
        case "UNKNOWN": p.unkText
        default: p.warnText
        }
        let verdictSub = ad != nil
            ? "\(state.admissionWindowNote) · exit \(admExit ?? 3)"
            : (state.cliErrors["admission"] ?? MMOFormat.noData)

        let leveled = samples.filter { $0.pressureLevel != nil }
        let pressureMain: String
        let pressureSub: String
        if !leveled.isEmpty {
            let normalPct = Int(round(Double(leveled.filter { $0.pressureLevel == 1 }.count) / Double(leveled.count) * 100))
            let warnPct = Int(round(Double(leveled.filter { $0.pressureLevel == 2 }.count) / Double(leveled.count) * 100))
            let critCount = leveled.filter { $0.pressureLevel == 4 }.count
            pressureMain = "\(normalPct)% NORMAL · \(warnPct)% WARN"
            pressureSub = "CRITICAL (4): \(critCount) samples · Esc → Back"
        } else {
            pressureMain = MMOFormat.noData
            pressureSub = "CRITICAL (4): \(MMOFormat.noData) · Esc → Back"
        }

        let mem = state.memoryResult?.data
        let immFree = mem?.levels.layer1.immediatelyFree.resolvedValue
        let swapUsed = mem?.levels.layer4.swapUsed.resolvedValue
        let freeSwapText = mem != nil ? "\(MMOFormat.bytes(immFree)) / \(MMOFormat.bytes(swapUsed))" : MMOFormat.noData
        let ratio = mem?.levels.layer2.compressionRatio.resolvedValue
        let sysFpText = mem != nil
            ? "\(MMOFormat.bytes(mem?.sysFootprint?.resolvedValue)) · \(ratio.map { String(format: "%.2f×", $0) } ?? MMOFormat.noData)"
            : MMOFormat.noData

        return HStack(spacing: 10) {
            kpiCard(title: "Window verdict M2", value: verdictText, valueColor: verdictColor, subtitle: verdictSub)
            kpiCard(title: "Pressure · range", value: pressureMain, valueColor: p.text1, subtitle: pressureSub)
            kpiCard(title: "Immediately free / Swap", value: freeSwapText, valueColor: p.text1, subtitle: "inactive excluded from available")
            kpiCard(title: "sys_footprint / Compression", value: sysFpText, valueColor: p.text1, subtitle: "footprint --sysFootprint (separately)")
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private func kpiCard(title: String, value: String, valueColor: Color, subtitle: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(textSize.font(size: 10.5, weight: .medium))
                .foregroundStyle(p.text3)
            Text(value)
                .font(textSize.font(size: 14, weight: .bold))
                .monospacedDigit()
                .foregroundStyle(valueColor)
                .lineLimit(1)
                .minimumScaleFactor(0.85)
            Text(subtitle)
                .font(textSize.font(size: 10))
                .foregroundStyle(p.text3)
                .lineLimit(1)
        }
        .padding(.horizontal, 11)
        .padding(.vertical, 9)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(p.bgSurface)
                .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
    }

    // MARK: - 3 Synchronized Swift Charts Tracks

    private func synchronizedChartsPanel(
        samples: [HistorySample],
        start: Date,
        now: Date,
        range: HistoryRange,
        f01Count: Int
    ) -> some View {
        let axisTicks: String = (0...6).map { i in
            let t = start.addingTimeInterval(range.durationSeconds / 6.0 * Double(i))
            return MMOFormat.clockTime(t)
        }.joined(separator: " · ")

        return VStack(spacing: 0) {
            HStack {
                Text("Synchronized charts · range \(range.headingLabel)")
                    .font(textSize.font(size: 12, weight: .semibold))
                    .foregroundStyle(p.text1)
                Spacer()
                Text(axisTicks)
                    .font(textSize.font(size: 10.5, design: .monospaced))
                    .foregroundStyle(p.text3)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(p.bgTitlebar)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            // Track 1: Pressure & memorystatus_level (%)
            trackRow(
                track: .pressure,
                title: "1. Pressure (Layer 3)",
                description: "pressure_level (1/2/4) and memorystatus_level (only %)",
                legend: [
                    ("NORMAL (1)", p.ok),
                    ("WARN (2)", p.warn),
                    ("level %", p.accent),
                ]
            ) {
                pressureChart(samples: samples, start: start, now: now)
            }

            Divider().overlay(p.border)

            // Track 2: Swap (GiB) & Pageouts/Swapouts rates
            trackRow(
                track: .swap,
                title: "2. Swap / Pageouts (Layer 4)",
                description: "vm.swapusage.used (gauge) and rate of pageouts/swapouts (counter)",
                legend: [
                    ("Swap GiB", p.segComp),
                    ("Pageouts/s", p.warn),
                    ("Swapouts/s", p.crit),
                ]
            ) {
                swapChart(samples: samples, start: start, now: now)
            }

            Divider().overlay(p.border)

            // Track 3: Layer 1 Stacked Resident Pages + F-01 markers
            trackRow(
                track: .layer1,
                title: "3. Layer 1 (Resident)",
                description: "S = free + spec + active + inactive + throttled + wired + comp · F-01",
                legend: [
                    ("Wired", p.segWired),
                    ("Compressed", p.segComp),
                    ("Active", p.segActive),
                    ("Inactive", p.segInactive),
                    ("Free", p.segFree),
                ]
            ) {
                layer1Chart(samples: samples, start: start, now: now, f01Count: f01Count)
            }
        }
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(p.bgSurface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private func trackRow<ChartContent: View>(
        track: HistoryTrack,
        title: String,
        description: String,
        legend: [(String, Color)],
        @ViewBuilder chart: () -> ChartContent
    ) -> some View {
        let highlighted = state.focusedTrack == track
        return HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 6) {
                Text(title)
                    .font(textSize.font(size: 11.5, weight: .semibold))
                    .foregroundStyle(p.text1)
                Text(description)
                    .font(textSize.font(size: 10))
                    .foregroundStyle(p.text3)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 2)
                FlowLayout(horizontalSpacing: 8, verticalSpacing: 3) {
                    ForEach(Array(legend.enumerated()), id: \.offset) { _, item in
                        HStack(spacing: 4) {
                            RoundedRectangle(cornerRadius: 2).fill(item.1).frame(width: 6, height: 6)
                            Text(item.0)
                                .font(textSize.font(size: 9.8))
                                .foregroundStyle(p.text2)
                                .fixedSize()
                        }
                    }
                }
            }
            .padding(10)
            .frame(width: 196, alignment: .topLeading)
            .overlay(alignment: .trailing) { Rectangle().fill(p.border).frame(width: 1) }

            chart()
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .frame(maxWidth: .infinity)
        }
        .frame(minHeight: 108)
        .background(highlighted ? p.accentSoft.opacity(0.45) : Color.clear)
    }

    private func pressureChart(samples: [HistorySample], start: Date, now: Date) -> some View {
        ZStack {
            if samples.isEmpty {
                emptyChartOverlay("No data · 0 samples in range · 1 per 60 s")
            } else {
                Chart {
                    // Pressure status strip along the bottom band (0..8)
                    ForEach(samples) { s in
                        if s.pressureLevel == 2 {
                            BarMark(x: .value("Time", s.timestamp), yStart: .value("Y0", 10), yEnd: .value("Y1", 100), width: .fixed(4))
                                .foregroundStyle(p.warnSoft)
                        } else if s.pressureLevel == 4 {
                            BarMark(x: .value("Time", s.timestamp), yStart: .value("Y0", 10), yEnd: .value("Y1", 100), width: .fixed(4))
                                .foregroundStyle(p.critSoft)
                        }
                        BarMark(x: .value("Time", s.timestamp), yStart: .value("Y0", 0), yEnd: .value("Y1", 8), width: .fixed(4))
                            .foregroundStyle(pressureDotColor(for: s.pressureLevel, in: p).opacity(0.9))

                        if s.isF01Triggered {
                            PointMark(x: .value("Time", s.timestamp), y: .value("F01", 98))
                                .foregroundStyle(p.warn)
                                .symbolSize(16)
                        }
                    }

                    // memorystatus_level (%) line — strictly percentage, never GB.
                    ForEach(samples.filter { $0.memorystatusLevel != nil }) { s in
                        LineMark(
                            x: .value("Time", s.timestamp),
                            y: .value("memorystatus_level %", Double(s.memorystatusLevel ?? 0))
                        )
                        .foregroundStyle(p.accent)
                        .lineStyle(StrokeStyle(lineWidth: 2.0))
                    }
                }
                .chartXScale(domain: start...now)
                .chartYScale(domain: 0...105)
                .chartXAxis {
                    AxisMarks(values: .automatic(desiredCount: 6)) { _ in
                        AxisGridLine(stroke: StrokeStyle(lineWidth: 0.75)).foregroundStyle(p.chartGrid)
                    }
                }
                .chartYAxis {
                    AxisMarks(position: .leading, values: [40, 70, 100]) { val in
                        AxisGridLine(stroke: StrokeStyle(lineWidth: 0.75)).foregroundStyle(p.chartGrid)
                        AxisValueLabel {
                            if let n = val.as(Int.self) {
                                Text("\(n)%")
                                    .font(textSize.font(size: 9.5, design: .monospaced))
                                    .foregroundStyle(p.chartAxis)
                            }
                        }
                    }
                }
            }
        }
        .frame(height: 98)
    }

    private func swapChart(samples: [HistorySample], start: Date, now: Date) -> some View {
        let gib = Double(1024 * 1024 * 1024)
        let maxSwapGiB = max(1.0, ceil((samples.compactMap(\.swapUsedBytes).map { Double($0) / gib }.max() ?? 0.0)))
        let poRates = HistorySample.rateSeries(samples, keyPath: \.pageouts)
        let soRates = HistorySample.rateSeries(samples, keyPath: \.swapouts)
        let maxRate = max(1.0, (poRates.compactMap { $0 } + soRates.compactMap { $0 }).max() ?? 1.0)

        return ZStack {
            if samples.isEmpty {
                emptyChartOverlay("No data · 0 samples in range · 1 per 60 s")
            } else {
                Chart {
                    // Pageouts/s and Swapouts/s normalized bars
                    ForEach(Array(samples.enumerated()), id: \.element.id) { idx, s in
                        if let po = poRates[idx], po > 0 {
                            let scaled = (po / maxRate) * maxSwapGiB * 0.85
                            BarMark(x: .value("Time", s.timestamp), y: .value("Pageouts", scaled), width: .fixed(4))
                                .foregroundStyle(p.warn.opacity(0.78))
                        }
                        if let so = soRates[idx], so > 0 {
                            let scaled = (so / maxRate) * maxSwapGiB * 0.85
                            BarMark(x: .value("Time", s.timestamp), y: .value("Swapouts", scaled), width: .fixed(3))
                                .foregroundStyle(p.crit.opacity(0.82))
                        }
                    }

                    // Swap used (GiB) area + line
                    ForEach(samples.filter { $0.swapUsedBytes != nil }) { s in
                        let val = Double(s.swapUsedBytes ?? 0) / gib
                        AreaMark(x: .value("Time", s.timestamp), y: .value("Swap GiB", val))
                            .foregroundStyle(p.segComp.opacity(0.16))
                        LineMark(x: .value("Time", s.timestamp), y: .value("Swap GiB", val))
                            .foregroundStyle(p.segComp)
                            .lineStyle(StrokeStyle(lineWidth: 2.0))
                    }
                }
                .chartXScale(domain: start...now)
                .chartYScale(domain: 0...(maxSwapGiB * 1.05))
                .chartXAxis {
                    AxisMarks(values: .automatic(desiredCount: 6)) { _ in
                        AxisGridLine(stroke: StrokeStyle(lineWidth: 0.75)).foregroundStyle(p.chartGrid)
                    }
                }
                .chartYAxis {
                    AxisMarks(position: .leading, values: [0, maxSwapGiB / 2.0, maxSwapGiB]) { val in
                        AxisGridLine(stroke: StrokeStyle(lineWidth: 0.75)).foregroundStyle(p.chartGrid)
                        AxisValueLabel {
                            if let n = val.as(Double.self) {
                                Text(String(format: "%.1f GiB", n))
                                    .font(textSize.font(size: 9.5, design: .monospaced))
                                    .foregroundStyle(p.chartAxis)
                            }
                        }
                    }
                }
            }
        }
        .frame(height: 98)
    }

    private struct Layer1Point: Identifiable {
        let id: String
        let timestamp: Date
        let category: String
        let fraction: Double
    }

    private func layer1Chart(samples: [HistorySample], start: Date, now: Date, f01Count: Int) -> some View {
        let tol = samples.last?.residualTolerance ?? state.memoryResult?.data?.levels.layer1.residualTolerance
        let validSamples = samples.filter {
            $0.usablePages != nil && ($0.usablePages ?? 0) > 0 &&
            $0.wiredPages != nil && $0.compressorOccupiedPages != nil &&
            $0.activePages != nil && $0.inactivePages != nil &&
            $0.freePages != nil && $0.speculativePages != nil
        }

        let stackedPoints: [Layer1Point] = validSamples.flatMap { s -> [Layer1Point] in
            let u = Double(s.usablePages ?? 1)
            let ts = s.timestamp
            let baseId = String(Int(ts.timeIntervalSince1970))
            return [
                Layer1Point(id: "\(baseId)-w", timestamp: ts, category: "Wired", fraction: Double(s.wiredPages ?? 0) / u),
                Layer1Point(id: "\(baseId)-c", timestamp: ts, category: "Compressed", fraction: Double(s.compressorOccupiedPages ?? 0) / u),
                Layer1Point(id: "\(baseId)-a", timestamp: ts, category: "Active", fraction: Double(s.activePages ?? 0) / u),
                Layer1Point(id: "\(baseId)-i", timestamp: ts, category: "Inactive", fraction: Double((s.inactivePages ?? 0) + (s.throttledPages ?? 0)) / u),
                Layer1Point(id: "\(baseId)-f", timestamp: ts, category: "Free", fraction: Double((s.freePages ?? 0) + (s.speculativePages ?? 0)) / u),
            ]
        }

        return VStack(alignment: .leading, spacing: 3) {
            Text("▲ F-01: residual outside \(tol?.label ?? MMOFormat.noData) pages (\(f01Count) samples)")
                .font(textSize.font(size: 9.8, design: .monospaced))
                .foregroundStyle(p.warnText)

            ZStack {
                if validSamples.isEmpty {
                    emptyChartOverlay("No data · 0 samples in range · 1 per 60 s")
                } else {
                    Chart {
                        ForEach(stackedPoints) { pt in
                            AreaMark(
                                x: .value("Time", pt.timestamp),
                                y: .value("Share", pt.fraction),
                                stacking: .standard
                            )
                            .foregroundStyle(by: .value("Category", pt.category))
                        }
                        // F-01 markers at top edge
                        ForEach(samples.filter(\.isF01Triggered)) { s in
                            PointMark(x: .value("Time", s.timestamp), y: .value("F01", 1.06))
                                .foregroundStyle(p.warn)
                                .symbolSize(14)
                        }
                    }
                    .chartForegroundStyleScale([
                        "Wired": p.segWired.opacity(0.85),
                        "Compressed": p.segComp.opacity(0.82),
                        "Active": p.segActive.opacity(0.78),
                        "Inactive": p.segInactive.opacity(0.72),
                        "Free": p.segFree.opacity(0.72),
                    ])
                    .chartLegend(.hidden)
                    .chartXScale(domain: start...now)
                    .chartYScale(domain: 0...1.12)
                    .chartXAxis {
                        AxisMarks(values: .automatic(desiredCount: 6)) { _ in
                            AxisGridLine(stroke: StrokeStyle(lineWidth: 0.75)).foregroundStyle(p.chartGrid)
                        }
                    }
                    .chartYAxis(.hidden)
                }
            }
            .frame(height: 82)
        }
    }

    private func emptyChartOverlay(_ message: String) -> some View {
        ZStack {
            RoundedRectangle(cornerRadius: 6).fill(p.bgInset)
            Text(message)
                .font(textSize.font(size: 10.5))
                .foregroundStyle(p.text3)
        }
    }

    // MARK: - Bottom Split: Layers 0-5 Accounting + Top Processes

    private var bottomSplitGrid: some View {
        HStack(alignment: .top, spacing: 11) {
            layersAccountingCard
                .frame(maxWidth: .infinity)
            topProcessesTableCard
                .frame(maxWidth: .infinity)
        }
    }

    private var layersAccountingCard: some View {
        let mem = state.memoryResult?.data
        let env = state.memoryResult?.envelope
        let l0 = mem?.levels.layer0
        let l1 = mem?.levels.layer1
        let l2 = mem?.levels.layer2
        let l3 = mem?.levels.layer3
        let l4 = mem?.levels.layer4
        let l5 = mem?.levels.layer5
        let ps = l0?.pageSize.resolvedValue
        let residual = l1?.residual.resolvedValue
        let tol = l1?.residualTolerance
        let within: Bool = {
            guard let residual, let tol else { return false }
            return tol.contains(residual)
        }()
        let isF01 = (mem?.inconsistentSnapshot == true) || !within

        func pgGiB(_ pages: Int?) -> String {
            guard let pages, let ps else { return MMOFormat.noData }
            return MMOFormat.gibNumber(pages * ps)
        }

        let recent = Array(state.mergedSamples.suffix(2))
        let poRate = recent.count == 2 ? HistorySample.rateSeries(recent, keyPath: \.pageouts).last ?? nil : nil
        let soRate = recent.count == 2 ? HistorySample.rateSeries(recent, keyPath: \.swapouts).last ?? nil : nil

        return VStack(spacing: 0) {
            HStack {
                let snapTime = mem?.timestampDate.map { " (snapshot \(MMOFormat.clockTime($0, withSeconds: true)))" } ?? ""
                Text("Memory accounting 0–5\(snapTime)")
                    .font(textSize.font(size: 12, weight: .semibold))
                Spacer()
                if mem != nil {
                    PillBadge(
                        "\(isF01 ? "F-01 · " : "")residual \(MMOFormat.signedInteger(residual)) pages",
                        variant: isF01 ? .warn : .ok,
                        palette: p
                    )
                } else {
                    PillBadge(MMOFormat.noData, variant: .unk, palette: p)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(p.bgTitlebar)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            if let mem, let l0, let l1, let l2, let l3, let l4, let l5 {
                VStack(spacing: 0) {
                    layerRow(
                        layer: "0. Physical",
                        detail: "hw.memsize \(MMOFormat.bytes(l0.memsize.resolvedValue)) · usable \(MMOFormat.bytes(l0.memsizeUsable.resolvedValue)) (\(MMOFormat.integer(l0.usablePages.resolvedValue)) pages × \(ps.map { "\($0 / 1024)" } ?? MMOFormat.noData) KiB) · reserved \(MMOFormat.bytes(l0.reserved.resolvedValue))",
                        badge: PillBadge(l0.memsize.provenance.rawValue, variant: .ok, palette: p)
                    )
                    layerRow(
                        layer: "1. Resident (S)",
                        detail: "S = \(MMOFormat.integer(l1.sum.resolvedValue)) pages (wired \(pgGiB(l1.wired.resolvedValue)) · comp \(pgGiB(l1.compressorOccupied.resolvedValue)) · active \(pgGiB(l1.active.resolvedValue)) · inactive \(pgGiB(l1.inactive.resolvedValue)) · throttled \(pgGiB(l1.throttled.resolvedValue)) · spec \(pgGiB(l1.speculative.resolvedValue)) · free \(pgGiB(l1.free.resolvedValue)) GiB)",
                        badge: PillBadge("residual \(MMOFormat.signedInteger(residual))", variant: within ? .ok : .warn, palette: p)
                    )
                    let ratioStr = l2.compressionRatio.resolvedValue.map { String(format: "%.2f×", $0) } ?? MMOFormat.noData
                    layerRow(
                        layer: "2. Properties (outside S)",
                        detail: "file_backed \(pgGiB(l2.fileBacked.resolvedValue)) GiB · anonymous \(pgGiB(l2.anonymous.resolvedValue)) GiB · purgeable \(MMOFormat.bytes(l2.purgeableUpperBound.resolvedValue)) · compression \(ratioStr)",
                        badge: PillBadge("Separate from S", variant: .neutral, palette: p)
                    )
                    let pLv = l3.pressureLevel.resolvedValue
                    let pName = l3.pressureState.resolvedValue ?? MMOFormat.pressureName(for: pLv)
                    let mslStr = l3.memorystatusLevel.resolvedValue.map { "\($0)%" } ?? MMOFormat.noData
                    layerRow(
                        layer: "3. Pressure",
                        detail: "pressure_level = \(pLv.map(String.init) ?? MMOFormat.noData) (\(pName)) · memorystatus_level = \(mslStr) (no conversion to GB)",
                        badge: PillBadge(pName, variant: pressureVariant(for: pLv), palette: p)
                    )
                    let poTxt = poRate.map { MMOFormat.rate($0) } ?? "\(MMOFormat.integer(l4.pageouts.resolvedValue)) since boot"
                    let soTxt = soRate.map { MMOFormat.rate($0) } ?? "\(MMOFormat.integer(l4.swapouts.resolvedValue)) since boot"
                    let compTxt = MMOFormat.integer(l4.diagnostics?.compressions?.resolvedValue)
                    let trendActive = (poRate ?? 0) > 0 || (soRate ?? 0) > 0
                    layerRow(
                        layer: "4. Trend",
                        detail: "swap_used \(MMOFormat.bytes(l4.swapUsed.resolvedValue)) · pageouts \(poTxt) · swapouts \(soTxt) · compressions \(compTxt) since boot",
                        badge: PillBadge(
                            poRate == nil ? "NEEDS 2 SAMPLES" : (trendActive ? "ACTIVE" : "STABLE"),
                            variant: poRate == nil ? .neutral : (trendActive ? .warn : .ok),
                            palette: p
                        )
                    )
                    layerRow(
                        layer: "5. Estimates UI",
                        detail: l5.omitted ? "App Memory, Cached Files, Memory Used — omitted (not reconciled with Activity Monitor)" : MMOFormat.noData,
                        badge: PillBadge(l5.omitted ? "OMITTED" : MMOFormat.noData, variant: .neutral, palette: p),
                        showDivider: false
                    )
                }

                HStack {
                    Text("Invariant 3: residual \(MMOFormat.signedInteger(residual)) \(within ? "within" : "outside") \(tol?.label ?? MMOFormat.noData) pages (M1, \(env?.build ?? MMOFormat.noData)) → \(l1.reconciliation.resolvedValue ?? "UNKNOWN") · inconsistent_snapshot=\(String(mem.inconsistentSnapshot))")
                        .font(textSize.font(size: 10))
                        .foregroundStyle(p.text3)
                        .lineLimit(1)
                    Spacer()
                    Text("schema_version=\(env?.schemaVersion ?? 1)")
                        .font(textSize.font(size: 10, design: .monospaced))
                        .foregroundStyle(p.text3)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(p.bgInset)
                .overlay(alignment: .top) { Rectangle().fill(p.border).frame(height: 1) }
            } else {
                Text(state.cliErrors["memory"] ?? MMOFormat.noData)
                    .font(textSize.font(size: 11))
                    .foregroundStyle(p.text3)
                    .padding(14)
            }
        }
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(p.bgSurface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private func layerRow(layer: String, detail: String, badge: PillBadge, showDivider: Bool = true) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Text(layer)
                .font(textSize.font(size: 11, weight: .semibold))
                .foregroundStyle(p.text1)
                .frame(width: round(115 * textSize.scale), alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
            Text(detail)
                .font(textSize.font(size: 11))
                .monospacedDigit()
                .foregroundStyle(p.text2)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
            badge
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .overlay(alignment: .bottom) {
            if showDivider { Rectangle().fill(p.border).frame(height: 1) }
        }
    }

    private var topProcessesTableCard: some View {
        let top = state.topProcesses(knownLimit: 5, unknownLimit: 3)
        let rows = top.known.map { ($0, true) } + top.unknown.map { ($0, false) }

        return VStack(spacing: 0) {
            HStack {
                Text("Top processes · ri_phys_footprint")
                    .font(textSize.font(size: 12, weight: .semibold))
                Spacer()
                PillBadge(state.coverageText, variant: .neutral, palette: p)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(p.bgTitlebar)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            // Header row
            let pidColWidth = round(56 * textSize.scale)
            let fpColWidth = round(84 * textSize.scale)
            let rssColWidth = round(102 * textSize.scale)
            HStack {
                Text("Process").frame(maxWidth: .infinity, alignment: .leading)
                Text("PID").frame(width: pidColWidth, alignment: .trailing)
                Text("Footprint").frame(width: fpColWidth, alignment: .trailing)
                Text("RSS (secondary.)").frame(width: rssColWidth, alignment: .trailing)
            }
            .font(textSize.font(size: 10, weight: .semibold))
            .foregroundStyle(p.text3)
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(p.bgInset)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            if rows.isEmpty {
                Text(state.cliErrors["processes"] ?? MMOFormat.noData)
                    .font(textSize.font(size: 11))
                    .foregroundStyle(p.text3)
                    .padding(14)
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { idx, entry in
                        let (proc, isKnown) = entry
                        HStack {
                            Text(state.displayName(for: proc))
                                .font(textSize.font(size: 11))
                                .foregroundStyle(p.text1)
                                .lineLimit(1)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Text(String(proc.pid))
                                .font(textSize.font(size: 11, design: .monospaced))
                                .foregroundStyle(p.text2)
                                .frame(width: pidColWidth, alignment: .trailing)
                            if isKnown, let bytes = proc.footprintBytes {
                                Text(MMOFormat.bytes(bytes))
                                    .font(textSize.font(size: 11, weight: .bold))
                                    .monospacedDigit()
                                    .foregroundStyle(p.text1)
                                    .frame(width: fpColWidth, alignment: .trailing)
                            } else {
                                Text("UNKNOWN")
                                    .font(textSize.font(size: 10.5, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(p.unkText)
                                    .frame(width: fpColWidth, alignment: .trailing)
                            }
                            Text(MMOFormat.bytes(proc.rssBytes))
                                .font(textSize.font(size: 11))
                                .monospacedDigit()
                                .foregroundStyle(p.text3)
                                .frame(width: rssColWidth, alignment: .trailing)
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6.5)
                        .overlay(alignment: .bottom) {
                            if idx < rows.count - 1 { Rectangle().fill(p.border).frame(height: 1) }
                        }
                    }
                }
            }

            Spacer(minLength: 0)

            HStack {
                Text("Total RSS is never published. Other users’ processes without root → UNKNOWN (EPERM), never 0.")
                    .font(textSize.font(size: 10))
                    .foregroundStyle(p.text3)
                Spacer(minLength: 6)
                Text("sys_fp: \(MMOFormat.bytes(state.memoryResult?.data?.sysFootprint?.resolvedValue))")
                    .font(textSize.font(size: 10, design: .monospaced))
                    .foregroundStyle(p.text3)
                    .fixedSize()
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(p.bgInset)
            .overlay(alignment: .top) { Rectangle().fill(p.border).frame(height: 1) }
        }
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(p.bgSurface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }
}
