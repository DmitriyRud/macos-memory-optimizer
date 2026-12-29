import Foundation
import SwiftUI
import MMOCore

public enum PopoverTab: String, CaseIterable, Identifiable {
    case overview = "Overview"
    case services = "Services"
    case plan = "Plan S1"

    public var id: String { rawValue }
}

public enum HistoryTrack: String, CaseIterable, Identifiable {
    case pressure
    case swap
    case layer1

    public var id: String { rawValue }
}

/// Central @MainActor state driving the Menu Bar Popover, History window, and Plan S1 window.
@MainActor
@Observable
public final class AppState {
    // MARK: - UI Navigation & Theme
    public var theme: AppTheme = .dark
    public var activePopoverTab: PopoverTab = .overview
    public var selectedHistoryRange: HistoryRange = .twoHours
    public var focusedTrack: HistoryTrack = .pressure

    // MARK: - Plan S1 state
    /// Labels from the CLI plan the user wants to keep; sent as --keep with the final preview.
    public var keepLabels: Set<String> = []
    public var selectedServiceKey: ServiceKey?
    public var copiedCommandFeedback: Bool = false

    // MARK: - Live CLI Envelopes
    public var profileResult: CLIDecodedResult<ProfileData>?
    public var memoryResult: CLIDecodedResult<MemoryData>?
    public var processesResult: CLIDecodedResult<ProcessesData>?
    public var servicesResult: CLIDecodedResult<ServicesData>?
    public var planResult: CLIDecodedResult<PlanData>?
    public var admissionPreviewResult: CLIDecodedResult<AdmissionData>?
    public var fullWindowResult: FullWindowResult?
    public var explainCache: [ServiceKey: CLIDecodedResult<ExplainData>] = [:]
    public var explainLoadingKey: ServiceKey?
    public var explainErrors: [ServiceKey: String] = [:]

    // MARK: - Full M2 window and apply (both need a plan preview with a token)
    public private(set) var fullWindowStartedAt: Date?
    /// The preview shown in the confirmation dialog; applying uses exactly this one.
    public var pendingApply: CLIDecodedResult<PlanData>?
    public private(set) var isChangingPlan: Bool = false
    public var changeResult: CLIDecodedResult<PlanChangeData>?

    // MARK: - Errors & Status
    public var isRefreshing: Bool = false
    public var lastRefreshAt: Date?
    public var cliErrors: [String: String] = [:]

    // MARK: - Passive JSONL & Session History Samples
    public var jsonlSnapshot: JSONLTailSnapshot?
    private var sessionSamples: [HistorySample] = []

    // MARK: - Infrastructure
    public let bridge: CLIBridge
    public let jsonlTail: JSONLTail

    private var refreshLoopTask: Task<Void, Never>?
    private var hasStarted = false

    public var palette: ThemePalette {
        ThemePalette.palette(for: theme)
    }

    public init(bridge: CLIBridge = CLIBridge(), jsonlTail: JSONLTail = JSONLTail()) {
        self.bridge = bridge
        self.jsonlTail = jsonlTail
    }

    // MARK: - Lifecycle

