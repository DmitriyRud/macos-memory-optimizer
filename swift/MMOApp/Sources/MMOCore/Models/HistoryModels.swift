import Foundation

// MARK: - JSONL History Record (mmo-YYYYMMDD.jsonl)

public struct JSONLProfile: Codable, Sendable, Equatable {
    public let osVersion: String?
    public let build: String?
    public let buildVerified: Bool
    public let arch: String?
    public let modelName: String?
    public let cpuCount: Int?

    enum CodingKeys: String, CodingKey {
        case osVersion = "os_version"
        case build
        case buildVerified = "build_verified"
        case arch
        case modelName = "model_name"
        case cpuCount = "cpu_count"
    }
}

public struct JSONLProcessTopItem: Codable, Sendable, Equatable {
    public let pid: Int
    public let start: String
    public let footprintBytes: Int?
    public let footprintError: String?
    public let rssBytes: Int
    public let isSelf: Bool

    enum CodingKeys: String, CodingKey {
        case pid
        case start
        case footprintBytes = "footprint_bytes"
        case footprintError = "footprint_error"
        case rssBytes = "rss_bytes"
        case isSelf = "self"
    }
}

public struct JSONLProcessCoverage: Codable, Sendable, Equatable {
    public let processes: Int
    public let footprintAvailable: Int
    public let percent: Double

    enum CodingKeys: String, CodingKey {
        case processes
        case footprintAvailable = "footprint_available"
        case percent
    }
}

public struct JSONLProcessesBlock: Codable, Sendable, Equatable {
    public let top: [JSONLProcessTopItem]
    public let limit: Int
    public let coverage: JSONLProcessCoverage
    public let unavailable: Bool?
}

public struct JSONLDomainSummary: Codable, Sendable, Equatable {
    public let total: Int
    public let loaded: [String: Int]
    public let running: [String: Int]
    public let protection: [String: Int]
}

public struct JSONLServicesSummary: Codable, Sendable, Equatable {
    public let total: Int
    public let byDomain: [String: JSONLDomainSummary]

    enum CodingKeys: String, CodingKey {
        case total
        case byDomain = "by_domain"
    }
}

public struct CollectorSelfUsage: Codable, Sendable, Equatable {
    public let pid: Int
    public let rssBytes: Int
    public let footprintBytes: Int?
    public let footprintError: String?
    public let cpuUserSeconds: Double
    public let cpuSystemSeconds: Double

    enum CodingKeys: String, CodingKey {
        case pid
        case rssBytes = "rss_bytes"
        case footprintBytes = "footprint_bytes"
        case footprintError = "footprint_error"
        case cpuUserSeconds = "cpu_user_s"
        case cpuSystemSeconds = "cpu_system_s"
    }
}

public struct JSONLHistoryRecord: Codable, Sendable, Equatable {
    public let schemaVersion: Int
    public let collectedAt: String
    public let bootTime: Int?
    public let sequence: Int
    public let profile: JSONLProfile
    public let memory: MemoryData
    public let processes: JSONLProcessesBlock
    public let servicesSummary: JSONLServicesSummary
    public let collectorSelf: CollectorSelfUsage
    public let warnings: [Issue]

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case collectedAt = "collected_at"
        case bootTime = "boot_time"
        case sequence
        case profile
        case memory
        case processes
        case servicesSummary = "services_summary"
        case collectorSelf = "collector_self"
        case warnings
    }
}

// MARK: - Normalized Chart Sample

public enum HistoryRange: String, CaseIterable, Identifiable, Sendable {
    case fifteenMinutes = "15m"
    case oneHour = "1h"
    case twoHours = "2h"

    public var id: String { rawValue }

    public var buttonTitle: String {
        switch self {
        case .fifteenMinutes: return "15 min"
        case .oneHour: return "1 h"
        case .twoHours: return "2 h"
        }
    }

    public var headingLabel: String {
        switch self {
        case .fifteenMinutes: return "15 min"
        case .oneHour: return "1 hour"
        case .twoHours: return "2 hours"
        }
    }

    public var durationSeconds: TimeInterval {
        switch self {
        case .fifteenMinutes: return 15 * 60
        case .oneHour: return 60 * 60
        case .twoHours: return 2 * 60 * 60
        }
    }
}

/// Flattened single point for the Popover 2 h sparkline and the History 3-track Swift Charts.
public struct HistorySample: Sendable, Equatable, Identifiable {
    public let timestamp: Date
    public let bootTime: Int?
    public let pressureLevel: Int?
    /// Strictly percent (never converted to GB).
    public let memorystatusLevel: Int?
    public let swapUsedBytes: Int?
    public let pageouts: Int?
    public let swapouts: Int?
    public let freePages: Int?
    public let speculativePages: Int?
    public let activePages: Int?
    public let inactivePages: Int?
    public let throttledPages: Int?
    public let wiredPages: Int?
    public let compressorOccupiedPages: Int?
    public let usablePages: Int?
    public let pageSize: Int?
    public let residualPages: Int?
    public let tolerancePages: Int?
    /// Nil for JSONL written before the M1 range was introduced.
    public let toleranceMinPages: Int?
    public let toleranceMaxPages: Int?
    public let reconciliation: String?
    public let inconsistentSnapshot: Bool
    public let fromJSONL: Bool

