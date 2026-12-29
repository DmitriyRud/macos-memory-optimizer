import Foundation

// MARK: - Evidence class (estimate, admit, matrix)

/// Class of the data behind a memory number. A value this build does not know is kept as is.
public enum EvidenceClass: RawRepresentable, Codable, Sendable, Equatable {
    case measured
    case interrupted
    case advisory
    case other(String)

    public init(rawValue: String) {
        switch rawValue {
        case "measured": self = .measured
        case "interrupted": self = .interrupted
        case "advisory": self = .advisory
        default: self = .other(rawValue)
        }
    }

    public var rawValue: String {
        switch self {
        case .measured: return "measured"
        case .interrupted: return "interrupted"
        case .advisory: return "advisory"
        case .other(let value): return value
        }
    }
}

// MARK: - estimate --json

public struct FitData: Codable, Sendable, Equatable {
    /// `FITS`, `TIGHT`, `DOES_NOT_FIT` or `UNKNOWN`.
    public let status: String
    public let reason: String
    public let reasonCodes: [String]

    enum CodingKeys: String, CodingKey {
        case status
        case reason
        case reasonCodes = "reason_codes"
    }
}

public struct EstimateInputs: Codable, Sendable, Equatable {
    public let contextTokens: Int
    /// `argument`, `ollama_params` or `assumed`.
    public let contextSource: String
    public let batch: Int

    enum CodingKeys: String, CodingKey {
        case contextTokens = "context_tokens"
        case contextSource = "context_source"
        case batch
    }
}

public struct EstimateData: Codable, Sendable, Equatable {
    public let model: String
    public let evidenceClass: EvidenceClass?
    public let evidenceNote: String?
    public let interruptedRuns: Int?
    /// Peak of interrupted runs: a lower bound of the risk, never a calibration.
    public let riskPeakLowerBound: Metric<Int>?
    public let fit: FitData
    public let required: Metric<Int>
    public let weights: Metric<Int>
    public let kvCache: Metric<Int>
    public let engineOverhead: Metric<Int>
    public let engineOverheadCalibrated: Bool
    public let inputs: EstimateInputs

    enum CodingKeys: String, CodingKey {
        case model
        case evidenceClass = "evidence_class"
        case evidenceNote = "evidence_note"
        case interruptedRuns = "interrupted_runs"
        case riskPeakLowerBound = "risk_peak_lower_bound"
        case fit
        case required
        case weights
        case kvCache = "kv_cache"
        case engineOverhead = "engine_overhead"
        case engineOverheadCalibrated = "engine_overhead_calibrated"
        case inputs
    }
}

// MARK: - matrix --json

/// The evidence part of `mmo matrix`; sizes of the cells are not decoded, the app does not show them.
public struct MatrixData: Codable, Sendable, Equatable {
    public struct Cell: Codable, Sendable, Equatable {
        public let contextTokens: Int
        public let evidenceClass: EvidenceClass?
        public let evidenceNote: String?
        public let riskPeakLowerBound: Metric<Int>?

        enum CodingKeys: String, CodingKey {
            case contextTokens = "context_tokens"
            case evidenceClass = "evidence_class"
            case evidenceNote = "evidence_note"
            case riskPeakLowerBound = "risk_peak_lower_bound"
        }
    }

    public struct Row: Codable, Sendable, Equatable {
        public let quant: String
        public let cells: [Cell]
    }

    public let model: String
    public let evidenceClass: EvidenceClass?
    public let evidenceNote: String?
    public let interruptedRuns: Int?
    public let riskPeakLowerBound: Metric<Int>?
    public let rows: [Row]

    enum CodingKeys: String, CodingKey {
        case model
        case evidenceClass = "evidence_class"
        case evidenceNote = "evidence_note"
        case interruptedRuns = "interrupted_runs"
        case riskPeakLowerBound = "risk_peak_lower_bound"
        case rows
    }
}

