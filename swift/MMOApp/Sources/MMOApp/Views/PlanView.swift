import AppKit
import SwiftUI
import MMOCore

/// Screen C: M2 Admission Decisions, Plan S1 Dry-Run Preview, and `mmo explain` Service Inspector,
/// matching `mmo-ui-en-plan-dark.png` and `mmo-ui-en-plan-light.png`.
public struct PlanView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    @Bindable var state: AppState
    let onBack: () -> Void
    let onOpenHistory: () -> Void

    @State private var titlebarHeight: CGFloat = 0
    @State private var bodyContentHeight: CGFloat = 0
    @State private var maxContentSize: CGSize = ScreenBounds.maxWindowContentSize()

    private var p: ThemePalette { state.palette }

    public var body: some View {
        let desiredHeight = titlebarHeight + bodyContentHeight
        let needsScroll = desiredHeight > maxContentSize.height

        VStack(spacing: 0) {
            titlebar
                .onMeasuredHeightChange { titlebarHeight = $0 }

            ScrollView(.vertical, showsIndicators: needsScroll) {
                VStack(spacing: 11) {
                    limitsBanner
                    topRowGrid
                    bottomRowGrid
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
                .fixedSize(horizontal: false, vertical: true)
                .onMeasuredHeightChange { bodyContentHeight = $0 }
            }
            .scrollDisabled(!needsScroll)
        }
        .background(
            WindowAutoSizer(
                desiredContentSize: CGSize(width: textSize.planWindowWidth, height: desiredHeight),
                onMaxContentSizeChange: { maxContentSize = $0 }
            )
        )
        .background(p.bgWindow)
        .foregroundStyle(p.text1)
        .font(textSize.font(size: 13))
        .preferredColorScheme(state.theme.colorScheme)
        .onEscapeKey(perform: onBack)
        .onAppear {
            if let key = state.selectedServiceKey {
                Task { await state.loadExplainIfNeeded(for: key) }
            }
        }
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

            Text("mmo — Decisions and plan S1")
                .font(textSize.font(size: 13.5, weight: .bold))
                .foregroundStyle(p.text1)

            PillBadge("preview first", variant: .neutral, palette: p)

            Spacer(minLength: 8)

            Button(action: onOpenHistory) {
                Text("Pressure history →")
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
        .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }
    }

    // MARK: - Honest Limitations Banner

    private var limitsBanner: some View {
        let ad = state.admissionResult?.data
        let plan = state.planResult?.data
        let prof = state.profileResult?.data
        let l1Problem = ad?.problems.first { $0.code == "layer1_invalid" }

        return HStack(spacing: 10) {
            FlowLayout(horizontalSpacing: 6, verticalSpacing: 4) {
                if ad != nil {
                    PillBadge(
                        l1Problem.map { "F-01: \($0.detail)" } ?? "F-01: no layer1_invalid in window",
                        variant: l1Problem != nil ? .warn : .ok,
                        palette: p
                    )
                }
                if let plan {
                    PillBadge("graph_complete=\(String(plan.graphComplete))", variant: .neutral, monospaced: true, palette: p)
                }
                if let caps = prof?.capabilities {
                    PillBadge("BTM=\(caps.btm ? "available" : "UNKNOWN")", variant: .unk, monospaced: true, palette: p)
                }
                if let plan {
                    PillBadge("exact_rollback=\(String(plan.hasExactRollback))", variant: .neutral, monospaced: true, palette: p)
                }
                if ad == nil && plan == nil {
                    PillBadge(MMOFormat.noData, variant: .unk, palette: p)
                }
            }
            Spacer(minLength: 8)
            Text("Disabling services has no proven or guaranteed memory benefit")
                .font(textSize.font(size: 11.5, weight: .medium))
                .foregroundStyle(p.warnText)
                .lineLimit(1)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(p.warnSoft)
                .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).strokeBorder(p.warnBorder, lineWidth: 1))
        )
    }

    // MARK: - Top Row: M2 Cascade + Diagnostic Findings

    private var topRowGrid: some View {
        HStack(alignment: .top, spacing: 11) {
            admissionCascadeCard
                .frame(maxWidth: .infinity)
            diagnosticFindingsCard
                .frame(maxWidth: .infinity)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private var admissionCascadeCard: some View {
        let admRes = state.admissionResult
        let ad = admRes?.data
        let env = admRes?.envelope
        let verdict = state.verdictPresentation

        let steps: [(reason: String, condition: String, badge: String)] = [
            ("CRITICAL", "Reliable signal 4 (CRITICAL)", "DENY / CRITICAL"),
            ("WARN", "Reliable signal 2 (WARN)", "DEFER / WARN"),
            ("INVALID_WINDOW", "Incomplete window / gap / invalid reconciliation for layer 1 / no trend", "UNKNOWN / INVALID_WINDOW"),
            ("GROWTH", "All values 1 (NORMAL), increasing swap / pageouts / swapouts", "DEFER / GROWTH"),
            ("STABLE", "All values 1 (NORMAL), no increase", AdmissionVerdictPresentation.cascadeStableBadgeText),
        ]
        let matchedIdx = ad.flatMap { a in steps.firstIndex(where: { $0.reason == a.reason }) }
        let levels = ad?.pressureLevels ?? []

        return VStack(spacing: 0) {
            HStack {
                if let env {
                    Text("Admission rules LOCAL_AI (policy M2 · \(env.samples) samples)")
                        .font(textSize.font(size: 12, weight: .semibold))
                } else {
                    Text("Admission rules LOCAL_AI (policy M2)")
                        .font(textSize.font(size: 12, weight: .semibold))
                }
                Spacer(minLength: 6)
                PillBadge(verdict.planHeaderBadgeText, variant: pillVariant(for: verdict.tone), palette: p)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(p.bgTitlebar)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            VStack(spacing: 6) {
                ForEach(Array(steps.enumerated()), id: \.offset) { idx, step in
                    let isMatched = (matchedIdx == idx)
                    let isUnreached = (matchedIdx == nil) || (idx > (matchedIdx ?? -1))
                    let detail: String = {
                        guard let ad else { return MMOFormat.noData }
                        if isMatched {
                            if step.reason == "INVALID_WINDOW" {
                                let probs = ad.problems.map { "\($0.code) — \($0.detail)" }.joined(separator: "; ")
                                return "Matched: \(probs)"
                            }
                            if step.reason == "STABLE" || ad.decision == "ALLOW" {
                                return "Matched: \(AdmissionVerdictPresentation.conditionsOnlyOKText)"
                            }
                            return "Matched: \(ad.decision) / \(ad.reason)"
                        }
                        if let m = matchedIdx, idx > m {
                            return "Skipped (stopped at step \(m + 1))"
                        }
                        if idx == 0 {
                            let c4 = levels.filter { $0 == 4 }.count
                            return "Observed: \(c4) of \(levels.count) samples · rule did not match"
                        }
                        if idx == 1 {
                            let c2 = levels.filter { $0 == 2 }.count
                            return "Observed: \(c2) of \(levels.count) samples · rule did not match"
                        }
                        return "Rule did not match"
                    }()

                    HStack(spacing: 9) {
                        Text("\(idx + 1)")
                            .font(textSize.font(size: 11, weight: .bold))
                            .monospacedDigit()
                            .foregroundStyle(isMatched ? Color.white : p.text2)
                            .frame(width: 20, height: 20)
                            .background(
                                Circle()
                                    .fill(isMatched ? p.unk : p.bgInset)
                                    .overlay(Circle().strokeBorder(isMatched ? p.unk : p.borderStrong, lineWidth: 1))
                            )

                        VStack(alignment: .leading, spacing: 2) {
                            Text(step.condition)
                                .font(textSize.font(size: 11.5, weight: .semibold))
                                .foregroundStyle(p.text1)
                            Text(detail)
                                .font(textSize.font(size: 10.5))
                                .foregroundStyle(p.text2)
                                .lineLimit(2)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)

                        PillBadge(
                            step.badge,
                            variant: isMatched ? pillVariant(for: AdmissionVerdictPresentation.memoryConditionsTone(for: ad?.decision)) : .neutral,
                            palette: p
                        )
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 7)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(isMatched ? p.unkSoft : p.bgSurface2)
                            .overlay(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .strokeBorder(isMatched ? p.unkBorder : p.border, lineWidth: 1)
                            )
                    )
                    .opacity(isUnreached && !isMatched ? 0.62 : 1.0)
                }
            }
            .padding(10)

            Spacer(minLength: 0)

            HStack {
                Text("Free + Inactive, load and % do not affect admission. Model size is checked separately.")
                    .font(textSize.font(size: 10))
                    .foregroundStyle(p.text3)
                Spacer(minLength: 6)
                let permitsText: String = {
                    guard let admit = state.admitResult else {
                        return "admission_permits(): \(AdmissionVerdictPresentation.admitNotRunText)"
                    }
                    return "admission_permits() → \(admit.admissionPermits() ? "True" : "False")"
                }()
                Text(permitsText)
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

    private var diagnosticFindingsCard: some View {
        let admRes = state.admissionResult
        let ad = admRes?.data
        let adEnv = admRes?.envelope
        let procs = state.processesResult?.data
        let plan = state.planResult?.data
        let l1 = ad?.problems.first { $0.code == "layer1_invalid" }

        let metaText: String = {
            guard let adEnv, let endDate = adEnv.collectedDate else { return MMOFormat.noData }
            let startDate = endDate.addingTimeInterval(-adEnv.windowSeconds)
            return "window \(MMOFormat.clockTime(startDate, withSeconds: true))–\(MMOFormat.clockTime(endDate, withSeconds: true)) · \(adEnv.build ?? MMOFormat.noData)"
        }()

        return VStack(spacing: 0) {
            HStack {
                Text("Diagnostic findings")
                    .font(textSize.font(size: 12, weight: .semibold))
                Spacer()
                Text(metaText)
                    .font(textSize.font(size: 10.5, design: .monospaced))
                    .foregroundStyle(p.text3)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(p.bgTitlebar)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            VStack(spacing: 7) {
                let verdict = state.verdictPresentation
                if let ad {
                    let lvStr = ad.pressureLevels.compactMap { $0.map(String.init) }.joined(separator: ", ")
                    let anyGrowth = ["swap_used", "pageouts", "swapouts"].contains { key in
                        (ad.trends[key] ?? []).contains { ($0 ?? 0) > 0 }
                    }
                    let window: String = {
                        if ad.problems.contains(where: { $0.code == "incomplete_window" }) {
                            return "Preview window (\(state.admissionWindowNote)). Use “Run M2” for a full window."
                        }
                        return ad.windowValid
                            ? "Full window recorded (\(state.admissionWindowNote))."
                            : "Invalid window (\(state.admissionWindowNote))."
                    }()
                    diagCard(
                        title: "Admission calibration M1 (F-01)",
                        badge: PillBadge(l1 != nil ? "owner decision pending" : "no F-01 in window", variant: l1 != nil ? .warn : .neutral, palette: p),
                        body: "\(window) M2 verdict for memory conditions: \(verdict.memoryConditionsSummary). Admit verdict: \(verdict.admitSummary). Pressure levels: \(lvStr.isEmpty ? MMOFormat.noData : lvStr). Growth in swap, pageouts or swapouts: \(anyGrowth ? "yes" : "none")."
                    )
                }

                diagCard(
                    title: "Admission criteria ≠ a fit guarantee",
                    badge: PillBadge("policy M2", variant: .neutral, palette: p),
                    body: "Even when memory conditions are OK (STABLE), the pressure verdict only describes pressure during this window and cannot guarantee that a particular LOCAL_AI model will fit without knowing its size, context and concurrency."
                )

                if let result = state.admitResult, let admit = result.data {
                    let evidence = evidenceText(admit)
                    let modelHeader: String = {
                        guard let model = admit.model, !model.isEmpty else {
                            return "Model: not specified (conditions only; no model memory check)."
                        }
                        var parts = ["Model: \(model)"]
                        if let ctx = admit.estimate?.inputs.contextTokens {
                            parts.append("ctx \(ctx)")
                        }
                        if let fit = admit.estimate?.fit.status {
                            parts.append("fit \(fit)")
                        }
                        if let req = admit.estimate?.required.resolvedValue {
                            parts.append("required \(MMOFormat.bytes(req))")
                        }
                        return parts.joined(separator: " · ") + "."
                    }()

                    if let advice = admit.freeMemory {
                        let summary = memorySummary(advice, estimate: admit.estimate, json: result.raw.stdout)
                        let top = advice.consumers.prefix(5).map { item in
                            let name = item.name ?? "pid \(item.pids.first.map(String.init) ?? "?")"
                            let size = item.footprint.resolvedValue.map { MMOFormat.bytes($0) } ?? "UNKNOWN"
                            return "\(name) \(size)\(item.remoteAccess ? " (remote access: closing it ends the session)" : "")"
                        }.joined(separator: " · ")
                        diagCard(
                            title: "What to free (full M2 window)",
                            badge: PillBadge(verdict.admitSummary, variant: pillVariant(for: verdict.tone), palette: p),
                            body: "\(modelHeader) Nothing is closed for you.\n\(summary)\nLargest programs: \(top.isEmpty ? "UNKNOWN" : top).\(evidence)"
                        )
                    } else {
                        diagCard(
                            title: "Model check (full M2 window)",
                            badge: PillBadge(verdict.admitSummary, variant: pillVariant(for: verdict.tone), palette: p),
                            body: "\(modelHeader)\nCLI explanation: \(admit.explanation)\(evidence)"
                        )
                    }
                }

                if let cov = procs?.coverage {
                    let pct = cov.percent.resolvedValue.map { String(format: "%.1f%%", $0) } ?? MMOFormat.noData
                    let missing = max(0, cov.processes - cov.footprintAvailable)
                    diagCard(
                        title: "Pressure attribution and process coverage",
                        badge: PillBadge("\(pct) footprint", variant: .unk, palette: p),
                        body: "System pressure cannot be attributed to one app. \(missing) of \(cov.processes) processes without root have footprint = UNKNOWN; total RSS is never calculated."
                    )
                }

                if let plan {
                    diagCard(
                        title: "Safety of changes",
                        badge: PillBadge("apply_available = \(String(plan.applyAvailable))", variant: .ok, palette: p),
                        body: "apply_status \(plan.applyStatus). Domain system, PROTECTED, IDENTITY_MISMATCH and original override never enter the plan. The only change is turning off a background launch after your confirmation; root flags are never used."
                    )
                }
            }
            .padding(10)

            Spacer(minLength: 0)
        }
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(p.bgSurface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    /// Data class and peak lower bound of an `admit` answer; empty for answers without them.
    private func evidenceText(_ admit: AdmitData) -> String {
        var lines: [String] = []
        let cls = admit.evidenceClass ?? admit.estimate?.evidenceClass
        let note = admit.evidenceNote ?? admit.estimate?.evidenceNote
        if let cls {
            lines.append("Data class: \(cls.rawValue)")
        }
        if let note, !note.isEmpty { lines.append("CLI note: \(note)") }
        if let calibration = admit.calibration {
            lines.append("Calibration: \(calibration.status) · \(calibration.reason)")
        }
        let peak = admit.riskPeakLowerBound ?? admit.estimate?.riskPeakLowerBound
        if let bytes = peak?.resolvedValue {
            lines.append("Peak lower bound (interrupted runs, not a calibration): \(MMOFormat.bytes(bytes))")
        }
        return lines.map { "\n" + $0 }.joined()
    }

    private func memorySummary(_ advice: FreeMemoryData, estimate: EstimateData?, json: Data) -> String {
        // FreeMemoryData omits the byte counts. A rounded CLI summary cannot distinguish zero from a small gap.
        struct Report: Decodable {
            struct Payload: Decodable {
                let freeMemory: Gaps
            }
            struct Gaps: Decodable {
                let missingToFit: Metric<Int>
                let missingToAllow: Metric<Int>
                let permanentLimit: String?
            }
            let data: Payload
        }

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        guard let gaps = try? decoder.decode(Report.self, from: json).data.freeMemory,
              gaps.permanentLimit == nil,
              gaps.missingToFit.resolvedValue == 0,
              let reserveGap = gaps.missingToAllow.resolvedValue, reserveGap > 0 else {
            return "CLI summary: \(advice.summary)"
        }
        let reserve = "\(MMOFormat.bytes(reserveGap)) more is needed for the 15% reserve."
        guard let estimate, estimate.required.resolvedValue != nil, estimate.engineOverhead.resolvedValue != nil else {
            return "The known parts of the model fit. At least \(reserve) The full requirement is unknown."
        }
        return "The model fits by estimate. \(reserve)"
    }

    private func diagCard(title: String, badge: PillBadge, body: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(title)
                    .font(textSize.font(size: 11.5, weight: .semibold))
                    .foregroundStyle(p.text1)
                Spacer(minLength: 4)
                badge
            }
            Text(body)
                .font(textSize.font(size: 10.5))
                .foregroundStyle(p.text2)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(p.bgSurface2)
                .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
    }

    // MARK: - Bottom Row: Plan S1 Dry-Run + Service Inspector (mmo explain)

    private var bottomRowGrid: some View {
        HStack(alignment: .top, spacing: 11) {
            planS1Card
                .frame(maxWidth: .infinity)
            serviceInspectorCard
                .frame(maxWidth: .infinity)
        }
    }

    private var applyNote: String {
        if let error = state.cliErrors["apply"] { return error }
        if let change = state.changeResult?.data {
            let problems = change.verification.problems.map { "\($0.label ?? "?"): \($0.reason)" }.joined(separator: "; ")
            let check = change.verification.verified ? "verified" : "not verified: \(problems)"
            return "Changed \(change.changed) of \(change.items.count), \(check). Undo: mmo rollback --journal \(change.journal)"
        }
        let base = "Apply turns off the background launch of the listed jobs. Running processes are not stopped. Undo sets EXPLICIT_ENABLED (exact_rollback=false)."
        if state.hasConfirmablePreview { return base }
        if let unavailable = state.planUnavailableMessage {
            return "Locked: \(unavailable). \(base)"
        }
        return "Locked: the CLI returned no preview with a confirmation token (\(state.planResult?.data?.applyStatus ?? MMOFormat.noData)). \(base)"
    }

    /// The whole list, so that nothing is confirmed unseen.
    private func confirmationText(for preview: CLIDecodedResult<PlanData>) -> String {
        let labels = (preview.data?.items ?? []).map(\.label)
        return "\(labels.count) job(s) in \(preview.data?.domain ?? "?"):\n\(labels.joined(separator: "\n"))\n\n"
            + "Memory savings are not proven. Undo: mmo rollback --journal ~/Library/Logs/mmo/changes.jsonl"
    }

    private var planS1Card: some View {
        let plan = state.planResult?.data
        let items = plan?.items ?? []
        let keptCount = items.filter { state.keepLabels.contains($0.label) }.count
        let plannedCount = items.count - keptCount

        return VStack(spacing: 0) {
            HStack {
                Text(plan.map { "Plan S1 · preview (\($0.domain) · dry-run)" } ?? "Plan S1 · preview (dry-run)")
                    .font(textSize.font(size: 12, weight: .semibold))
                Spacer()
                PillBadge(
                    plan != nil
                        ? "in plan: \(plannedCount) · --keep: \(keptCount)"
                        : (state.isRefreshing && state.cliErrors["plan"] == nil ? "loading…" : "plan unavailable"),
                    variant: plan != nil ? .accent : .unk,
                    palette: p
                )
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(p.bgTitlebar)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            // Previewed CLI command bar
            HStack(spacing: 8) {
                Text(state.previewPlanCommand)
                    .font(textSize.font(size: 11, design: .monospaced))
                    .foregroundStyle(p.accentText)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer()
                Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(state.previewPlanCommand, forType: .string)
                    state.copiedCommandFeedback = true
                    Task {
                        try? await Task.sleep(for: .seconds(1.4))
                        state.copiedCommandFeedback = false
                    }
                } label: {
                    Text(state.copiedCommandFeedback ? "Copied" : "Copy")
                        .font(textSize.font(size: 10.5, weight: .semibold))
                        .foregroundStyle(p.text1)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3.5)
                        .background(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .fill(p.bgSurface2)
                                .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(p.borderStrong, lineWidth: 1))
                        )
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(p.bgCode)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            // Candidate list
            if let plan {
                if items.isEmpty {
                    Text("No candidates")
                        .font(textSize.font(size: 11))
                        .foregroundStyle(p.text3)
                        .padding(14)
                } else {
                    VStack(spacing: 0) {
                        ForEach(items) { item in
                            let key = ServiceKey(domain: item.domain, label: item.label)
                            let isSelected = (state.selectedServiceKey == key)
                            let isKept = state.keepLabels.contains(item.label)

                            HStack(spacing: 8) {
                                Button {
                                    state.selectService(key)
                                } label: {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(item.label)
                                            .font(textSize.font(size: 11.5, weight: .bold, design: .monospaced))
                                            .foregroundStyle(p.text1)
                                            .lineLimit(1)
                                        let loadedStr = item.initialState.loaded.map(String.init) ?? "unknown"
                                        let changeStr = isKept
                                            ? "excluded by --keep"
                                            : "\(item.change.override.from) → \(item.change.override.to)"
                                        Text("\(item.initialState.running) · loaded=\(loadedStr) · \(changeStr)")
                                            .font(textSize.font(size: 10))
                                            .foregroundStyle(p.text3)
                                            .lineLimit(1)
                                    }
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)

                                PillBadge(isKept ? "USER_KEEP" : "DISABLE", variant: isKept ? .ok : .warn, palette: p)

                                // --keep switch: updates the command above and the preview that Apply confirms.
                                Button {
                                    state.toggleKeep(label: item.label)
                                } label: {
                                    HStack(spacing: 6) {
                                        Text("--keep")
                                            .font(textSize.font(size: 10, design: .monospaced))
                                            .foregroundStyle(p.text2)
                                        ZStack(alignment: isKept ? .trailing : .leading) {
                                            Capsule()
                                                .fill(isKept ? p.ok : p.bgSurface2)
                                                .overlay(Capsule().strokeBorder(p.borderStrong, lineWidth: 1))
                                                .frame(width: 28, height: 15)
                                            Circle()
                                                .fill(Color.white)
                                                .frame(width: 11, height: 11)
                                                .padding(2)
                                        }
                                    }
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 3.5)
                                    .background(
                                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                                            .fill(p.bgSurface)
                                            .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(p.border, lineWidth: 1))
                                    )
                                }
                                .buttonStyle(.plain)
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .background(isSelected ? p.accentSoft : Color.clear)
                            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }
                        }
                    }
                }

                // Excluded summary strip
                let counts = Dictionary(grouping: plan.excluded, by: \.reason)
                    .mapValues(\.count)
                    .sorted { $0.value > $1.value }
                    .map { "\($0.key) — \($0.value)" }
                    .joined(separator: " · ")

                VStack(alignment: .leading, spacing: 4) {
                    Text("Excluded (\(plan.excluded.count)): \(counts.isEmpty ? "none" : counts) · system domain is never planned")
                        .font(textSize.font(size: 10.5))
                        .foregroundStyle(p.text2)
                    Text("running_process: unchanged")
                        .font(textSize.font(size: 10, design: .monospaced))
                        .foregroundStyle(p.text3)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(p.bgInset)
                .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }
            } else {
                Text(state.planUnavailableMessage ?? "Plan unavailable")
                    .font(textSize.font(size: 11))
                    .foregroundStyle(p.text3)
                    .padding(14)
            }

            // Apply bar: unlocked only by a preview with a token, then a confirmation dialog.
            HStack(spacing: 10) {
                Text(applyNote)
                    .font(textSize.font(size: 10))
                    .foregroundStyle(state.cliErrors["apply"] == nil ? p.text3 : p.warnText)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
                Spacer(minLength: 6)
                Button {
                    Task { await state.prepareApply() }
                } label: {
                    Text(state.isChangingPlan ? "Working…" : state.canApplyPlan ? "Apply…" : "Apply · locked")
                        .font(textSize.font(size: 11.5, weight: .medium))
                        .foregroundStyle(state.canApplyPlan ? p.text1 : p.text3)
                        .padding(.horizontal, 11)
                        .padding(.vertical, 6)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(state.canApplyPlan ? p.bgSurface2 : p.bgInset)
                                .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(p.border, lineWidth: 1))
                        )
                }
                .buttonStyle(.plain)
                .disabled(!state.canApplyPlan)
                .opacity(state.canApplyPlan ? 1.0 : 0.78)
                .help("Shows the exact list and asks for a confirmation; unlocked by a plan preview with a token")
                .alert(
                    "Turn off the background launch?",
                    isPresented: Binding(
                        get: { state.pendingApply != nil },
                        set: { if !$0 { state.pendingApply = nil } }
                    ),
                    presenting: state.pendingApply
                ) { preview in
                    Button("Turn off", role: .destructive) {
                        Task { await state.confirmApply(preview) }
                    }
                    Button("Cancel", role: .cancel) {}
                } message: { preview in
                    Text(confirmationText(for: preview))
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(p.bgTitlebar)
        }
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(p.bgSurface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    // MARK: - Service Inspector (mmo explain)

    private var serviceInspectorCard: some View {
        let sel = state.selectedServiceKey
        let plan = state.planResult?.data
        let exclusionExamples: [(reason: String, key: ServiceKey)] = {
            guard let excluded = plan?.excluded else { return [] }
            var seen: Set<String> = []
            var out: [(String, ServiceKey)] = []
            for ex in excluded {
                guard let d = ex.domain, let l = ex.label, !seen.contains(ex.reason) else { continue }
                seen.insert(ex.reason)
                out.append((ex.reason, ServiceKey(domain: d, label: l)))
            }
            return out
        }()

        return VStack(spacing: 0) {
            HStack {
                HStack(spacing: 4) {
                    Text("Service inspector ·")
                        .font(textSize.font(size: 12, weight: .semibold))
                    Text("mmo explain")
                        .font(textSize.font(size: 12, weight: .semibold, design: .monospaced))
                }
                Spacer()
                PillBadge(sel?.domain ?? "—", variant: .neutral, monospaced: true, palette: p)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(p.bgTitlebar)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            // Exclusion example chips (all keys come strictly from CLI plan.excluded output)
            HStack(spacing: 6) {
                Text("Exclusion examples:")
                    .font(textSize.font(size: 10.5))
                    .foregroundStyle(p.text3)
                FlowLayout(horizontalSpacing: 6, verticalSpacing: 4) {
                    ForEach(exclusionExamples, id: \.reason) { ex in
                        let active = (sel == ex.key)
                        Button {
                            state.selectService(ex.key)
                        } label: {
                            Text(ex.reason)
                                .font(textSize.font(size: 10, weight: .semibold, design: .monospaced))
                                .foregroundStyle(active ? p.accentText : p.text2)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(
                                    RoundedRectangle(cornerRadius: 5, style: .continuous)
                                        .fill(active ? p.accentSoft : p.bgSurface2)
                                        .overlay(
                                            RoundedRectangle(cornerRadius: 5, style: .continuous)
                                                .strokeBorder(active ? p.accentBorder : p.border, lineWidth: 1)
                                        )
                                )
                        }
                        .buttonStyle(.plain)
                        .help(ex.key.label)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .overlay(alignment: .bottom) { Rectangle().fill(p.border).frame(height: 1) }

            // Inspector body
            VStack(alignment: .leading, spacing: 9) {
                if let sel {
                    if let explainRes = state.explainCache[sel], let svc = explainRes.data?.service {
                        let planItem = plan?.items.first { $0.domain == sel.domain && $0.label == sel.label }
                        let explainData = explainRes.data!

                        HStack {
                            Text(svc.label)
                                .font(textSize.font(size: 12.5, weight: .bold, design: .monospaced))
                                .foregroundStyle(p.text1)
                            Spacer()
                            PillBadge(
                                svc.protection.protectionClass,
                                variant: protectionVariant(for: svc.protection.protectionClass),
                                palette: p
                            )
                        }

                        // Layer 1: Definition and signature
                        explainLayerCard(
                            title: "1. DEFINITION AND SIGNATURE",
                            trailing: svc.definition.sourceClass ?? svc.definition.status
                        ) {
                            explainKV("plist_path", svc.identity.plistPath ?? "null", mono: true)
                            explainKV("executable", svc.identity.executablePath ?? "null", mono: true)
                            let appleStr = svc.identity.applePlatformBinary.map(String.init) ?? "null"
                            explainKV(
                                "Team ID / Apple",
                                "\(svc.identity.teamId ?? "null") · apple_platform=\(appleStr) (\(svc.applePlatformBinaryBasis))",
                                mono: true
                            )
                            let trig = svc.triggers.isEmpty ? "none" : svc.triggers.joined(separator: ", ")
                            let rat = svc.definition.runAtLoad.map(String.init) ?? "null"
                            let ka = svc.definition.keepAlive?.displayString ?? "null"
                            explainKV("Triggers", "\(trig) · RunAtLoad=\(rat) · KeepAlive=\(ka)", mono: true)
                        }

                        // Layers 2-4: Policy, registration, execution
                        explainLayerCard(
                            title: "2–4. POLICY, REGISTRATION, EXECUTION",
                            trailing: svc.running.state
                        ) {
                            explainKV("override", "\(svc.override) (\(svc.effectivePolicy))", mono: true)
                            let loadedStr = svc.loaded.map(String.init) ?? "null"
                            let pidStr = svc.running.pid.map(String.init) ?? "NONE"
                            let startPart = svc.running.start.map { " · \($0)" } ?? ""
                            explainKV("loaded / PID", "loaded=\(loadedStr) · pid=\(pidStr)\(startPart)", mono: true)
                            let fpText: String = {
                                if let bytes = svc.footprint.resolvedValue {
                                    return MMOFormat.bytes(bytes)
                                }
                                let reason = svc.footprint.reason.map { " (\($0))" } ?? ""
                                return "UNKNOWN\(reason)"
                            }()
                            explainKV("Memory", fpText, mono: false)
                            explainKV("Protection", svc.protection.reasons.isEmpty ? MMOFormat.noData : svc.protection.reasons.joined(separator: ", "), mono: false)
                        }

                        // Layers 5-7: Risk, rollback and limits
                        explainLayerCard(
                            title: "5–7. RISK, ROLLBACK AND LIMITS",
                            trailing: "GRAPH_COMPLETE=\(String(explainData.graphComplete).uppercased())"
                        ) {
                            explainKV("state_fingerprint", planItem?.stateFingerprint ?? "not in plan", mono: true)
                            explainKV("Impact", planItem?.risk ?? "not a plan candidate", mono: false)
                            let restoreTxt = planItem.map { "\($0.recovery.method) · exact_rollback=\(String($0.recovery.exactRollback))" } ?? MMOFormat.noData
                            explainKV("Restore", restoreTxt, mono: false)
                            explainKV("Limits", explainData.limitations.joined(separator: "\n"), mono: false)
                        }
                    } else if state.explainLoadingKey == sel {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(sel.label)
                                .font(textSize.font(size: 12, weight: .bold, design: .monospaced))
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("Loading mmo explain…")
                                    .font(textSize.font(size: 11))
                                    .foregroundStyle(p.text3)
                            }
                        }
                    } else {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(sel.label)
                                .font(textSize.font(size: 12, weight: .bold, design: .monospaced))
                            Text(state.explainErrors[sel] ?? MMOFormat.noData)
                                .font(textSize.font(size: 11))
                                .foregroundStyle(p.text3)
                        }
                    }
                } else {
                    Text(MMOFormat.noData)
                        .font(textSize.font(size: 11))
                        .foregroundStyle(p.text3)
                }
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)

            Spacer(minLength: 0)
        }
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(p.bgSurface)
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private func explainLayerCard<Content: View>(
        title: String,
        trailing: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(title)
                    .font(textSize.font(size: 10, weight: .bold))
                    .tracking(0.4)
                    .foregroundStyle(p.text3)
                Spacer()
                Text(trailing)
                    .font(textSize.font(size: 10, design: .monospaced))
                    .foregroundStyle(p.text3)
            }
            VStack(alignment: .leading, spacing: 4) {
                content()
            }
        }
        .padding(9)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(p.bgSurface2)
                .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border, lineWidth: 1))
        )
    }

    private func explainKV(_ key: String, _ value: String, mono: Bool) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Text(key)
                .font(textSize.font(size: 10.5))
                .foregroundStyle(p.text3)
                .frame(width: round(98 * textSize.scale), alignment: .leading)
            Text(value)
                .font(mono ? textSize.font(size: 10.5, design: .monospaced) : textSize.font(size: 10.5))
                .foregroundStyle(p.text1)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
        }
    }
}
