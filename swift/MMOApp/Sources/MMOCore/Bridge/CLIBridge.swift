import Foundation

/// Outcome of a single direct `Process` invocation of `mmo ... --json`.
public struct CLIProcessResult: Sendable, Equatable {
    public let subcommand: String
    public let exitCode: Int?
    public let timedOut: Bool
    public let stdout: Data
    public let stderr: String
    public let elapsedSeconds: TimeInterval

    public var isOK: Bool {
        !timedOut && exitCode == 0
    }
}

public enum CLIBridgeError: Error, LocalizedError, Sendable {
    case pythonNotFound
    case cliNotFound(String)
    case previewWithoutToken
    case timeout(subcommand: String, seconds: TimeInterval)
    case spawnFailed(String)
    case decodingFailed(subcommand: String, exitCode: Int?, detail: String)
    /// The process ended with another code than its JSON names: the answer cannot be trusted.
    case exitCodeMismatch(subcommand: String, process: Int?, json: Int)

    public var errorDescription: String? {
        switch self {
        case .pythonNotFound:
            return "Python 3.11+ interpreter not found (set MMO_PYTHON)"
        case .cliNotFound(let reason):
            return "mmo CLI not found: \(reason)"
        case .previewWithoutToken:
            return "The plan preview has no confirmation token, nothing can be applied"
        case .timeout(let sub, let secs):
            return "mmo \(sub) timed out after \(Int(secs)) s"
        case .spawnFailed(let msg):
            return "Failed to launch mmo: \(msg)"
        case .decodingFailed(let sub, let code, let detail):
            let codeStr = code.map { " (exit \($0))" } ?? ""
            return "Failed to decode mmo \(sub)\(codeStr): \(detail)"
        case .exitCodeMismatch(let sub, let process, let json):
            let code = process.map(String.init) ?? "none"
            return "mmo \(sub) ended with exit code \(code), but its JSON says \(json); the answer is not used"
        }
    }
}

/// Decoded result preserving both the JSON v1 envelope (even on exit 3/4) and process metadata.
/// `CLIBridge` returns it only when the code of the process equals `exit_code` of the envelope.
public struct CLIDecodedResult<T: Codable & Sendable & Equatable>: Sendable, Equatable {
    public let envelope: Envelope<T>
    public let raw: CLIProcessResult

    public var exitCode: Int { envelope.exitCode }
    public var data: T? { envelope.data }
}

