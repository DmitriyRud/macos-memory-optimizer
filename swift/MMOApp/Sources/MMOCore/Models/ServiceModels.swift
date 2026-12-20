import Foundation

// MARK: - services --json & explain --json

/// `definition.keep_alive` in JSON v1 can be a Bool, an array of condition key names, or null.
public enum KeepAliveValue: Codable, Sendable, Equatable {
    case bool(Bool)
    case conditions([String])

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let b = try? container.decode(Bool.self) {
            self = .bool(b)
            return
        }
        if let arr = try? container.decode([String].self) {
            self = .conditions(arr)
            return
        }
        throw DecodingError.typeMismatch(
            KeepAliveValue.self,
            DecodingError.Context(codingPath: decoder.codingPath, debugDescription: "Expected Bool or [String] for keep_alive")
        )
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .bool(let b):
            try container.encode(b)
        case .conditions(let arr):
            try container.encode(arr)
        }
    }

    public var displayString: String {
        switch self {
        case .bool(let b):
            return b ? "true" : "false"
        case .conditions(let arr):
            return arr.isEmpty ? "[]" : arr.joined(separator: ", ")
        }
    }
}

public struct ServiceIdentity: Codable, Sendable, Equatable {
    public let domain: String
    public let label: String
    public let plistPath: String?
    public let executablePath: String?
    public let teamId: String?
    public let applePlatformBinary: Bool?

    enum CodingKeys: String, CodingKey {
        case domain
        case label
        case plistPath = "plist_path"
        case executablePath = "executable_path"
        case teamId = "team_id"
        case applePlatformBinary = "apple_platform_binary"
    }
}

public struct ServiceDefinition: Codable, Sendable, Equatable {
    public let status: String
    public let sources: [String]
    public let sourceClass: String?
    public let executablePath: String?
    public let disabledKey: Bool?
    public let keepAlive: KeepAliveValue?
    public let runAtLoad: Bool?
    public let machServices: [String]?
    public let launchEvents: [String]?
    public let associatedBundleIds: [String]?
    public let reason: String?

    enum CodingKeys: String, CodingKey {
        case status
        case sources
        case sourceClass = "source_class"
        case executablePath = "executable_path"
        case disabledKey = "disabled_key"
        case keepAlive = "keep_alive"
        case runAtLoad = "run_at_load"
        case machServices = "mach_services"
        case launchEvents = "launch_events"
        case associatedBundleIds = "associated_bundle_ids"
        case reason
    }
}

public struct ServiceRunning: Codable, Sendable, Equatable {
    public let state: String
    public let pid: Int?
    public let start: String?
    public let note: String?
}

public struct ServiceProtection: Codable, Sendable, Equatable {
    public let protectionClass: String
    public let reasons: [String]

    enum CodingKeys: String, CodingKey {
        case protectionClass = "class"
        case reasons
    }
}

public struct ServiceRecord: Codable, Sendable, Equatable, Identifiable {
    public let domain: String
    public let label: String
    public let identity: ServiceIdentity
    public let applePlatformBinaryBasis: String
    public let definition: ServiceDefinition
    public let override: String
    public let effectivePolicy: String
    public let loaded: Bool?
    public let running: ServiceRunning
    public let triggers: [String]
    public let restart: String?
    public let protection: ServiceProtection
    public let footprint: Metric<Int>

    public var id: String { "\(domain)::\(label)" }

    enum CodingKeys: String, CodingKey {
        case domain
        case label
        case identity
        case applePlatformBinaryBasis = "apple_platform_binary_basis"
        case definition
        case override
        case effectivePolicy = "effective_policy"
        case loaded
        case running
        case triggers
        case restart
        case protection
        case footprint
    }
}

public struct ServicesData: Codable, Sendable, Equatable {
    public let items: [ServiceRecord]
    public let graphComplete: Bool
    public let protectionCounts: [String: Int]
    public let limitations: [String]

    enum CodingKeys: String, CodingKey {
        case items
        case graphComplete = "graph_complete"
        case protectionCounts = "protection_counts"
        case limitations
    }
}

public struct ExplainData: Codable, Sendable, Equatable {
    public let service: ServiceRecord?
    public let evidence: [String]
    public let limitations: [String]
    public let graphComplete: Bool

    enum CodingKeys: String, CodingKey {
        case service
        case evidence
        case limitations
        case graphComplete = "graph_complete"
    }
}

/// Validated `(domain, label)` pair originating exclusively from CLI `services` or `plan` output.
public struct ServiceKey: Hashable, Sendable, Codable {
    public let domain: String
    public let label: String

    public init(domain: String, label: String) {
        self.domain = domain
        self.label = label
    }
}
