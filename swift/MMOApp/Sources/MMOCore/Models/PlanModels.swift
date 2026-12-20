import Foundation

// MARK: - plan --dry-run --json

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
