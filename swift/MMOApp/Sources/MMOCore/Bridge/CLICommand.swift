import Foundation

/// Validation errors thrown before any `Process` is spawned.
public enum CLICommandError: Error, LocalizedError, Equatable, Sendable {
    case invalidDomain(String)
    case invalidLabel(String)
    case unregisteredServiceKey(ServiceKey)
    case invalidMeasureBounds(samples: Int, interval: Int)
    case logDirInsideRepository(String)
    case inputOutsideScratchDirectory(String)
    case invalidModel(String)
    case invalidContext(Int)
    case invalidToken
    case journalNotAllowed(String)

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
        case .invalidModel(let model):
            return "Model must look like name:tag or user/name:tag: \(model)"
        case .invalidContext(let tokens):
            return "Context out of range: \(tokens)"
        case .invalidToken:
            return "Apply needs the token of a plan preview"
        case .journalNotAllowed(let path):
            return "Journal must be a .jsonl file outside the CLI folder: \(path)"
        }
    }
}

/// Strictly closed allowlist of `mmo` CLI subcommands.
///
/// All of them only read, except `planApply`: it turns off the background launch of the jobs of
/// a preview and cannot be built without the token of that preview. Privileged flags, rollback
/// and any other change are unrepresentable by construction.
public enum CLICommand: Sendable, Equatable {
    case profile
    case memory
    case processes
    case services(domain: String? = nil)
    case explain(ServiceKey)
    case measurePreview(samples: Int = 2, intervalSeconds: Int = 10)
    /// The full M2 window: 61 points, 10 s apart, about 10 minutes.
    case measureFull
    case admission(inputFile: URL)
    case estimate(model: String, contextTokens: Int? = nil)
    /// Judges a saved window; without a model only the conditions are judged.
    case admit(model: String? = nil, contextTokens: Int? = nil, inputFile: URL)
    case planPreview(keep: [String] = [])
    case planApply(token: String, keep: [String], journal: URL)
    case collect(logDir: URL, count: Int = 1, intervalSeconds: Int = 1, keepDays: Int = 1)

    public static let allowedSubcommandNames: Set<String> = [
        "profile", "memory", "processes", "services", "explain",
        "measure", "admission", "estimate", "admit", "plan", "collect",
    ]

    public var subcommandName: String {
        switch self {
        case .profile: return "profile"
        case .memory: return "memory"
        case .processes: return "processes"
        case .services: return "services"
        case .explain: return "explain"
        case .measurePreview, .measureFull: return "measure"
        case .admission: return "admission"
        case .estimate: return "estimate"
        case .admit: return "admit"
        case .planPreview, .planApply: return "plan"
        case .collect: return "collect"
        }
    }

    /// True for the only command that changes the state of macOS.
    public var changesSystem: Bool {
        if case .planApply = self { return true }
        return false
    }

    /// Longer than the default where the command itself takes long. `planApply` must not be cut
    /// off between two changes, so its limit is far above the usual run time.
    public var minimumTimeoutSeconds: TimeInterval {
        switch self {
        case .measureFull: return 720
        case .planApply: return 180
        default: return 0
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

    /// Same closed character set as in the CLI (`mmo.model_sources`), never a leading `-`.
    public static func isValidModel(_ model: String) -> Bool {
        let part = #"[A-Za-z0-9][A-Za-z0-9._\-]*"#
        let pattern = "^\(part)(/\(part)){0,2}(:[A-Za-z0-9._\\-]+)?$"
        return !model.contains("..") && model.count <= 255
            && model.range(of: pattern, options: .regularExpression) != nil
    }

    /// Format of a preview token (`mmo.plan`); whether it is right is decided by the CLI.
    public static func isValidToken(_ token: String) -> Bool {
        token.range(of: #"^[0-9a-f]{8,10}-[0-9a-f]{20}$"#, options: .regularExpression) != nil
    }

    private static func modelArguments(_ model: String?, _ contextTokens: Int?) throws -> [String] {
        guard let model else { return [] }
        guard isValidModel(model) else { throw CLICommandError.invalidModel(model) }
        guard let contextTokens else { return [model] }
        guard (1...100_000_000).contains(contextTokens) else {
            throw CLICommandError.invalidContext(contextTokens)
        }
        return [model, "--context", String(contextTokens)]
    }

    private static func keepArguments(_ labels: [String]) throws -> [String] {
        try labels.sorted().flatMap { label in
            guard isValidLabel(label) else { throw CLICommandError.invalidLabel(label) }
            return ["--keep", label]
        }
    }

    private static func inputPath(_ file: URL, in scratchDirectory: URL) throws -> String {
        let resolvedInput = file.standardizedFileURL.resolvingSymlinksInPath().path
        let resolvedScratch = scratchDirectory.standardizedFileURL.resolvingSymlinksInPath().path
        guard resolvedInput.hasPrefix(resolvedScratch + "/") else {
            throw CLICommandError.inputOutsideScratchDirectory(resolvedInput)
        }
        return resolvedInput
    }

    private static func isInside(_ path: String, _ folder: URL) -> Bool {
        let resolved = folder.standardizedFileURL.resolvingSymlinksInPath().path
        return path == resolved || path.hasPrefix(resolved + "/")
    }

    /// Builds the exact arguments after the program (no shell interpolation).
    /// `codeRoot` is the folder of the CLI itself: nothing may be written there.
    public func buildArguments(codeRoot: URL, scratchDirectory: URL) throws -> [String] {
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
        case .measureFull:
            tail = ["measure", "--samples", "61", "--interval", "10"]
        case .admission(let inputFile):
            tail = ["admission", "--input", try Self.inputPath(inputFile, in: scratchDirectory)]
        case .estimate(let model, let contextTokens):
            tail = ["estimate"] + (try Self.modelArguments(model, contextTokens))
        case .admit(let model, let contextTokens, let inputFile):
            tail = ["admit"] + (try Self.modelArguments(model, contextTokens))
                + ["--input", try Self.inputPath(inputFile, in: scratchDirectory)]
        case .planPreview(let keep):
            tail = ["plan", "--dry-run"] + (try Self.keepArguments(keep))
        case .planApply(let token, let keep, let journal):
            guard Self.isValidToken(token) else { throw CLICommandError.invalidToken }
            let path = journal.standardizedFileURL.resolvingSymlinksInPath().path
            guard journal.isFileURL, path.hasSuffix(".jsonl"), !Self.isInside(path, codeRoot) else {
                throw CLICommandError.journalNotAllowed(path)
            }
            tail = ["plan", "--apply", "--yes", "--token", token, "--journal", path]
                + (try Self.keepArguments(keep))
        case .collect(let logDir, let count, let intervalSeconds, let keepDays):
            let resolvedLog = logDir.standardizedFileURL.resolvingSymlinksInPath().path
            if Self.isInside(resolvedLog, codeRoot) {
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
        return tail + ["--json"]
    }
}
