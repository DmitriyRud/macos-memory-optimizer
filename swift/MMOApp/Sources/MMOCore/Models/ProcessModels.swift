import Foundation

// MARK: - processes --json

/// Individual process row. RSS is kept only as a secondary diagnostic field and is NEVER summed.
public struct ProcessItem: Codable, Sendable, Equatable, Identifiable {
    public let pid: Int
    public let start: String
    public let footprint: Metric<Int>
    public let rss: Metric<Int>
    public let isSelf: Bool

    public var id: Int { pid }

    enum CodingKeys: String, CodingKey {
        case pid
        case start
        case footprint
        case rss
        case isSelf = "self"
    }

    /// Physical footprint in bytes if measured; nil when UNKNOWN (never substituted with 0).
    public var footprintBytes: Int? {
        footprint.resolvedValue
    }

    /// Secondary RSS value in bytes (for display/sorting unknown rows only; never summed).
    public var rssBytes: Int? {
        rss.resolvedValue
    }
}

public struct ProcessCoverage: Codable, Sendable, Equatable {
    public let processes: Int
    public let footprintAvailable: Int
    public let percent: Metric<Double>

    enum CodingKeys: String, CodingKey {
        case processes
        case footprintAvailable = "footprint_available"
        case percent
    }
}

public struct ProcessesData: Codable, Sendable, Equatable {
    public let items: [ProcessItem]
    public let coverage: ProcessCoverage
    public let selfPid: Int
    public let observerFootprint: Metric<Int>
    public let notes: [String]

    enum CodingKeys: String, CodingKey {
        case items
        case coverage
        case selfPid = "self_pid"
        case observerFootprint = "observer_footprint"
        case notes
    }
}