    public var id: TimeInterval { timestamp.timeIntervalSince1970 }

    /// Nil when the build has no M1 range.
    public var residualTolerance: ResidualTolerance? {
        ResidualTolerance(tolerance: tolerancePages, min: toleranceMinPages, max: toleranceMaxPages)
    }

    /// True if the Layer 1 residual is outside the M1 tolerance (F-01) or snapshot is inconsistent.
    public var isF01Triggered: Bool {
        if inconsistentSnapshot { return true }
        if let recon = reconciliation, recon != "VALID" { return true }
        if let res = residualPages, let tol = residualTolerance, !tol.contains(res) { return true }
        return false
    }

    public init?(memory: MemoryData, fromJSONL: Bool) {
        guard let date = memory.timestampDate else { return nil }
        let l0 = memory.levels.layer0
        let l1 = memory.levels.layer1
        let l3 = memory.levels.layer3
        let l4 = memory.levels.layer4

        self.timestamp = date
        self.bootTime = memory.bootTime
        self.pressureLevel = l3.pressureLevel.resolvedValue
        self.memorystatusLevel = l3.memorystatusLevel.resolvedValue
        self.swapUsedBytes = l4.swapUsed.resolvedValue
        self.pageouts = l4.pageouts.resolvedValue
        self.swapouts = l4.swapouts.resolvedValue
        self.freePages = l1.free.resolvedValue
        self.speculativePages = l1.speculative.resolvedValue
        self.activePages = l1.active.resolvedValue
        self.inactivePages = l1.inactive.resolvedValue
        self.throttledPages = l1.throttled.resolvedValue
        self.wiredPages = l1.wired.resolvedValue
        self.compressorOccupiedPages = l1.compressorOccupied.resolvedValue
        self.usablePages = l0.usablePages.resolvedValue
        self.pageSize = l0.pageSize.resolvedValue
        self.residualPages = l1.residual.resolvedValue
        self.tolerancePages = l1.tolerance.resolvedValue
        self.toleranceMinPages = l1.toleranceMin?.resolvedValue
        self.toleranceMaxPages = l1.toleranceMax?.resolvedValue
        self.reconciliation = l1.reconciliation.resolvedValue
        self.inconsistentSnapshot = memory.inconsistentSnapshot
        self.fromJSONL = fromJSONL
    }

    /// Computes positive per-second counter deltas for consecutive samples.
    public static func rateSeries(
        _ samples: [HistorySample],
        keyPath: KeyPath<HistorySample, Int?>
    ) -> [Double?] {
        samples.enumerated().map { idx, current in
            guard idx > 0 else { return nil }
            let previous = samples[idx - 1]
            let dt = current.timestamp.timeIntervalSince(previous.timestamp)
            guard dt > 0,
                  let cur = current[keyPath: keyPath],
                  let prev = previous[keyPath: keyPath],
                  cur >= prev
            else {
                return nil
            }
            return Double(cur - prev) / dt
        }
    }
}

// MARK: - Formatting Helpers

public enum MMOFormat {
    public static let noData = "No data"

    public static func bytes(_ bytes: Int?) -> String {
        guard let bytes else { return noData }
        let gib = Double(1024 * 1024 * 1024)
        let mib = Double(1024 * 1024)
        let absVal = abs(Double(bytes))
        if absVal >= gib {
            return String(format: "%.2f GiB", Double(bytes) / gib)
        }
        if absVal >= mib {
            if absVal >= 100 * mib {
                return String(format: "%.0f MiB", Double(bytes) / mib)
            }
            return String(format: "%.1f MiB", Double(bytes) / mib)
        }
        if absVal >= 1024 {
            return String(format: "%.0f KiB", Double(bytes) / 1024.0)
        }
        return "\(bytes) B"
    }

    public static func gibNumber(_ bytes: Int?) -> String {
        guard let bytes else { return noData }
        return String(format: "%.2f", Double(bytes) / Double(1024 * 1024 * 1024))
    }

    public static func integer(_ value: Int?) -> String {
        guard let value else { return noData }
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.groupingSeparator = " "
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter.string(from: NSNumber(value: value)) ?? "\(value)"
    }

    public static func signedInteger(_ value: Int?) -> String {
        guard let value else { return noData }
        let prefix = value > 0 ? "+" : ""
        return prefix + integer(value)
    }

    public static func rate(_ value: Double?) -> String {
        guard let value, value.isFinite else { return noData }
        if value >= 10 {
            return String(format: "%.0f/s", value)
        }
        return String(format: "%.1f/s", value)
    }

    public static func clockTime(_ date: Date?, withSeconds: Bool = false) -> String {
        guard let date else { return noData }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = withSeconds ? "HH:mm:ss" : "HH:mm"
        return formatter.string(from: date)
    }

    public static func pressureName(for level: Int?) -> String {
        switch level {
        case 1: return "NORMAL"
        case 2: return "WARN"
        case 4: return "CRITICAL"
        default: return "UNKNOWN"
        }
    }
}
