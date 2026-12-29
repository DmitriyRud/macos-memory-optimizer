import Foundation

// MARK: - plan --dry-run --json

/// Token of one preview. The CLI issues it only when this very preview can be applied.
public struct PlanConfirmation: Codable, Sendable, Equatable {
    public let token: String
    public let validSeconds: Int

    enum CodingKeys: String, CodingKey {
        case token
        case validSeconds = "valid_s"
    }
}

public struct PlanInitialState: Codable, Sendable, Equatable {
    public let override: String
    public let effectivePolicy: String
    public let loaded: Bool?
    public let running: String
    public let plistPath: String?

    enum CodingKeys: String, CodingKey {
        case override
        case effectivePolicy = "effective_policy"
        case loaded
        case running
        case plistPath = "plist_path"
    }
}

public struct PlanOverrideChange: Codable, Sendable, Equatable {
    public let from: String
    public let to: String
}

public struct PlanChange: Codable, Sendable, Equatable {
    public let override: PlanOverrideChange
    public let runningProcess: String

    enum CodingKeys: String, CodingKey {
        case override
        case runningProcess = "running_process"
    }
}

public struct PlanRecovery: Codable, Sendable, Equatable {
    public let method: String
    public let exactRollback: Bool

    enum CodingKeys: String, CodingKey {
        case method
        case exactRollback = "exact_rollback"
    }
}

public struct PlanItem: Codable, Sendable, Equatable, Identifiable {
    public let domain: String
    public let label: String
    public let action: String
    public let initialState: PlanInitialState
    public let change: PlanChange
    public let risk: String
    public let limitations: [String]
    public let recovery: PlanRecovery
    public let stateFingerprint: String

    public var id: String { "\(domain)::\(label)" }

    enum CodingKeys: String, CodingKey {
        case domain
        case label
        case action
        case initialState = "initial_state"
        case change
        case risk
        case limitations
        case recovery
        case stateFingerprint = "state_fingerprint"
    }
}

public struct PlanExcluded: Codable, Sendable, Equatable, Identifiable {
    public let domain: String?
    public let label: String?
    public let reason: String

    public var id: String { "\(domain ?? "?")::\(label ?? "?")::\(reason)" }
}

public struct PlanData: Codable, Sendable, Equatable {
    public let dryRun: Bool
    public let applyAvailable: Bool
    public let applyStatus: String
    public let confirmation: PlanConfirmation?
    public let rule: String
    public let domain: String
    public let requiresPerRunConfirmation: Bool
    public let graphComplete: Bool
    public let limitations: [String]
    public let items: [PlanItem]
    public let excluded: [PlanExcluded]
    public let keep: [String]

    enum CodingKeys: String, CodingKey {
        case dryRun = "dry_run"
        case applyAvailable = "apply_available"
        case applyStatus = "apply_status"
        case confirmation
        case rule
        case domain
        case requiresPerRunConfirmation = "requires_per_run_confirmation"
        case graphComplete = "graph_complete"
        case limitations
        case items
        case excluded
        case keep
    }

    public var hasExactRollback: Bool {
        items.contains { $0.recovery.exactRollback }
    }
}

public extension Envelope where DataPayload == PlanData {
    /// The token, only while the CLI still accepts it: schema v1 `plan`, status `ok`, exit 0,
    /// dry-run with items, apply available, valid token format, and not expired.
    func usableConfirmation(at now: Date = Date()) -> PlanConfirmation? {
        guard isSchemaValid, command == "plan", status == .ok, exitCode == 0,
              let plan = data, plan.dryRun, plan.applyAvailable, !plan.items.isEmpty,
              let confirmation = plan.confirmation, confirmation.validSeconds > 0,
              CLICommand.isValidToken(confirmation.token),
              let issued = collectedDate,
              now < issued.addingTimeInterval(TimeInterval(confirmation.validSeconds))
        else { return nil }
        return confirmation
    }
}

public extension CLIDecodedResult where T == PlanData {
    func usableConfirmation(at now: Date = Date()) -> PlanConfirmation? {
        envelope.usableConfirmation(at: now)
    }
}