    public func startIfNeeded() {
        guard !hasStarted else { return }
        hasStarted = true

        let args = CommandLine.arguments
        let env = ProcessInfo.processInfo.environment
        if PreviewFixtureMode.isEnabled(arguments: args, environment: env) {
            do {
                let fixture = try FullWindowResult.deferPreview(environment: env)
                if args.contains("--without-admit") {
                    admissionPreviewResult = fixture.admission
                } else {
                    fullWindowResult = fixture
                }
            } catch {
                cliErrors["admission"] = error.localizedDescription
            }
            lastRefreshAt = Date()
            return
        }

        // Start passive read-only observation of mmo-YYYYMMDD.jsonl files.
        jsonlTail.startWatching(pollIntervalSeconds: 15) { [weak self] snapshot in
            Task { @MainActor in
                self?.jsonlSnapshot = snapshot
            }
        }

        // Initial full refresh followed by 60 s fast loop (memory + processes) and 5 min slow loop.
        refreshLoopTask = Task { [weak self] in
            guard let self else { return }
            await self.refresh(includeSlow: true)
            var tick = 0
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(60))
                guard !Task.isCancelled else { break }
                tick += 1
                await self.refresh(includeSlow: tick % 5 == 0)
            }
        }
    }

    public func stop() {
        refreshLoopTask?.cancel()
        refreshLoopTask = nil
        jsonlTail.stopWatching()
        let b = bridge
        Task.detached {
            await b.cleanupScratch()
        }
    }

    // MARK: - Refresh Pipeline

    public func refresh(includeSlow: Bool) async {
        guard !isRefreshing else { return }
        isRefreshing = true
        defer {
            isRefreshing = false
            lastRefreshAt = Date()
        }

        // Fast calls: memory + processes.
        async let memTask: Void = loadMemory()
        async let procTask: Void = loadProcesses()
        _ = await (memTask, procTask)

        if includeSlow {
            async let profTask: Void = loadProfile()
            async let svcTask: Void = loadServices()
            async let planTask: Void = loadPlan()
            _ = await (profTask, svcTask, planTask)

            // Admission preview runs a short 2 x 10 s measure window in background.
            if !isRunningFullWindow {
                await loadAdmissionPreview()
            }

            // Preload explain for the currently selected item (from CLI output only).
            if let key = selectedServiceKey {
                await loadExplainIfNeeded(for: key)
            }
        }
    }

    private func loadProfile() async {
        do {
            let res = try await bridge.fetchProfile()
            profileResult = res
            cliErrors["profile"] = nil
        } catch {
            cliErrors["profile"] = error.localizedDescription
        }
    }

    private func loadMemory() async {
        do {
            let res = try await bridge.fetchMemory()
            memoryResult = res
            cliErrors["memory"] = nil
            if let mem = res.data, let sample = HistorySample(memory: mem, fromJSONL: false) {
                appendSessionSample(sample)
            }
        } catch {
            cliErrors["memory"] = error.localizedDescription
        }
    }

    private func loadProcesses() async {
        do {
            let res = try await bridge.fetchProcesses()
            processesResult = res
            cliErrors["processes"] = nil
        } catch {
            cliErrors["processes"] = error.localizedDescription
        }
    }

    private func loadServices() async {
        do {
            let res = try await bridge.fetchServices()
            servicesResult = res
            cliErrors["services"] = nil
        } catch {
            cliErrors["services"] = error.localizedDescription
        }
    }

    private func loadPlan() async {
        do {
            let res = try await bridge.fetchPlanPreview()
            planResult = res
            if let plan = res.data {
                cliErrors["plan"] = nil
                if selectedServiceKey == nil, let first = plan.items.first {
                    selectedServiceKey = ServiceKey(domain: first.domain, label: first.label)
                }
            } else {
                let details = res.envelope.errors.map { "\($0.code): \($0.message)" }.joined(separator: "; ")
                cliErrors["plan"] = details.isEmpty ? "Plan unavailable" : details
            }
        } catch {
            planResult = nil
            cliErrors["plan"] = error.localizedDescription
        }
    }

    private func loadAdmissionPreview() async {
        do {
            let res = try await bridge.fetchAdmissionPreview(samples: 2, intervalSeconds: 10)
            admissionPreviewResult = res
            cliErrors["admission"] = nil
        } catch {
            cliErrors["admission"] = error.localizedDescription
        }
    }

    // MARK: - Full M2 Window

    /// The full window for as long as the CLI itself accepts a saved one, then the short preview.
    public var admissionResult: CLIDecodedResult<AdmissionData>? {
        if let full = fullWindowResult?.admission, let end = full.envelope.collectedDate,
           Date().timeIntervalSince(end) < Self.fullWindowMaxAgeSeconds {
            return full
        }
        return admissionPreviewResult
    }

    /// The `mmo admit` verdict for the active full M2 window while still within `--max-age`.
    public var admitResult: CLIDecodedResult<AdmitData>? {
        guard let full = fullWindowResult,
              let end = full.admit.envelope.collectedDate ?? full.admission.envelope.collectedDate,
              Date().timeIntervalSince(end) < Self.fullWindowMaxAgeSeconds
        else { return nil }
        return full.admit
    }

    private static let fullWindowMaxAgeSeconds: TimeInterval = 300  // default --max-age of the CLI

    public var isRunningFullWindow: Bool { fullWindowStartedAt != nil }

    public var planPreviewState: PlanPreviewState {
        PlanPreviewState(
            plan: planResult?.envelope,
            error: cliErrors["plan"],
            isLoading: isRefreshing && planResult == nil
        )
    }

    public var planUnavailableMessage: String? {
        planPreviewState.unavailableSummary
    }

    /// True while the last real plan preview carries a token the CLI still accepts.
    public var hasConfirmablePreview: Bool {
        planPreviewState.hasConfirmablePreview()
    }

    /// The window does not depend on the plan of services, only on what is running now.
    public var fullWindowGate: FullWindowGate {
        FullWindowGate(isRunningFullWindow: isRunningFullWindow, isChangingPlan: isChangingPlan)
    }

    public func runFullWindow(
        model: String? = AdmitTarget.defaultModel,
        contextTokens: Int? = AdmitTarget.defaultContextTokens
    ) async {
        guard fullWindowGate.canRun else { return }
        fullWindowStartedAt = Date()
        defer { fullWindowStartedAt = nil }
        do {
            let target = AdmitTarget(model: model, contextTokens: contextTokens)
            fullWindowResult = try await bridge.runFullWindow(
                model: target.model,
                contextTokens: target.contextTokens
            )
            cliErrors["admission"] = nil
        } catch {
            cliErrors["admission"] = error.localizedDescription
        }
    }

    // MARK: - Apply (explicit confirmation for every run)

    public var canApplyPlan: Bool {
        fullWindowGate.canApply(planPreviewState, keeping: keepLabels)
    }

    /// Step 1: a fresh preview with the current --keep labels. Changes nothing.
    public func prepareApply() async {
        guard canApplyPlan else { return }
        isChangingPlan = true
        defer { isChangingPlan = false }
        changeResult = nil
        cliErrors["apply"] = nil
        do {
            let kept = (planResult?.data?.items ?? []).map(\.label).filter { keepLabels.contains($0) }
            let preview = try await bridge.fetchPlanPreview(keep: kept)
            guard preview.usableConfirmation() != nil else {
                cliErrors["apply"] = "The CLI returned no confirmation token (\(preview.data?.applyStatus ?? "no data"))"
                return
            }
            pendingApply = preview
        } catch {
            cliErrors["apply"] = error.localizedDescription
        }
    }

    /// Step 2: runs only from the confirmation dialog, for exactly the items it showed.
    public func confirmApply(_ preview: CLIDecodedResult<PlanData>) async {
        pendingApply = nil
        guard fullWindowGate.canRun else {
            cliErrors["apply"] = "Nothing was applied: \(fullWindowGate.lockedNote ?? "busy")"
            return
        }
        isChangingPlan = true
        do {
            let result = try await bridge.applyPlan(preview)
            changeResult = result
            cliErrors["apply"] = result.data == nil
                ? result.envelope.errors.map { "\($0.code): \($0.message)" }.joined(separator: "; ")
                : nil
        } catch {
            cliErrors["apply"] = "\(error.localizedDescription). Look into the journal before the next run."
        }
        isChangingPlan = false
        explainCache.removeAll()
        await loadPlan()
        await loadServices()
    }

    /// Loads `mmo explain <domain> <label> --json` for an already-observed CLI service key.
    public func loadExplainIfNeeded(for key: ServiceKey) async {
        if explainCache[key] != nil { return }
        explainLoadingKey = key
        explainErrors[key] = nil
        defer {
            if explainLoadingKey == key {
                explainLoadingKey = nil
            }
        }
        do {
            let res = try await bridge.fetchExplain(for: key)
            explainCache[key] = res
        } catch {
            explainErrors[key] = error.localizedDescription
        }
    }

    public func selectService(_ key: ServiceKey) {
        selectedServiceKey = key
        Task {
            await loadExplainIfNeeded(for: key)
        }
    }

    public func toggleKeep(label: String) {
        if keepLabels.contains(label) {
            keepLabels.remove(label)
        } else {
            keepLabels.insert(label)
        }
    }

    // MARK: - Derived Views & Invariants

    private func appendSessionSample(_ sample: HistorySample) {
        let cutoff = sample.timestamp.addingTimeInterval(-JSONLTail.defaultMaxAgeSeconds)
        sessionSamples = sessionSamples.filter { existing in
            let sameBoot = (sample.bootTime == nil || existing.bootTime == nil || existing.bootTime == sample.bootTime)
            return sameBoot && existing.timestamp >= cutoff && abs(existing.timestamp.timeIntervalSince(sample.timestamp)) > 0.5
        }
        sessionSamples.append(sample)
        sessionSamples.sort { $0.timestamp < $1.timestamp }
    }

    /// Merged 2-hour history from passive JSONL files and live session memory polls.
    public var mergedSamples: [HistorySample] {
        let currentBoot = memoryResult?.data?.bootTime ?? profileResult?.data?.bootTime
        let cutoff = Date().addingTimeInterval(-JSONLTail.defaultMaxAgeSeconds)
        var bySecond: [Int: HistorySample] = [:]

        for sample in jsonlSnapshot?.samples ?? [] {
            if let currentBoot, let sb = sample.bootTime, sb != currentBoot { continue }
            guard sample.timestamp >= cutoff else { continue }
            bySecond[Int(sample.timestamp.timeIntervalSince1970)] = sample
        }
        for sample in sessionSamples {
            if let currentBoot, let sb = sample.bootTime, sb != currentBoot { continue }
            guard sample.timestamp >= cutoff else { continue }
            bySecond[Int(sample.timestamp.timeIntervalSince1970)] = sample
        }
        return bySecond.values.sorted { $0.timestamp < $1.timestamp }
    }

    public func samples(for range: HistoryRange) -> [HistorySample] {
        let cutoff = Date().addingTimeInterval(-range.durationSeconds)
        return mergedSamples.filter { $0.timestamp >= cutoff }
    }

    /// Map from running PID to launchd label (from `services --json`).
    public var pidToLabel: [Int: String] {
        var map: [Int: String] = [:]
        for item in servicesResult?.data?.items ?? [] {
            if let pid = item.running.pid, map[pid] == nil {
                map[pid] = item.label
            }
        }
        return map
    }

    public func displayName(for proc: ProcessItem) -> String {
        if proc.isSelf { return "python3 (mmo processes · self)" }
        return pidToLabel[proc.pid] ?? "name not collected"
    }

    /// Returns top known-footprint processes plus top unknown-footprint processes (RSS only orders unknowns; never summed).
    public func topProcesses(knownLimit: Int, unknownLimit: Int) -> (known: [ProcessItem], unknown: [ProcessItem]) {
        guard let items = processesResult?.data?.items else { return ([], []) }
        let known = items
            .filter { $0.footprintBytes != nil }
            .sorted { ($0.footprintBytes ?? -1) > ($1.footprintBytes ?? -1) }
            .prefix(knownLimit)
        let unknown = items
            .filter { $0.footprintBytes == nil && $0.rssBytes != nil }
            .sorted { ($0.rssBytes ?? -1) > ($1.rssBytes ?? -1) }
            .prefix(unknownLimit)
        return (Array(known), Array(unknown))
    }

    public var coverageText: String {
        guard let cov = processesResult?.data?.coverage else {
            return "coverage: \(MMOFormat.noData)"
        }
        let pctStr = cov.percent.resolvedValue.map { String(format: "%.1f%%", $0) } ?? MMOFormat.noData
        return "coverage \(pctStr) (\(cov.footprintAvailable)/\(cov.processes))"
    }

    public var pressureLevel: Int? {
        memoryResult?.data?.levels.layer3.pressureLevel.resolvedValue
    }

    public var pressureStateName: String {
        if let state = memoryResult?.data?.levels.layer3.pressureState.resolvedValue {
            return state
        }
        return memoryResult != nil ? MMOFormat.pressureName(for: pressureLevel) : MMOFormat.noData
    }

    /// Strictly percent (never converted to GB).
    public var memorystatusLevelPercent: Int? {
        memoryResult?.data?.levels.layer3.memorystatusLevel.resolvedValue
    }

    public var headerMetaText: String {
        let memBytes = memoryResult?.data?.levels.layer0.memsize.resolvedValue
        let memStr = memBytes.map { "\(Int(round(Double($0) / Double(1024 * 1024 * 1024)))) GiB" } ?? "memory \(MMOFormat.noData)"
        let build = profileResult?.data?.build ?? memoryResult?.envelope.build
        let buildStr: String
        if let build {
            if let prof = profileResult?.data, !prof.buildVerified {
                buildStr = "\(build) (unverified)"
            } else {
                buildStr = build
            }
        } else {
            buildStr = "build \(MMOFormat.noData)"
        }
        return "\(memStr) · \(buildStr)"
    }

    public var dataSourceStatusText: String {
        if memoryResult != nil {
            let count = jsonlSnapshot?.samples.count ?? 0
            return count > 0 ? "cli + jsonl (\(count)) · live" : "cli direct · live"
        }
        if isRefreshing {
            return "cli · loading…"
        }
        return cliErrors["memory"] != nil ? "cli · error" : "cli · connecting…"
    }

    public var admissionWindowNote: String {
        guard let res = admissionResult, let ad = res.data else {
            return cliErrors["admission"] ?? MMOFormat.noData
        }
        var bits: [String] = []
        if let inc = ad.problems.first(where: { $0.code == "incomplete_window" }) {
            bits.append(inc.detail)
        }
        if ad.problems.contains(where: { $0.code == "layer1_invalid" }) {
            bits.append("F-01 layer1_invalid")
        }
        if bits.isEmpty {
            bits.append("\(res.envelope.samples) pts · \(String(format: "%.0f", res.envelope.windowSeconds)) s")
        }
        return bits.joined(separator: " · ")
    }

    public var verdictPresentation: AdmissionVerdictPresentation {
        AdmissionVerdictPresentation.make(
            admit: admitResult?.envelope,
            admission: admissionResult?.envelope,
            windowNote: admissionWindowNote
        )
    }

    /// CLI command of the preview that Apply would confirm (with the current `--keep` toggles).
    public var previewPlanCommand: String {
        let items = planResult?.data?.items ?? []
        let kept = items.map(\.label).filter { keepLabels.contains($0) }
        return "mmo plan --dry-run" + kept.map { " --keep \($0)" }.joined()
    }
}
