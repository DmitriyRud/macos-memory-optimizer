import AppKit
import SwiftUI
import MMOCore

/// Screen A: Menu Bar Popover (448 pt at the default size), matching `mmo-ui-en-popover-dark.png` and `mmo-ui-en-popover-light.png`.
public struct PopoverView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    @AppStorage(AdmitTarget.modelSettingsKey) private var admitModel: String = AdmitTarget.defaultModel
    @AppStorage(AdmitTarget.contextSettingsKey) private var admitContext: String = String(AdmitTarget.defaultContextTokens)
    @Bindable var state: AppState
    let onOpenSettings: () -> Void
    let onOpenHistory: () -> Void
    let onOpenPlan: () -> Void

    @State private var headerHeight: CGFloat = 0
    @State private var statusHeight: CGFloat = 0
    @State private var tabsHeight: CGFloat = 0
    @State private var bodyHeight: CGFloat = 0
    @State private var footerHeight: CGFloat = 0

    private var p: ThemePalette { state.palette }

    public var body: some View {
        let popoverWidth = min(textSize.popoverWidth, ScreenBounds.maxPopoverWidth)
        let chromeHeight = headerHeight + statusHeight + tabsHeight + footerHeight
        let maxBodyHeight = max(220, ScreenBounds.maxPopoverHeight - chromeHeight)
        let needsScroll = bodyHeight > maxBodyHeight

        VStack(spacing: 0) {
            headerSection
                .onMeasuredHeightChange { headerHeight = $0 }
            statusGridSection
                .onMeasuredHeightChange { statusHeight = $0 }
            tabsBarSection
                .onMeasuredHeightChange { tabsHeight = $0 }

            ScrollView(.vertical, showsIndicators: needsScroll) {
                VStack(spacing: 8) {
                    switch state.activePopoverTab {
                    case .overview:
                        overviewTab
                    case .services:
                        servicesTab
                    case .plan:
                        planTab
                    }
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
                .fixedSize(horizontal: false, vertical: true)
                .onMeasuredHeightChange { bodyHeight = $0 }
            }
            .scrollDisabled(!needsScroll)
            .frame(height: bodyHeight > 0 ? min(bodyHeight, maxBodyHeight) : nil)
            .frame(maxHeight: maxBodyHeight)

            footerSection
                .onMeasuredHeightChange { footerHeight = $0 }
        }
        .frame(width: popoverWidth)
        .fixedSize(horizontal: false, vertical: true)
        .background(p.bgPopover)
        .foregroundStyle(p.text1)
        .font(textSize.font(size: 13))
        .preferredColorScheme(state.theme.colorScheme)
    }

    // MARK: - Header

    private var headerSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                HStack(spacing: 7) {
                    Text("mmo")
                        .font(textSize.font(size: 14, weight: .bold))
                        .foregroundStyle(p.text1)
                    PillBadge("\(state.canApplyPlan ? "apply" : "RO") · v\(appVersion)", variant: .neutral, palette: p)
                }
                Spacer()
                Button(action: onOpenSettings) {
                    Label("Settings…", systemImage: "gearshape")
                        .labelStyle(.iconOnly)
                }
                .buttonStyle(.plain)
                .help("Settings…")
                ThemeToggleView(theme: $state.theme)
                Button {
                    NSApplication.shared.terminate(nil)
                } label: {
                    Image(systemName: "power")
                        .font(textSize.font(size: 11, weight: .semibold))
                        .foregroundStyle(p.text2)
                        .frame(width: 26, height: 26)
                        .background(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .fill(p.bgSurface)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .strokeBorder(p.borderStrong, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
                .help("Quit macOS Memory Optimizer")
                .accessibilityLabel("Quit")
            }

            HStack {
                Text(state.headerMetaText)
                    .font(textSize.font(size: 11, design: .monospaced))
                    .foregroundStyle(p.text3)
                    .lineLimit(1)
                Spacer(minLength: 6)
                Text(state.dataSourceStatusText)
                    .font(textSize.font(size: 11, design: .monospaced))
                    .foregroundStyle(p.text3)
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 10)
        .padding(.bottom, 9)
        .overlay(alignment: .bottom) {
            Rectangle().fill(p.border).frame(height: 1)
        }
    }

    // MARK: - Top 2-Column Status Grid

    private var statusGridSection: some View {
        HStack(spacing: 8) {
            // Left: Pressure · Layer 3
            VStack(alignment: .leading, spacing: 3) {
                Text("PRESSURE · LAYER 3")
                    .font(textSize.font(size: 10, weight: .semibold))
                    .tracking(0.3)
                    .foregroundStyle(p.text3)
                HStack(spacing: 6) {
                    Text(state.pressureStateName)
                        .font(textSize.font(size: 13.5, weight: .bold))
                        .foregroundStyle(p.text1)
                    Spacer(minLength: 2)
                    if let level = state.pressureLevel {
                        PillBadge(
                            "level \(level)",
                            variant: pressureVariant(for: level),
                            dotColor: pressureDotColor(for: level, in: p),
                            palette: p
                        )
                    } else {
                        PillBadge("—", variant: .unk, palette: p)
                    }
                }
                Text("vm_pressure_level = \(state.pressureLevel.map(String.init) ?? MMOFormat.noData)")
                    .font(textSize.font(size: 10, design: .monospaced))
                    .foregroundStyle(p.text2)
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 7)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(p.bgSurface)
                    .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).strokeBorder(p.border, lineWidth: 1))
            )

            // Right: LOCAL_AI · Policy M2
            let verdict = state.verdictPresentation
            VStack(alignment: .leading, spacing: 3) {
                Text("LOCAL_AI · POLICY M2")
                    .font(textSize.font(size: 10, weight: .semibold))
                    .tracking(0.3)
                    .foregroundStyle(p.text3)
                HStack(spacing: 6) {
                    Text(verdict.popoverTitle)
                        .font(textSize.font(size: 13.5, weight: .bold))
                        .foregroundStyle(p.text1)
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                    Spacer(minLength: 2)
                    PillBadge(verdict.popoverBadgeText, variant: pillVariant(for: verdict.tone), palette: p)
                }
                Text(verdict.popoverSubtitle)
                    .font(textSize.font(size: 10))
                    .foregroundStyle(p.text2)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 7)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(p.bgSurface)
                    .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).strokeBorder(p.border, lineWidth: 1))
            )
        }
        .fixedSize(horizontal: false, vertical: true)
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .background(p.bgInset)
        .overlay(alignment: .bottom) {
            Rectangle().fill(p.border).frame(height: 1)
        }
    }

    // MARK: - Tabs Bar

    private var tabsBarSection: some View {
        HStack(alignment: .bottom, spacing: 4) {
            ForEach(PopoverTab.allCases) { tab in
                let selected = state.activePopoverTab == tab
                Button {
                    state.activePopoverTab = tab
                } label: {
                    VStack(spacing: 5) {
                        Text(tab.rawValue)
                            .font(textSize.font(size: 12, weight: .semibold))
                            .foregroundStyle(selected ? p.accentText : p.text2)
                            .fixedSize()
                            .padding(.horizontal, 6)
                            .padding(.top, 5)
                        Rectangle()
                            .fill(selected ? p.accent : Color.clear)
                            .frame(height: 2)
                    }
                }
                .buttonStyle(.plain)
            }
            Spacer(minLength: 6)
            Text(snapshotMetaText)
                .font(textSize.font(size: 10.5))
                .monospacedDigit()
                .foregroundStyle(p.text3)
                .lineLimit(1)
                .fixedSize()
                .padding(.bottom, 7)
        }
        .padding(.horizontal, 14)
        .overlay(alignment: .bottom) {
            Rectangle().fill(p.border).frame(height: 1)
        }
    }

    private var snapshotMetaText: String {
        if let date = state.memoryResult?.data?.timestampDate {
            return "60 s · snapshot \(MMOFormat.clockTime(date))"
        }
        return "60 s · no snapshot"
    }

    // MARK: - Tab 1: Overview

    private var overviewTab: some View {
        VStack(spacing: 9) {
            layer1Card
            memoryTilesGrid
            sparklineCard
            topProcessesCard
            overviewPlanStrip
        }
    }

    private var layer1Card: some View {
        let mem = state.memoryResult?.data
        let l0 = mem?.levels.layer0
        let l1 = mem?.levels.layer1
        let pageSize = l0?.pageSize.resolvedValue
        let usable = l0?.memsizeUsable.resolvedValue
        let sumPages = l1?.sum.resolvedValue

        let segments: [(String, Int?, Color, Bool)] = [
            ("Wired", l1?.wired.resolvedValue, p.segWired, false),
            ("Compressed", l1?.compressorOccupied.resolvedValue, p.segComp, false),
            ("Active", l1?.active.resolvedValue, p.segActive, false),
            ("Inactive", l1?.inactive.resolvedValue, p.segInactive, false),
            ("Throttled", l1?.throttled.resolvedValue, p.segThrottled, true),
            ("Spec", l1?.speculative.resolvedValue, p.segSpec, false),
            ("Free", l1?.free.resolvedValue, p.segFree, false),
        ]

        return SectionCard(palette: p) {
            HStack {
                Text("Layer 1 · Resident (S)")
                    .font(textSize.font(size: 11.5, weight: .semibold))
                    .foregroundStyle(p.text1)
                Spacer()
                if let usable, let pageSize {
                    Text("\(MMOFormat.gibNumber(usable)) GiB usable · \(pageSize / 1024) KiB/page")
                        .font(textSize.font(size: 10.5, design: .monospaced))
                        .foregroundStyle(p.text3)
                } else {
                    Text(MMOFormat.noData)
                        .font(textSize.font(size: 10.5, design: .monospaced))
                        .foregroundStyle(p.text3)
                }
            }

            // Segmented resident bar
            GeometryReader { geo in
                HStack(spacing: 0) {
                    if let sumPages, sumPages > 0 {
                        ForEach(Array(segments.enumerated()), id: \.offset) { _, seg in
                            if let pages = seg.1, pages > 0 {
                                Rectangle()
                                    .fill(seg.2)
                                    .frame(width: max(1, geo.size.width * CGFloat(pages) / CGFloat(sumPages)))
                            }
                        }
                    } else {
                        Rectangle().fill(p.bgSurface2)
                    }
                }
            }
            .frame(height: 8)
            .clipShape(RoundedRectangle(cornerRadius: 4, style: .continuous))

            // Legend items wrapping cleanly without truncation
            if let pageSize, sumPages != nil {
                let visibleSegments = segments.filter { seg in
                    guard let pages = seg.1 else { return false }
                    return !(seg.3 && pages == 0)
                }
                FlowLayout(horizontalSpacing: 10, verticalSpacing: 4) {
                    ForEach(Array(visibleSegments.enumerated()), id: \.offset) { idx, seg in
                        let bytes = (seg.1 ?? 0) * pageSize
                        let suffix = idx == visibleSegments.count - 1 ? " GiB" : ""
                        HStack(spacing: 4) {
                            RoundedRectangle(cornerRadius: 2)
                                .fill(seg.2)
                                .frame(width: 6, height: 6)
                            Text("\(seg.0) \(MMOFormat.gibNumber(bytes))\(suffix)")
                                .font(textSize.font(size: 10))
                                .monospacedDigit()
                                .foregroundStyle(p.text2)
                                .fixedSize()
                        }
                    }
                }
            } else {
                Text(MMOFormat.noData)
                    .font(textSize.font(size: 10.5))
                    .foregroundStyle(p.text3)
            }

            // F-01 reconciliation banner
            let residual = l1?.residual.resolvedValue
            let tolerance = l1?.residualTolerance
            let recon = l1?.reconciliation.resolvedValue ?? MMOFormat.noData
            let within: Bool = {
                guard let residual, let tolerance else { return false }
                return tolerance.contains(residual)
            }()
            HStack(spacing: 6) {
                if let residual, let tolerance {
                    Text("F-01: residual = \(MMOFormat.signedInteger(residual)) pages (\(within ? "within" : "outside") \(tolerance.label) pages) · \(recon)")
                        .font(textSize.font(size: 10.5, weight: .medium))
                        .foregroundStyle(p.warnText)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text("Reconciliation: \(MMOFormat.noData)")
                        .font(textSize.font(size: 10.5))
                        .foregroundStyle(p.text3)
                }
                Spacer(minLength: 4)
                if let mem {
                    Text(mem.inconsistentSnapshot ? "inconsistent" : "consistent")
                        .font(textSize.font(size: 10.5, design: .monospaced))
                        .foregroundStyle(p.warnText)
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(p.warnSoft)
                    .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(p.warnBorder, lineWidth: 1))
            )
        }
    }

    private var memoryTilesGrid: some View {
        let mem = state.memoryResult?.data
        let l1 = mem?.levels.layer1
        let l2 = mem?.levels.layer2
        let l4 = mem?.levels.layer4

        let swapSubtitle: String = {
            guard let l4 else { return MMOFormat.noData }
            let recent = Array(state.mergedSamples.suffix(2))
            let trend: String
            if recent.count == 2,
               let s0 = recent[0].swapUsedBytes,
               let s1 = recent[1].swapUsedBytes {
                let dt = recent[1].timestamp.timeIntervalSince(recent[0].timestamp)
                let ds = s1 - s0
                let rateBytes = dt > 0 ? Int(round(Double(ds) / dt)) : 0
                trend = (ds == 0 ? "stable · " : "") + "Δ \(MMOFormat.bytes(rateBytes))/s"
            } else {
                trend = "Δ needs 2 samples"
            }
            return "\(trend) · pageouts \(MMOFormat.integer(l4.pageouts.resolvedValue)) since boot"
        }()

        let mslText = state.memorystatusLevelPercent.map { "\($0) %" } ?? MMOFormat.noData
        let ratioText = l2?.compressionRatio.resolvedValue.map { String(format: "%.2f×", $0) } ?? MMOFormat.noData

        return LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
            MetricTile(
                title: "Immediately free",
                value: MMOFormat.bytes(l1?.immediatelyFree.resolvedValue),
                subtitle: "(free + speculative), without inactive",
                palette: p
            )
            MetricTile(
                title: "Swap · Layer 4",
                value: MMOFormat.bytes(l4?.swapUsed.resolvedValue),
                subtitle: swapSubtitle,
                palette: p
            )
            // memorystatus_level strictly in %, never converted to GB.
            MetricTile(
                title: "memorystatus_level",
                value: mslText,
                subtitle: "only %, no conversion to GB",
                palette: p
            )
            MetricTile(
                title: "sys_footprint + compression",
                value: MMOFormat.bytes(mem?.sysFootprint?.resolvedValue),
                subtitle: "compression \(ratioText) (stored / occupied)",
                palette: p
            )
        }
    }

    private var sparklineCard: some View {
        SectionCard(palette: p) {
            HStack(alignment: .top) {
                Text("History · last 2 hours (this session)")
                    .font(textSize.font(size: 11.5, weight: .semibold))
                    .foregroundStyle(p.text1)
                Spacer(minLength: 6)
                Text("pressure · memorystatus_level % · swap")
                    .font(textSize.font(size: 10))
                    .foregroundStyle(p.text3)
                    .multilineTextAlignment(.trailing)
            }
            PopoverSparklineChart(samples: state.mergedSamples, palette: p)
        }
    }

    private var topProcessesCard: some View {
        let top = state.topProcesses(knownLimit: 4, unknownLimit: 2)
        return SectionCard(palette: p) {
            HStack {
                Text("Top processes · physical footprint")
                    .font(textSize.font(size: 11.5, weight: .semibold))
                    .foregroundStyle(p.text1)
                Spacer()
                PillBadge(state.coverageText, variant: .neutral, palette: p)
            }

            if top.known.isEmpty && top.unknown.isEmpty {
                Text(state.cliErrors["processes"] ?? MMOFormat.noData)
                    .font(textSize.font(size: 11))
                    .foregroundStyle(p.text3)
            } else {
                VStack(spacing: 4) {
                    ForEach(top.known) { proc in
                        processRow(proc, isKnown: true)
                    }
                    ForEach(top.unknown) { proc in
                        processRow(proc, isKnown: false)
                    }
                }
            }

            Text("Metric: ri_phys_footprint. Names come from launchd labels when a job owns the PID; otherwise only the PID is shown. Total RSS is never calculated. Other users’ processes without root show UNKNOWN, never zero.")
                .font(textSize.font(size: 9.8))
                .foregroundStyle(p.text3)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func processRow(_ proc: ProcessItem, isKnown: Bool) -> some View {
        HStack(spacing: 6) {
            Text(state.displayName(for: proc))
                .font(textSize.font(size: 11, weight: .medium))
                .foregroundStyle(p.text1)
                .lineLimit(1)
            Text("pid \(String(proc.pid))")
                .font(textSize.font(size: 10.5, design: .monospaced))
                .foregroundStyle(p.text3)
            Spacer(minLength: 4)
            if isKnown, let bytes = proc.footprintBytes {
                Text(MMOFormat.bytes(bytes))
                    .font(textSize.font(size: 11, weight: .semibold))
                    .monospacedDigit()
                    .foregroundStyle(p.text1)
            } else {
                // Foreign processes without root strictly display UNKNOWN, never 0.
                Text("UNKNOWN · without root")
                    .font(textSize.font(size: 10.5, weight: .semibold, design: .monospaced))
                    .foregroundStyle(p.unkText)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(p.bgSurface2)
        )
    }

    private var overviewPlanStrip: some View {
        let sub: String
        if let plan = state.planResult?.data {
            sub = "\(plan.items.count) candidates in \(plan.domain) · graph_complete=\(plan.graphComplete) · exact_rollback=\(plan.hasExactRollback)"
        } else {
            sub = state.planUnavailableMessage ?? "Plan unavailable"
        }
        return PlanStripView(
            title: "Plan S1 · preview (--dry-run)",
            subtitle: sub,
            buttonLabel: "Details →",
            palette: p,
            action: onOpenPlan
        )
    }

    // MARK: - Tab 2: Services

    private var servicesTab: some View {
        let svcData = state.servicesResult?.data
        let plan = state.planResult?.data

        return VStack(spacing: 9) {
            if let svcData {
                let grouped = Dictionary(grouping: svcData.items, by: \.domain)
                let domains = grouped.keys.sorted { ($0 == "system" ? 1 : 0) < ($1 == "system" ? 1 : 0) }
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                    ForEach(domains, id: \.self) { dom in
                        let items = grouped[dom] ?? []
                        let counts = Dictionary(grouping: items, by: { $0.protection.protectionClass })
                            .mapValues(\.count)
                            .sorted { $0.value > $1.value }
                            .map { "\($0.value) \($0.key)" }
                            .joined(separator: " · ")
                        let extra = (plan?.domain == dom)
                            ? " · \(plan?.items.count ?? 0) candidates S1"
                            : (dom == "system" ? " · never planned" : "")
                        MetricTile(
                            title: "Domain \(dom)",
                            value: "\(items.count) services",
                            subtitle: counts + extra,
                            palette: p
                        )
                    }
                }

                SectionCard(palette: p) {
                    HStack {
                        Text("Inventory limits")
                            .font(textSize.font(size: 11.5, weight: .semibold))
                        Spacer()
                        PillBadge(
                            svcData.graphComplete ? "graph complete" : "partial graph",
                            variant: svcData.graphComplete ? .ok : .warn,
                            palette: p
                        )
                    }
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(svcData.limitations, id: \.self) { lim in
                            Text(lim)
                                .font(textSize.font(size: 10))
                                .foregroundStyle(p.text3)
                        }
                    }
                }

                // One sample per protection class from the user domain (running jobs first).
                let guiDomain = domains.first(where: { $0.hasPrefix("gui/") }) ?? domains.first ?? "gui"
                let sampleItems: [ServiceRecord] = {
                    var seen: Set<String> = []
                    return svcData.items
                        .filter { $0.domain == guiDomain }
                        .sorted { ($0.running.state == "RUNNING" ? 1 : 0) > ($1.running.state == "RUNNING" ? 1 : 0) }
                        .filter { rec in
                            let cls = rec.protection.protectionClass
                            if seen.contains(cls) { return false }
                            seen.insert(cls)
                            return true
                        }
                        .prefix(4)
                        .map { $0 }
                }()

                SectionCard(palette: p) {
                    HStack {
                        Text("Service sample \(guiDomain)")
                            .font(textSize.font(size: 11.5, weight: .semibold))
                        Spacer()
                        Text("one per protection class")
                            .font(textSize.font(size: 10))
                            .foregroundStyle(p.text3)
                    }
                    VStack(spacing: 5) {
                        ForEach(sampleItems) { item in
                            HStack(spacing: 8) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(item.label)
                                        .font(textSize.font(size: 11, weight: .semibold, design: .monospaced))
                                        .foregroundStyle(p.text1)
                                        .lineLimit(1)
                                    let src = item.definition.sourceClass ?? "definition \(item.definition.status)"
                                    let loadedTxt = item.loaded == true ? "loaded" : "not loaded"
                                    let pidTxt = item.running.pid.map { " · pid \($0)" } ?? ""
                                    Text("\(src) · override \(item.override) · \(loadedTxt)\(pidTxt)")
                                        .font(textSize.font(size: 10))
                                        .foregroundStyle(p.text3)
                                        .lineLimit(1)
                                }
                                Spacer(minLength: 4)
                                PillBadge(
                                    item.protection.protectionClass,
                                    variant: protectionVariant(for: item.protection.protectionClass),
                                    palette: p
                                )
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 6)
                            .background(RoundedRectangle(cornerRadius: 6).fill(p.bgSurface2))
                        }
                    }
                }
            } else {
                MetricTile(
                    title: "Services",
                    value: MMOFormat.noData,
                    subtitle: state.cliErrors["services"] ?? "Loading…",
                    palette: p
                )
            }

            PlanStripView(
                title: "Inspector mmo explain",
                subtitle: "Identity, policy, execution and limits for one job",
                buttonLabel: "Open →",
                palette: p,
                action: onOpenPlan
            )
        }
    }

    // MARK: - Tab 3: Plan S1

    private var planTab: some View {
        let plan = state.planResult?.data
        return VStack(spacing: 9) {
            SectionCard(palette: p) {
                HStack {
                    Text(plan.map { "Rule candidates S1 (\($0.domain))" } ?? "Rule candidates S1")
                        .font(textSize.font(size: 11.5, weight: .semibold))
                    Spacer()
                    PillBadge("dry-run", variant: .neutral, palette: p)
                }

                if let plan {
                    let shown = Array(plan.items.prefix(5))
                    if shown.isEmpty {
                        Text("No candidates")
                            .font(textSize.font(size: 11))
                            .foregroundStyle(p.text3)
                    } else {
                        VStack(spacing: 5) {
                            ForEach(shown) { item in
                                let kept = state.keepLabels.contains(item.label)
                                HStack(spacing: 8) {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(item.label)
                                            .font(textSize.font(size: 11, weight: .semibold, design: .monospaced))
                                            .foregroundStyle(p.text1)
                                            .lineLimit(1)
                                        Text(kept ? "excluded by --keep (preview)" : "\(item.change.override.from) → \(item.change.override.to)")
                                            .font(textSize.font(size: 10))
                                            .foregroundStyle(p.text3)
                                            .lineLimit(1)
                                    }
                                    Spacer(minLength: 4)
                                    PillBadge(
                                        kept ? "USER_KEEP" : "DISABLE",
                                        variant: kept ? .ok : .warn,
                                        palette: p
                                    )
                                }
                                .padding(.horizontal, 8)
                                .padding(.vertical, 6)
                                .background(RoundedRectangle(cornerRadius: 6).fill(p.bgSurface2))
                            }
                        }
                        if plan.items.count > shown.count {
                            Text("+ \(plan.items.count - shown.count) more in the full plan view")
                                .font(textSize.font(size: 10))
                                .foregroundStyle(p.text3)
                        }
                    }

                    Text("Memory savings are unverified and cannot be guaranteed. Apply needs a confirmation in the plan window. exact_rollback=\(String(plan.hasExactRollback)).")
                        .font(textSize.font(size: 10))
                        .foregroundStyle(p.text3)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text(state.planUnavailableMessage ?? "Plan unavailable")
                        .font(textSize.font(size: 11))
                        .foregroundStyle(p.text3)
                }
            }

            PlanStripView(
                title: "Configure --keep and review mmo explain",
                subtitle: "Open the full decision and plan view S1",
                buttonLabel: "Plan S1 →",
                palette: p,
                action: onOpenPlan
            )
        }
    }

    // MARK: - Footer

    private var resolvedAdmitTarget: Result<AdmitTarget, Error> {
        Result { try AdmitTarget.resolve(storedModel: admitModel, storedContext: admitContext) }
    }

    private var canStartFullWindow: Bool {
        guard state.canRunFullWindow else { return false }
        if case .success = resolvedAdmitTarget { return true }
        return false
    }

    private var fullWindowNote: String {
        if let started = state.fullWindowStartedAt {
            return "Running since \(MMOFormat.clockTime(started, withSeconds: false))…"
        }
        if let lockedNote = state.planPreviewState.runFullWindowLockedNote() {
            return lockedNote
        }
        switch resolvedAdmitTarget {
        case .success(let target):
            if let model = target.model {
                let ctx = target.contextTokens.map { " · ctx \($0)" } ?? ""
                return "\(model)\(ctx)"
            }
            return "No model (conditions only)"
        case .failure:
            return "Invalid model/context in Settings"
        }
    }

    private var fullWindowHelp: String {
        let targetNote: String
        switch resolvedAdmitTarget {
        case .success(let target):
            if let model = target.model {
                let ctx = target.contextTokens.map { " --context \($0)" } ?? ""
                targetNote = "Checks \(model)\(ctx) (configured target; not verified as installed)."
            } else {
                targetNote = "No model set: checks window conditions only."
            }
        case .failure(let error):
            targetNote = error.localizedDescription
        }
        return "Collects 61 samples, 10 s apart. Only reads; unlocked by a plan preview with a confirmation token. \(targetNote)"
    }

    private var footerSection: some View {
        HStack(spacing: 8) {
            Button(action: onOpenHistory) {
                Text("Open history…")
                    .font(textSize.font(size: 12, weight: .medium))
                    .foregroundStyle(p.text1)
                    .frame(maxWidth: .infinity, minHeight: 36)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(p.bgSurface2)
                            .overlay(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .strokeBorder(p.border, lineWidth: 1)
                            )
                    )
            }
            .buttonStyle(.plain)

            // Full M2 window: only after the CLI returned a plan preview with a token.
            Button {
                Task {
                    switch resolvedAdmitTarget {
                    case .success(let target):
                        await state.runFullWindow(model: target.model, contextTokens: target.contextTokens)
                    case .failure(let error):
                        state.cliErrors["admission"] = error.localizedDescription
                    }
                }
            } label: {
                VStack(spacing: 1) {
                    Text("Run M2 (10 min)")
                        .font(textSize.font(size: 11.5, weight: .medium))
                        .foregroundStyle(canStartFullWindow ? p.text1 : p.text2)
                    Text(fullWindowNote)
                        .font(textSize.font(size: 9.5))
                        .foregroundStyle(p.text3)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                .frame(maxWidth: .infinity, minHeight: 36)
                .background(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .fill(canStartFullWindow ? p.bgSurface2 : p.bgInset)
                        .overlay(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .strokeBorder(p.border, lineWidth: 1)
                        )
                )
            }
            .buttonStyle(.plain)
            .disabled(!canStartFullWindow)
            .opacity(canStartFullWindow ? 1.0 : 0.78)
            .help(fullWindowHelp)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(p.bgTitlebar)
        .overlay(alignment: .top) {
            Rectangle().fill(p.border).frame(height: 1)
        }
    }
}