// MARK: - admit --json

public struct MemoryConsumer: Codable, Sendable, Equatable {
    /// Name of the program, nil when only its pid is known.
    public let name: String?
    public let pids: [Int]
    public let footprint: Metric<Int>
    public let remoteAccess: Bool

    enum CodingKeys: String, CodingKey {
        case name
        case pids
        case footprint
        case remoteAccess = "remote_access"
    }
}

/// What to free after DEFER or DENY. The CLI closes nothing, and neither does the app.
public struct FreeMemoryData: Codable, Sendable, Equatable {
    public let summary: String
    public let consumers: [MemoryConsumer]
}

public struct AdmitData: Codable, Sendable, Equatable {
    public let decision: String
    public let reason: String
    public let answer: String
    public let explanation: String
    public let evidenceClass: EvidenceClass?
    public let evidenceNote: String?
    public let riskPeakLowerBound: Metric<Int>?
    public let model: String?
    public let windowValid: Bool?
    public let problems: [WindowProblem]
    public let freeMemory: FreeMemoryData?
    public let estimate: EstimateData?

    enum CodingKeys: String, CodingKey {
        case decision
        case reason
        case answer
        case explanation
        case evidenceClass = "evidence_class"
        case evidenceNote = "evidence_note"
        case riskPeakLowerBound = "risk_peak_lower_bound"
        case model
        case windowValid = "window_valid"
        case problems
        case freeMemory = "free_memory"
        case estimate
    }
}

/// Both answers for one full M2 window.
public struct FullWindowResult: Sendable, Equatable {
    public let admission: CLIDecodedResult<AdmissionData>
    public let admit: CLIDecodedResult<AdmitData>
}

public extension Envelope where DataPayload == AdmitData {
    /// Same rule as `mmo.consumer.admission_permits` for `admit`.
    func admissionPermits() -> Bool {
        let overheadCodes: Set<String> = ["engine_overhead_unknown", "engine_overhead_uncalibrated"]
        let permitsEvidence: (EvidenceClass?) -> Bool = { $0 == nil || $0 == .measured }
        return schemaVersion == 1 && command == "admit" && exitCode == 0
            && data?.decision == "ALLOW" && data?.answer == "можно"
            && data?.model?.isEmpty == false
            && permitsEvidence(data?.evidenceClass)
            && data?.windowValid == true && data?.problems.isEmpty == true
            && permitsEvidence(data?.estimate?.evidenceClass)
            && data?.estimate?.engineOverheadCalibrated == true
            && !warnings.contains { overheadCodes.contains($0.code) }
    }
}

// MARK: - UI Verdict Presentation

/// Semantic color tone for admission/admit badges in the UI.
public enum VerdictTone: String, Sendable, Equatable {
    case ok
    case warn
    case crit
    case unk
    case neutral
}

/// Pure presentation model for M2 admission + `mmo admit` verdicts.
/// Ensures memory-conditions `ALLOW / STABLE` is never presented as model admission `ALLOW`.
public struct AdmissionVerdictPresentation: Sendable, Equatable {
    public static let conditionsOnlyOKText = "memory conditions OK · model NOT verified by this run"
    public static let admitNotRunText = "admit not run"
    public static let cascadeStableBadgeText = "CONDITIONS OK / STABLE"

    public let popoverTitle: String
    public let popoverBadgeText: String
    public let popoverSubtitle: String
    public let planHeaderBadgeText: String
    public let tone: VerdictTone
    public let memoryConditionsSummary: String
    public let admitSummary: String
    public let hasAdmit: Bool

