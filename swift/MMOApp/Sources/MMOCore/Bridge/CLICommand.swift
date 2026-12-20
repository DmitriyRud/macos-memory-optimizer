import Foundation

/// Validation errors thrown before any `Process` is spawned.
public enum CLICommandError: Error, LocalizedError, Equatable, Sendable {
    case invalidDomain(String)
    case invalidLabel(String)
    case unregisteredServiceKey(ServiceKey)
    case invalidMeasureBounds(samples: Int, interval: Int)
    case logDirInsideRepository(String)
    case inputOutsideScratchDirectory(String)

    public var errorDescription: String? {
        switch self {
        case .invalidDomain(let d):
            return "Invalid launchd domain: \(d)"
        case .invalidLabel(let l):
            return "Invalid launchd label: \(l)"
        case .unregisteredServiceKey(let key):
            return "Service key \(key.domain) \(key.label) was not returned by CLI inventory"
        case .invalidMeasureBounds(let samples, let interval):
            return "Measure bounds out of preview range (samples=\(samples), interval=\(interval))"
        case .logDirInsideRepository(let path):
            return "Collect log directory must be outside repository: \(path)"
        case .inputOutsideScratchDirectory(let path):
            return "Admission input file must reside inside bridge scratch directory: \(path)"
        }
    }
}

/// Strictly closed allowlist of read-only `mmo` CLI subcommands.
///
/// Write modes and privileged read flags are unrepresentable by construction.
public enum CLICommand: Sendable, Equatable {
    case profile
    case memory
    case processes
    case services(domain: String? = nil)
    case explain(ServiceKey)
    case measurePreview(samples: Int = 2, intervalSeconds: Int = 10)
    case admission(inputFile: URL)
    case planDryRun
    case collect(logDir: URL, count: Int = 1, intervalSeconds: Int = 1, keepDays: Int = 1)

    public static let allowedSubcommandNames: Set<String> = [
        "profile", "memory", "processes", "services", "explain",
        "measure", "admission", "plan", "collect",
    ]

    public var subcommandName: String {
        switch self {
        case .profile: return "profile"
        case .memory: return "memory"
        case .processes: return "processes"
        case .services: return "services"
        case .explain: return "explain"
        case .measurePreview: return "measure"
        case .admission: return "admission"
        case .planDryRun: return "plan"
        case .collect: return "collect"
        }
    }

    /// Validates a launchd domain string (`system` or `gui/<uid>`).
    public static func isValidDomain(_ domain: String) -> Bool {
        if domain == "system" { return true }
        let pattern = #"^gui/[0-9]{1,10}$"#
        return domain.range(of: pattern, options: .regularExpression) != nil
    }

    /// Validates a launchd label (no leading `-`, safe identifier characters only).
    public static func isValidLabel(_ label: String) -> Bool {
        guard !label.isEmpty, !label.hasPrefix("-") else { return false }
        let pattern = #"^[A-Za-z0-9][A-Za-z0-9._@\-]{0,254}$"#
        return label.range(of: pattern, options: .regularExpression) != nil
    }

    /// Builds the exact `argv` array passed to `python3` (no shell interpolation).
    public func buildArguments(repoRoot: URL, scratchDirectory: URL) throws -> [String] {
        var tail: [String]
        switch self {
        case .profile:
            tail = ["profile"]
        case .memory:
            tail = ["memory"]
        case .processes:
            tail = ["processes"]
        case .services(let domain):
            if let domain {
                guard Self.isValidDomain(domain) else {
                    throw CLICommandError.invalidDomain(domain)
                }
                tail = ["services", "--domain", domain]
            } else {
                tail = ["services"]
            }
        case .explain(let key):
            guard Self.isValidDomain(key.domain) else {
                throw CLICommandError.invalidDomain(key.domain)
            }
            guard Self.isValidLabel(key.label) else {
                throw CLICommandError.invalidLabel(key.label)
            }
            tail = ["explain", key.domain, key.label]
        case .measurePreview(let samples, let intervalSeconds):
            // Keep preview windows well within the 20 s CLI timeout.
            guard (1...6).contains(samples),
                  (1...10).contains(intervalSeconds),
                  (samples - 1) * intervalSeconds <= 12
            else {
                throw CLICommandError.invalidMeasureBounds(samples: samples, interval: intervalSeconds)
            }
            tail = ["measure", "--samples", String(samples), "--interval", String(intervalSeconds)]
        case .admission(let inputFile):
            let resolvedInput = inputFile.standardizedFileURL.resolvingSymlinksInPath().path
            let resolvedScratch = scratchDirectory.standardizedFileURL.resolvingSymlinksInPath().path
            guard resolvedInput.hasPrefix(resolvedScratch + "/") else {
                throw CLICommandError.inputOutsideScratchDirectory(resolvedInput)
            }
            tail = ["admission", "--input", resolvedInput]
        case .planDryRun:
            tail = ["plan", "--dry-run"]
        case .collect(let logDir, let count, let intervalSeconds, let keepDays):
            let resolvedLog = logDir.standardizedFileURL.resolvingSymlinksInPath().path
            let resolvedRepo = repoRoot.standardizedFileURL.resolvingSymlinksInPath().path
            if resolvedLog == resolvedRepo || resolvedLog.hasPrefix(resolvedRepo + "/") {
                throw CLICommandError.logDirInsideRepository(resolvedLog)
            }
            tail = [
                "collect",
                "--log-dir", resolvedLog,
                "--count", String(max(1, count)),
                "--interval", String(max(1, intervalSeconds)),
                "--keep-days", String(max(1, keepDays)),
            ]
        }

        precondition(Self.allowedSubcommandNames.contains(tail[0]), "Subcommand must be in allowlist")
        return ["-m", "mmo"] + tail + ["--json"]
    }
}
