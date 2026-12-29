import Foundation

// MARK: - profile --json

public struct Capabilities: Codable, Sendable, Equatable {
    public let sysctl: Bool
    public let vmStat: Bool
    public let hostVmInfo64: Bool
    public let footprintSysFootprint: Bool
    public let launchctlPrintGui: Bool
    public let launchctlPrintDisabled: Bool
    public let procPidRusageSelf: Bool
    public let btm: Bool
    public let sudoRead: Bool

    enum CodingKeys: String, CodingKey {
        case sysctl
        case vmStat = "vm_stat"
        case hostVmInfo64 = "host_vm_info64"
        case footprintSysFootprint = "footprint_sysFootprint"
        case launchctlPrintGui = "launchctl_print_gui"
        case launchctlPrintDisabled = "launchctl_print_disabled"
        case procPidRusageSelf = "proc_pid_rusage_self"
        case btm
        case sudoRead = "sudo_read"
    }
}

public struct ProfileData: Codable, Sendable, Equatable {
    public let osVersion: String?
    public let build: String?
    public let buildVerified: Bool
    public let pageSize: Metric<Int>
    public let usableMemory: Metric<Int>
    public let bootTime: Int?
    public let bootCarveout: Metric<Int>
    public let capabilities: Capabilities
    public let capabilityNotes: [String: String]?
    public let selfPid: Int

    enum CodingKeys: String, CodingKey {
        case osVersion = "os_version"
        case build
        case buildVerified = "build_verified"
        case pageSize = "page_size"
        case usableMemory = "usable_memory"
        case bootTime = "boot_time"
        case bootCarveout = "boot_carveout"
        case capabilities
        case capabilityNotes = "capability_notes"
        case selfPid = "self_pid"
    }
}

// MARK: - memory --json (Layers 0-5)

public struct Layer0Physical: Codable, Sendable, Equatable {
    public let memsize: Metric<Int>
    public let memsizeUsable: Metric<Int>
    public let pageSize: Metric<Int>
    public let reserved: Metric<Int>
    public let usablePages: Metric<Int>
    public let bootCarveout: Metric<Int>

    enum CodingKeys: String, CodingKey {
        case memsize
        case memsizeUsable = "memsize_usable"
        case pageSize = "page_size"
        case reserved
        case usablePages = "usable_pages"
        case bootCarveout = "boot_carveout"
    }
}

/// Assumption M1: accepted range of the Layer 1 residual, in pages.
public enum ResidualTolerance: Sendable, Equatable {
    /// `tolerance_min...tolerance_max`.
    case range(ClosedRange<Int>)
    /// JSON written before `tolerance_min` / `tolerance_max` existed: `|residual| <= tolerance`.
    case symmetric(Int)

    public init?(tolerance: Int?, min: Int?, max: Int?) {
        if let min, let max, min <= max {
            self = .range(min...max)
        } else if let tolerance {
            self = .symmetric(tolerance)
        } else {
            return nil
        }
    }

    public func contains(_ residual: Int) -> Bool {
        switch self {
        case .range(let range): return range.contains(residual)
        case .symmetric(let limit): return abs(residual) <= limit
        }
    }

    /// `"100–700"` or, for older JSON, `"±N"`.
    public var label: String {
        switch self {
        case .range(let range):
            return "\(MMOFormat.integer(range.lowerBound))–\(MMOFormat.integer(range.upperBound))"
        case .symmetric(let limit):
            return "±\(MMOFormat.integer(limit))"
        }
    }
}

public struct Layer1Resident: Codable, Sendable, Equatable {
    public let free: Metric<Int>
    public let speculative: Metric<Int>
    public let active: Metric<Int>
    public let inactive: Metric<Int>
    public let throttled: Metric<Int>
    public let wired: Metric<Int>
    public let compressorOccupied: Metric<Int>
    public let sum: Metric<Int>
    public let residual: Metric<Int>
    /// Upper bound of the M1 range; kept as one number for the JSON v1 contract.
    public let tolerance: Metric<Int>
    /// Absent in JSON written before the M1 range was introduced.
    public let toleranceMin: Metric<Int>?
    public let toleranceMax: Metric<Int>?
    public let reconciliation: Metric<String>
    public let immediatelyFree: Metric<Int>

    enum CodingKeys: String, CodingKey {
        case free
        case speculative
        case active
        case inactive
        case throttled
        case wired
        case compressorOccupied = "compressor_occupied"
        case sum
        case residual
        case tolerance
        case toleranceMin = "tolerance_min"
        case toleranceMax = "tolerance_max"
        case reconciliation
        case immediatelyFree = "immediately_free"
    }

    /// Nil when the build has no M1 range.
    public var residualTolerance: ResidualTolerance? {
        ResidualTolerance(
            tolerance: tolerance.resolvedValue,
            min: toleranceMin?.resolvedValue,
            max: toleranceMax?.resolvedValue
        )
    }
}

public struct Layer2Properties: Codable, Sendable, Equatable {
    public let fileBacked: Metric<Int>
    public let anonymous: Metric<Int>
    public let purgeable: Metric<Int>
    public let compressorStored: Metric<Int>
    public let pageableMinusBacking: Metric<Int>
    public let compressionRatio: Metric<Double>
    public let fileBackedUpperBound: Metric<Int>
    public let purgeableUpperBound: Metric<Int>