/// Bridge that invokes `mmo <allowlisted_subcommand> --json` via `Foundation.Process`
/// (no shell) with a strict timeout: 20 s, longer only for the full M2 window and for apply.
///
/// Everything it runs is read-only except `applyPlan`, which needs the preview the user confirmed.
public actor CLIBridge {
    public static let defaultTimeoutSeconds: TimeInterval = 20.0
    public static let maxStderrCharacters = 4000
    /// The journal the CLI writes before every change; `mmo rollback` reads it.
    public static let defaultChangeJournal = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Logs/mmo/changes.jsonl")

    /// Fixed location for tests; nil means "look it up for every call" (Settings may change).
    private let fixedLocation: CLILocation?
    public let pythonExecutable: URL
    public let changeJournal: URL
    public let timeoutSeconds: TimeInterval
    public let scratchDirectory: URL

    /// Set of `(domain, label)` pairs previously observed in CLI `services` or `plan` output.
    /// `explain` only runs for keys present in this set so user input never reaches `argv`.
    private var observedServiceKeys: Set<ServiceKey> = []
    private var lastMeasureWrittenAt: Date?
    private let decoder = JSONDecoder()

    public init(
        location: CLILocation? = nil,
        pythonExecutable: URL? = nil,
        changeJournal: URL = CLIBridge.defaultChangeJournal,
        timeoutSeconds: TimeInterval = CLIBridge.defaultTimeoutSeconds,
        scratchDirectory: URL? = nil
    ) {
        self.fixedLocation = location
        self.changeJournal = changeJournal
        self.pythonExecutable = pythonExecutable ?? Self.discoverPython()
        self.timeoutSeconds = timeoutSeconds
        if let scratchDirectory {
            self.scratchDirectory = scratchDirectory
        } else {
            let dir = FileManager.default.temporaryDirectory
                .appendingPathComponent("mmo-swift-\(ProcessInfo.processInfo.processIdentifier)", isDirectory: true)
            try? FileManager.default.createDirectory(
                at: dir,
                withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700]
            )
            self.scratchDirectory = dir
        }
    }

    // MARK: - Discovery Helpers

    public static func discoverPython() -> URL {
        if let envPy = ProcessInfo.processInfo.environment["MMO_PYTHON"], !envPy.isEmpty {
            return URL(fileURLWithPath: (envPy as NSString).expandingTildeInPath)
        }
        let preferred = [
            "/opt/homebrew/bin/python3",
            "/opt/homebrew/bin/python3.13",
            "/opt/homebrew/bin/python3.12",
            "/opt/homebrew/bin/python3.11",
            "/usr/local/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
            "/usr/bin/python3",
        ]
        for path in preferred where FileManager.default.isExecutableFile(atPath: path) {
            return URL(fileURLWithPath: path)
        }
        return URL(fileURLWithPath: "/usr/bin/python3")
    }

    // MARK: - Service Key Registration

    /// Registers `(domain, label)` pairs obtained from CLI `services` or `plan` output.
    public func registerObservedKeys(_ keys: [ServiceKey]) {
        for key in keys where CLICommand.isValidDomain(key.domain) && CLICommand.isValidLabel(key.label) {
            observedServiceKeys.insert(key)
        }
    }

    public func isObservedKey(_ key: ServiceKey) -> Bool {
        observedServiceKeys.contains(key)
    }

    // MARK: - Typed Subcommand Invocations

    public func fetchProfile() async throws -> CLIDecodedResult<ProfileData> {
        try await runAndDecode(.profile, as: ProfileData.self)
    }

    public func fetchMemory() async throws -> CLIDecodedResult<MemoryData> {
        try await runAndDecode(.memory, as: MemoryData.self)
    }

    public func fetchProcesses() async throws -> CLIDecodedResult<ProcessesData> {
        try await runAndDecode(.processes, as: ProcessesData.self)
    }

    public func fetchServices(domain: String? = nil) async throws -> CLIDecodedResult<ServicesData> {
        let result = try await runAndDecode(.services(domain: domain), as: ServicesData.self)
        if let items = result.data?.items {
            registerObservedKeys(items.map { ServiceKey(domain: $0.domain, label: $0.label) })
        }
        return result
    }

    /// Preview of the plan. `keep` holds labels returned by an earlier preview.
    public func fetchPlanPreview(keep: [String] = []) async throws -> CLIDecodedResult<PlanData> {
        let result = try await runAndDecode(.planPreview(keep: keep), as: PlanData.self)
        if let plan = result.data {
            var keys = plan.items.map { ServiceKey(domain: $0.domain, label: $0.label) }
            keys.append(contentsOf: plan.excluded.compactMap { ex in
                guard let d = ex.domain, let l = ex.label else { return nil }
                return ServiceKey(domain: d, label: l)
            })
            registerObservedKeys(keys)
        }
        return result
    }

    /// Applies exactly the preview the user confirmed. The CLI takes a second inventory and
    /// refuses when the state, the items or the kept labels differ from the preview.
    public func applyPlan(
        _ preview: CLIDecodedResult<PlanData>
    ) async throws -> CLIDecodedResult<PlanChangeData> {
        guard let plan = preview.data, let confirmation = plan.confirmation else {
            throw CLIBridgeError.previewWithoutToken
        }
        return try await runAndDecode(
            .planApply(token: confirmation.token, keep: plan.keep, journal: changeJournal),
            as: PlanChangeData.self
        )
    }

    public func fetchEstimate(
        model: String, contextTokens: Int? = nil
    ) async throws -> CLIDecodedResult<EstimateData> {
        try await runAndDecode(.estimate(model: model, contextTokens: contextTokens), as: EstimateData.self)
    }

    /// Collects the full M2 window (about 10 minutes) and judges it with `mmo admission` and
    /// `mmo admit`; the second answer also says what to free after DEFER or DENY.
    public func runFullWindow(
        model: String? = nil, contextTokens: Int? = nil
    ) async throws -> FullWindowResult {
        // Validate model/context upfront so invalid input fails immediately instead of after 10 min.
        try CLICommand.validateModelArguments(model: model, contextTokens: contextTokens)
        let window = try await saveMeasure(.measureFull, name: "measure-full")
        return FullWindowResult(
            admission: try await runAndDecode(.admission(inputFile: window), as: AdmissionData.self),
            admit: try await runAndDecode(
                .admit(model: model, contextTokens: contextTokens, inputFile: window), as: AdmitData.self)
        )
    }

    /// Runs a `measure` command and keeps its JSON in the scratch directory (0600).
    private func saveMeasure(_ command: CLICommand, name: String) async throws -> URL {
        let raw = try await execute(command)
        if raw.timedOut {
            throw CLIBridgeError.timeout(subcommand: "measure", seconds: timeout(for: command))
        }
        // Validate JSON and the exit code before saving.
        _ = try decode(raw, of: command, as: MeasureData.self)
        try FileManager.default.createDirectory(
            at: scratchDirectory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        let target = scratchDirectory.appendingPathComponent("\(name).json")
        let tmpFile = scratchDirectory.appendingPathComponent("\(name).tmp")
        try raw.stdout.write(to: tmpFile, options: [.atomic])
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: tmpFile.path)
        if FileManager.default.fileExists(atPath: target.path) {
            try FileManager.default.removeItem(at: target)
        }
        try FileManager.default.moveItem(at: tmpFile, to: target)
        return target
    }

    /// Runs `mmo explain <domain> <label> --json` ONLY for keys previously returned by CLI output.
    public func fetchExplain(for key: ServiceKey) async throws -> CLIDecodedResult<ExplainData> {
        guard observedServiceKeys.contains(key) else {
            throw CLICommandError.unregisteredServiceKey(key)
        }
        return try await runAndDecode(.explain(key), as: ExplainData.self)
    }

    /// Runs a short preview `measure` (2 x 10 s, fits within the 20 s timeout) and evaluates it with `admission --input`.
    public func fetchAdmissionPreview(
        samples: Int = 2,
        intervalSeconds: Int = 10,
        reuseSeconds: TimeInterval = 60
    ) async throws -> CLIDecodedResult<AdmissionData> {
        let measureFile = scratchDirectory.appendingPathComponent("measure.json")
        let needsFresh: Bool
        if let writtenAt = lastMeasureWrittenAt,
           Date().timeIntervalSince(writtenAt) < reuseSeconds,
           FileManager.default.fileExists(atPath: measureFile.path) {
            needsFresh = false
        } else {
            needsFresh = true
        }

        if needsFresh {
            let command = CLICommand.measurePreview(samples: samples, intervalSeconds: intervalSeconds)
            _ = try await saveMeasure(command, name: "measure")
            lastMeasureWrittenAt = Date()
        }

        return try await runAndDecode(.admission(inputFile: measureFile), as: AdmissionData.self)
    }

    public func runCollectProbe(logDir: URL, count: Int = 1, intervalSeconds: Int = 1, keepDays: Int = 1) async throws -> CLIDecodedResult<CollectData> {
        try await runAndDecode(
            .collect(logDir: logDir, count: count, intervalSeconds: intervalSeconds, keepDays: keepDays),
            as: CollectData.self
        )
    }

    // MARK: - Core Process Execution (No Shell, Hard Timeout)

    private func timeout(for command: CLICommand) -> TimeInterval {
        max(timeoutSeconds, command.minimumTimeoutSeconds)
    }

    public func runAndDecode<T: Codable & Sendable & Equatable>(
        _ command: CLICommand,
        as type: T.Type
    ) async throws -> CLIDecodedResult<T> {
        let raw = try await execute(command)
        if raw.timedOut {
            throw CLIBridgeError.timeout(subcommand: command.subcommandName, seconds: timeout(for: command))
        }
        return try decode(raw, of: command, as: type)
    }

    /// The envelope of a finished run. A code that differs from the JSON is an error, as in the
    /// reference consumer (`mmo.consumer`): the text may belong to a run that crashed later.
    private func decode<T: Codable & Sendable & Equatable>(
        _ raw: CLIProcessResult, of command: CLICommand, as type: T.Type
    ) throws -> CLIDecodedResult<T> {
        let envelope: Envelope<T>
        do {
            envelope = try decoder.decode(Envelope<T>.self, from: raw.stdout)
        } catch {
            let detail = raw.stderr.isEmpty ? error.localizedDescription : "\(error.localizedDescription); stderr: \(raw.stderr)"
            throw CLIBridgeError.decodingFailed(
                subcommand: command.subcommandName,
                exitCode: raw.exitCode,
                detail: detail
            )
        }
        guard raw.exitCode == envelope.exitCode else {
            throw CLIBridgeError.exitCodeMismatch(
                subcommand: command.subcommandName, process: raw.exitCode, json: envelope.exitCode)
        }
        return CLIDecodedResult(envelope: envelope, raw: raw)
    }

    public func execute(_ command: CLICommand) async throws -> CLIProcessResult {
        let location = try fixedLocation ?? CLILocator.resolve()
        let args = location.argumentPrefix
            + (try command.buildArguments(codeRoot: location.codeRoot, scratchDirectory: scratchDirectory))
        let program: URL
        let pythonPath: URL?
        switch location {
        case .executable(let url):
            (program, pythonPath) = (url, nil)
        case .package(let folder):
            guard FileManager.default.isExecutableFile(atPath: pythonExecutable.path) else {
                throw CLIBridgeError.pythonNotFound
            }
            (program, pythonPath) = (pythonExecutable, folder)
        }

        return try await Self.spawnProcess(
            executableURL: program,
            arguments: args,
            // `python3 -m` puts the working directory on the import path, so it is the CLI folder.
            currentDirectoryURL: location.codeRoot,
            pythonPath: pythonPath,
            timeoutSeconds: timeout(for: command),
            subcommand: command.subcommandName
        )
    }

    /// Low-level `Foundation.Process` runner (no shell, non-blocking pipe draining, hard timeout).
    public nonisolated static func spawnProcess(
        executableURL: URL,
        arguments: [String],
        currentDirectoryURL: URL,
        pythonPath: URL? = nil,
        timeoutSeconds: TimeInterval,
        subcommand: String
    ) async throws -> CLIProcessResult {
        try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                let started = Date()
                let process = Process()
                process.executableURL = executableURL
                process.arguments = arguments
                process.currentDirectoryURL = currentDirectoryURL
                process.standardInput = FileHandle.nullDevice

                var env: [String: String] = [
                    "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                    "HOME": FileManager.default.homeDirectoryForCurrentUser.path,
                    "USER": NSUserName(),
                    "LANG": "en_US.UTF-8",
                    "PYTHONDONTWRITEBYTECODE": "1",
                ]
                if let customPath = ProcessInfo.processInfo.environment["PATH"], !customPath.isEmpty {
                    env["PATH"] = customPath
                }
                if let pythonPath {
                    env["PYTHONPATH"] = pythonPath.path
                }
                process.environment = env

                let stdoutPipe = Pipe()
                let stderrPipe = Pipe()
                process.standardOutput = stdoutPipe
                process.standardError = stderrPipe

                do {
                    try process.run()
                } catch {
                    continuation.resume(throwing: CLIBridgeError.spawnFailed(error.localizedDescription))
                    return
                }

                // Drain stdout and stderr concurrently to avoid pipe buffer deadlocks.
                let group = DispatchGroup()
                final class DataBox: @unchecked Sendable {
                    var data = Data()
                }
                let outBox = DataBox()
                let errBox = DataBox()

                group.enter()
                DispatchQueue.global(qos: .utility).async {
                    outBox.data = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
                    group.leave()
                }

                group.enter()
                DispatchQueue.global(qos: .utility).async {
                    errBox.data = stderrPipe.fileHandleForReading.readDataToEndOfFile()
                    group.leave()
                }

                // Enforce timeout via a dedicated work item that terminates the child process.
                final class FlagBox: @unchecked Sendable {
                    private let lock = NSLock()
                    private var value = false
                    func setTrue() {
                        lock.lock()
                        value = true
                        lock.unlock()
                    }
                    func get() -> Bool {
                        lock.lock()
                        defer { lock.unlock() }
                        return value
                    }
                }
                let timedOutFlag = FlagBox()
                let timeoutWorkItem = DispatchWorkItem {
                    if process.isRunning {
                        timedOutFlag.setTrue()
                        process.terminate()
                        // Escalate to SIGKILL if still alive after 500 ms.
                        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 0.5) {
                            if process.isRunning {
                                kill(process.processIdentifier, SIGKILL)
                            }
                        }
                    }
                }
                DispatchQueue.global(qos: .utility).asyncAfter(
                    deadline: .now() + timeoutSeconds,
                    execute: timeoutWorkItem
                )

                process.waitUntilExit()
                timeoutWorkItem.cancel()
                group.wait()

                let elapsed = Date().timeIntervalSince(started)
                let timedOut = timedOutFlag.get()
                // `terminationStatus` of a killed process is the signal number, and 2, 3, 4 and 5
                // are also codes of the CLI. Shells report 128 + signal; so does this runner.
                let killed = process.terminationReason == .uncaughtSignal
                let status = Int(process.terminationStatus) + (killed ? 128 : 0)
                let rawErr = String(data: errBox.data, encoding: .utf8) ?? ""
                let trimmedErr = rawErr.count > maxStderrCharacters
                    ? String(rawErr.suffix(maxStderrCharacters))
                    : rawErr

                continuation.resume(returning: CLIProcessResult(
                    subcommand: subcommand,
                    exitCode: timedOut ? nil : status,
                    timedOut: timedOut,
                    stdout: timedOut ? Data() : outBox.data,
                    stderr: timedOut ? "timeout after \(Int(timeoutSeconds)) s" : trimmedErr,
                    elapsedSeconds: elapsed
                ))
            }
        }
    }

    public func cleanupScratch() {
        try? FileManager.default.removeItem(at: scratchDirectory)
    }
}