/// Honest state of the read-only `mmo plan --dry-run` preview; it decides only about Apply.
public struct PlanPreviewState: Sendable, Equatable {
    public let plan: Envelope<PlanData>?
    public let error: String?
    public let isLoading: Bool

    public init(
        plan: Envelope<PlanData>? = nil,
        error: String? = nil,
        isLoading: Bool = false
    ) {
        self.plan = plan
        self.error = error
        self.isLoading = isLoading
    }

    /// True only when a real `mmo plan --dry-run` result succeeded with a valid, unexpired token
    /// and no plan read error is active.
    public func hasConfirmablePreview(at now: Date = Date()) -> Bool {
        guard error == nil else { return false }
        return plan?.usableConfirmation(at: now) != nil
    }

    /// True when the real plan read failed or returned no plan payload.
    public var isPlanUnavailable: Bool {
        error != nil || plan?.data == nil
    }

    /// Honest status message when plan data is unavailable; nil when a `PlanData` payload is present.
    public var unavailableSummary: String? {
        if let error, !error.isEmpty {
            return error.hasPrefix("Plan unavailable") ? error : "Plan unavailable: \(error)"
        }
        if let env = plan, env.data == nil {
            let details = env.errors.map { "\($0.code): \($0.message)" }.joined(separator: "; ")
            return details.isEmpty ? "Plan unavailable" : "Plan unavailable: \(details)"
        }
        if plan == nil {
            return isLoading ? "Loading plan…" : "Plan unavailable"
        }
        return nil
    }
}

/// When the full M2 window may start and when a plan may be applied.
///
/// The window only reads (`measure`, `admission`, `admit`), so an empty, missing or expired plan
/// does not lock it. It waits for a running change: the change would disturb the measurement.
public struct FullWindowGate: Sendable, Equatable {
    public let isRunningFullWindow: Bool
    public let isChangingPlan: Bool

    public init(isRunningFullWindow: Bool, isChangingPlan: Bool) {
        self.isRunningFullWindow = isRunningFullWindow
        self.isChangingPlan = isChangingPlan
    }

    public var canRun: Bool { !isRunningFullWindow && !isChangingPlan }

    /// Short label for the locked control; nil when it is open.
    public var lockedNote: String? {
        if isRunningFullWindow { return "The window is running" }
        return isChangingPlan ? "Waits for the plan change" : nil
    }

    /// Apply still needs a confirmable preview with at least one job that is not kept,
    /// and never runs next to a window or another change.
    public func canApply(
        _ preview: PlanPreviewState, keeping kept: Set<String> = [], at now: Date = Date()
    ) -> Bool {
        guard canRun, preview.hasConfirmablePreview(at: now) else { return false }
        return preview.plan?.data?.items.contains { !kept.contains($0.label) } ?? false
    }
}

// MARK: - plan --apply --json

public struct PlanChangeItem: Codable, Sendable, Equatable, Identifiable {
    public let domain: String
    public let label: String
    /// `changed`, `failed` or `not_attempted`.
    public let state: String

    public var id: String { "\(domain)::\(label)" }
}

public struct PlanVerificationProblem: Codable, Sendable, Equatable {
    public let label: String?
    public let reason: String
}

public struct PlanVerification: Codable, Sendable, Equatable {
    public let verified: Bool
    public let problems: [PlanVerificationProblem]
}

public struct PlanChangeData: Codable, Sendable, Equatable {
    public let dryRun: Bool
    public let domain: String
    public let transaction: String
    public let journal: String
    public let items: [PlanChangeItem]
    public let changed: Int
    public let verification: PlanVerification

    enum CodingKeys: String, CodingKey {
        case dryRun = "dry_run"
        case domain
        case transaction
        case journal
        case items
        case changed
        case verification
    }
}

// MARK: - collect --json

public struct CollectData: Codable, Sendable, Equatable {
    public let logDir: String
    public let recordsWritten: Int
    public let files: [String]
    public let interrupted: Bool
    public let keepDays: Int

    enum CodingKeys: String, CodingKey {
        case logDir = "log_dir"
        case recordsWritten = "records_written"
        case files
        case interrupted
        case keepDays = "keep_days"
    }
}