    enum CodingKeys: String, CodingKey {
        case fileBacked = "file_backed"
        case anonymous
        case purgeable
        case compressorStored = "compressor_stored"
        case pageableMinusBacking = "pageable_minus_backing"
        case compressionRatio = "compression_ratio"
        case fileBackedUpperBound = "file_backed_upper_bound"
        case purgeableUpperBound = "purgeable_upper_bound"
    }
}

public struct Layer3Pressure: Codable, Sendable, Equatable {
    public let pressureLevel: Metric<Int>
    public let pressureState: Metric<String>
    /// Strictly percent (never converted to GB).
    public let memorystatusLevel: Metric<Int>

    enum CodingKeys: String, CodingKey {
        case pressureLevel = "pressure_level"
        case pressureState = "pressure_state"
        case memorystatusLevel = "memorystatus_level"
    }
}

public struct Layer4Diagnostics: Codable, Sendable, Equatable {
    public let compressions: Metric<Int>?
    public let decompressions: Metric<Int>?
    public let pageins: Metric<Int>?
    public let swapins: Metric<Int>?
    public let faults: Metric<Int>?
    public let purged: Metric<Int>?
}

public struct Layer4Dynamics: Codable, Sendable, Equatable {
    public let swapUsed: Metric<Int>
    public let pageouts: Metric<Int>
    public let swapouts: Metric<Int>
    public let diagnostics: Layer4Diagnostics?

    enum CodingKeys: String, CodingKey {
        case swapUsed = "swap_used"
        case pageouts
        case swapouts
        case diagnostics
    }
}

public struct Layer5Omitted: Codable, Sendable, Equatable {
    public let omitted: Bool
    public let reason: String
}

public struct MemoryLevels: Codable, Sendable, Equatable {
    public let layer0: Layer0Physical
    public let layer1: Layer1Resident
    public let layer2: Layer2Properties
    public let layer3: Layer3Pressure
    public let layer4: Layer4Dynamics
    public let layer5: Layer5Omitted

    enum CodingKeys: String, CodingKey {
        case layer0 = "0"
        case layer1 = "1"
        case layer2 = "2"
        case layer3 = "3"
        case layer4 = "4"
        case layer5 = "5"
    }
}

public struct MemoryData: Codable, Sendable, Equatable {
    public let timestamp: String
    public let bootTime: Int?
    public let levels: MemoryLevels
    public let inconsistentSnapshot: Bool
    public let sysFootprint: Metric<Int>?
    public let notes: [String]?

    enum CodingKeys: String, CodingKey {
        case timestamp
        case bootTime = "boot_time"
        case levels
        case inconsistentSnapshot = "inconsistent_snapshot"
        case sysFootprint = "sys_footprint"
        case notes
    }

    public var timestampDate: Date? {
        DateParsing.parseISO8601(timestamp)
    }
}

// MARK: - measure --json & admission --json

public struct WindowProblem: Codable, Sendable, Equatable {
    public let code: String
    public let detail: String
}

public struct QuartileSummary: Codable, Sendable, Equatable {
    public let n: Int
    public let unit: String
    public let q1: Double?
    public let median: Double?
    public let q3: Double?
    public let method: String?
    public let reason: String?
}

public struct SysFootprintPoint: Codable, Sendable, Equatable {
    public let index: Int
    public let timestamp: String
    public let bootTime: Int?
    public let sysFootprint: Metric<Int>

    enum CodingKeys: String, CodingKey {
        case index
        case timestamp
        case bootTime = "boot_time"
        case sysFootprint = "sys_footprint"
    }
}

public struct MeasureData: Codable, Sendable, Equatable {
    public let series: [MemoryData]
    public let summary: [String: QuartileSummary]
    public let sysFootprint: [SysFootprintPoint]
    public let sysFootprintSchedule: [Int]
    public let selfPid: Int
    public let windowProblems: [WindowProblem]

    enum CodingKeys: String, CodingKey {
        case series
        case summary
        case sysFootprint = "sys_footprint"
        case sysFootprintSchedule = "sys_footprint_schedule"
        case selfPid = "self_pid"
        case windowProblems = "window_problems"
    }
}

public struct AdmissionData: Codable, Sendable, Equatable {
    public let decision: String
    public let reason: String
    public let windowValid: Bool
    public let problems: [WindowProblem]
    public let pressureLevels: [Int?]
    public let trends: [String: [Double?]]
    public let policy: String
    public let limitations: [String]
    public let source: String?

    enum CodingKeys: String, CodingKey {
        case decision
        case reason
        case windowValid = "window_valid"
        case problems
        case pressureLevels = "pressure_levels"
        case trends
        case policy
        case limitations
        case source
    }
}

public extension Envelope where DataPayload == AdmissionData {
    /// Same rule as `mmo.consumer.admission_permits` for `admission`: exit code 0, ALLOW, a valid
    /// window without problems, and pressure level 1 in every sample.
    func admissionPermits() -> Bool {
        schemaVersion == 1 && command == "admission" && exitCode == 0
            && data.map(WindowVerdict.init(admission:))?.permits == true
    }
}

public extension CLIDecodedResult where T == AdmissionData {
    /// Also needs exit code 0 of the process itself, not only of its JSON.
    func admissionPermits() -> Bool { raw.isOK && envelope.admissionPermits() }
}