    public static func make(
        admit: Envelope<AdmitData>?,
        admission: Envelope<AdmissionData>?,
        windowNote: String
    ) -> AdmissionVerdictPresentation {
        let memorySummary: String = {
            guard let ad = admission?.data else { return windowNote }
            if ad.decision == "ALLOW" || ad.reason == "STABLE" {
                return conditionsOnlyOKText
            }
            return "\(ad.decision) / \(ad.reason)"
        }()

        if let admitEnv = admit, let admitData = admitEnv.data {
            switch admitData.decision {
            case "DEFER":
                return AdmissionVerdictPresentation(
                    popoverTitle: "DEFER",
                    popoverBadgeText: "exit \(admitEnv.exitCode)",
                    popoverSubtitle: "\(admitData.reason) · \(windowNote)",
                    planHeaderBadgeText: "DEFER / \(admitData.reason) · exit \(admitEnv.exitCode)",
                    tone: .warn,
                    memoryConditionsSummary: memorySummary,
                    admitSummary: "DEFER / \(admitData.reason)",
                    hasAdmit: true
                )
            case "DENY":
                return AdmissionVerdictPresentation(
                    popoverTitle: "DENY",
                    popoverBadgeText: "exit \(admitEnv.exitCode)",
                    popoverSubtitle: "\(admitData.reason) · \(windowNote)",
                    planHeaderBadgeText: "DENY / \(admitData.reason) · exit \(admitEnv.exitCode)",
                    tone: .crit,
                    memoryConditionsSummary: memorySummary,
                    admitSummary: "DENY / \(admitData.reason)",
                    hasAdmit: true
                )
            case "ALLOW":
                if admitEnv.admissionPermits() {
                    return AdmissionVerdictPresentation(
                        popoverTitle: "ALLOW",
                        popoverBadgeText: "exit \(admitEnv.exitCode)",
                        popoverSubtitle: "\(admitData.reason) · \(windowNote)",
                        planHeaderBadgeText: "ALLOW / \(admitData.reason) · exit \(admitEnv.exitCode)",
                        tone: .ok,
                        memoryConditionsSummary: memorySummary,
                        admitSummary: "ALLOW / \(admitData.reason)",
                        hasAdmit: true
                    )
                }
                let badge = (admitData.model?.isEmpty != false) ? "no model" : "unverified"
                return AdmissionVerdictPresentation(
                    popoverTitle: "CONDITIONS OK",
                    popoverBadgeText: badge,
                    popoverSubtitle: "\(conditionsOnlyOKText) · \(windowNote)",
                    planHeaderBadgeText: conditionsOnlyOKText,
                    tone: .neutral,
                    memoryConditionsSummary: memorySummary,
                    admitSummary: conditionsOnlyOKText,
                    hasAdmit: true
                )
            default:
                return AdmissionVerdictPresentation(
                    popoverTitle: admitData.decision,
                    popoverBadgeText: "exit \(admitEnv.exitCode)",
                    popoverSubtitle: "\(admitData.reason) · \(windowNote)",
                    planHeaderBadgeText: "\(admitData.decision) / \(admitData.reason) · exit \(admitEnv.exitCode)",
                    tone: .unk,
                    memoryConditionsSummary: memorySummary,
                    admitSummary: "\(admitData.decision) / \(admitData.reason)",
                    hasAdmit: true
                )
            }
        }

        let noAdmitTone = memoryConditionsTone(for: admission?.data?.decision)
        let subtitle = admission?.data != nil ? "\(memorySummary) · \(windowNote)" : windowNote
        return AdmissionVerdictPresentation(
            popoverTitle: admitNotRunText,
            popoverBadgeText: "—",
            popoverSubtitle: subtitle,
            planHeaderBadgeText: admitNotRunText,
            tone: noAdmitTone,
            memoryConditionsSummary: memorySummary,
            admitSummary: admitNotRunText,
            hasAdmit: false
        )
    }

    /// Tone for a memory-conditions decision (never green `.ok`, since conditions alone do not verify a model).
    public static func memoryConditionsTone(for decision: String?) -> VerdictTone {
        switch decision {
        case "ALLOW": return .neutral
        case "DEFER": return .warn
        case "DENY": return .crit
        default: return .unk
        }
    }
}
