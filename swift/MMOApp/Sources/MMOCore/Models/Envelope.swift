import Foundation

/// Status values mapped 1:1 from JSON v1 exit codes (0, 2, 3, 4, 5).
public enum CLIStatus: String, Codable, Sendable, Equatable {
    case ok
    case invalidRequest = "invalid_request"
    case partial
    case refused
    case error
}

/// Provenance values defined by the JSON v1 metric contract.
public enum Provenance: String, Codable, Sendable, Equatable {
    case measured = "MEASURED"
    case computed = "COMPUTED"
    case approximate = "APPROXIMATE"
    case assumed = "ASSUMED"
    case unknown = "UNKNOWN"
}

/// Kind values defined by the JSON v1 metric contract.
public enum MetricKind: String, Codable, Sendable, Equatable {
    case gauge
    case counter
    case rate
    case category
}

/// Warning or error entry in a JSON v1 envelope.
public struct Issue: Codable, Sendable, Equatable {
    public let code: String
    public let field: String
    public let message: String

    public init(code: String, field: String, message: String) {
        self.code = code
        self.field = field
        self.message = message
    }
}

/// JSON v1 metric object enforcing the UNKNOWN provenance rule:
/// when `provenance == .unknown`, `resolvedValue` is always `nil` (never 0).
public struct Metric<Value: Codable & Sendable & Equatable>: Codable, Sendable, Equatable {
    public let value: Value?
    public let unit: String
    public let kind: MetricKind
    public let source: String
    public let provenance: Provenance
    public let reason: String?

    public init(
        value: Value?,
        unit: String,
        kind: MetricKind,
        source: String,
        provenance: Provenance,
        reason: String? = nil
    ) {
        self.value = value
        self.unit = unit
        self.kind = kind
        self.source = source
        self.provenance = provenance
        self.reason = reason
    }

    /// Returns the measured/computed value, or `nil` whenever provenance is `UNKNOWN`.
    public var resolvedValue: Value? {
        guard provenance != .unknown else { return nil }
        return value
    }

    public var isUnknown: Bool {
        provenance == .unknown || value == nil
    }
}

/// Top-level JSON v1 envelope returned by every `mmo <subcommand> --json` invocation.
public struct Envelope<DataPayload: Codable & Sendable & Equatable>: Codable, Sendable, Equatable {
    public let schemaVersion: Int
    public let command: String?
    public let status: CLIStatus
    public let exitCode: Int
    public let collectedAt: String?
    public let build: String?
    public let samples: Int
    public let windowSeconds: Double
    public let data: DataPayload?
    public let warnings: [Issue]
    public let errors: [Issue]

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case command
        case status
        case exitCode = "exit_code"
        case collectedAt = "collected_at"
        case build
        case samples
        case windowSeconds = "window_s"
        case data
        case warnings
        case errors
    }

    public var isSchemaValid: Bool {
        schemaVersion == 1
    }

    public var collectedDate: Date? {
        collectedAt.flatMap(DateParsing.parseISO8601)
    }
}

/// ISO 8601 / RFC 3339 parser supporting both UTC (`Z`) and local offset (`±HH:MM`)
/// with or without fractional seconds.
public enum DateParsing {
    public static func parseISO8601(_ string: String) -> Date? {
        let withFrac = ISO8601DateFormatter()
        withFrac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = withFrac.date(from: string) {
            return date
        }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        return plain.date(from: string)
    }
}
