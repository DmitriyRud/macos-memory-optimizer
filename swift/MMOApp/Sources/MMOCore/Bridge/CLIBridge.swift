import Foundation

/// Outcome of a single direct `Process` invocation of `python3 -m mmo ... --json`.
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
    case repositoryNotFound(URL)
    case timeout(subcommand: String, seconds: TimeInterval)
    case spawnFailed(String)
    case decodingFailed(subcommand: String, exitCode: Int?, detail: String)

    public var errorDescription: String? {
        switch self {
        case .pythonNotFound:
            return "Python 3.11+ interpreter not found (set MMO_PYTHON)"
        case .repositoryNotFound(let url):
            return "mmo repository not found at \(url.path) (set MMO_REPO)"
        case .timeout(let sub, let secs):
            return "mmo \(sub) timed out after \(Int(secs)) s"
        case .spawnFailed(let msg):
            return "Failed to launch python3: \(msg)"
        case .decodingFailed(let sub, let code, let detail):
            let codeStr = code.map { " (exit \($0))" } ?? ""
            return "Failed to decode mmo \(sub)\(codeStr): \(detail)"
        }
    }
}

/// Decoded result preserving both the JSON v1 envelope (even on exit 3/4) and process metadata.
public struct CLIDecodedResult<T: Codable & Sendable & Equatable>: Sendable, Equatable {
    public let envelope: Envelope<T>
    public let raw: CLIProcessResult

    public var exitCode: Int { envelope.exitCode }
    public var data: T? { envelope.data }
}

/// Read-only bridge that invokes `python3 -m mmo <allowlisted_subcommand> --json`
/// via `Foundation.Process` (no shell) with a strict 20 s timeout.
public actor CLIBridge {
    public static let defaultTimeoutSeconds: TimeInterval = 20.0
    public static let maxStderrCharacters = 4000

    public let repoRoot: URL
    public let pythonExecutable: URL
    public let timeoutSeconds: TimeInterval
    public let scratchDirectory: URL

    /// Set of `(domain, label)` pairs previously observed in CLI `services` or `plan` output.
    /// `explain` only runs for keys present in this set so user input never reaches `argv`.
    private var observedServiceKeys: Set<ServiceKey> = []
    private var lastMeasureWrittenAt: Date?
    private let decoder = JSONDecoder()

    public init(
        repoRoot: URL? = nil,
        pythonExecutable: URL? = nil,
        timeoutSeconds: TimeInterval = CLIBridge.defaultTimeoutSeconds,
        scratchDirectory: URL? = nil
    ) {
        self.repoRoot = repoRoot ?? Self.discoverRepoRoot()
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

    public nonisolated var repoExists: Bool {
        FileManager.default.fileExists(
            atPath: repoRoot.appendingPathComponent("src/mmo/__main__.py").path
        )
    }

    // MARK: - Discovery Helpers

    public static func discoverRepoRoot() -> URL {
        if let envRepo = ProcessInfo.processInfo.environment["MMO_REPO"], !envRepo.isEmpty {
            return URL(fileURLWithPath: (envRepo as NSString).expandingTildeInPath).standardizedFileURL
        }

        // Walk upward from current directory and executable directory looking for `src/mmo/__main__.py`.
        let candidates = [
            URL(fileURLWithPath: FileManager.default.currentDirectoryPath),
            Bundle.main.executableURL?.deletingLastPathComponent(),
        ].compactMap { $0 }

        for start in candidates {
            var current = start.standardizedFileURL
            for _ in 0..<8 {
                let marker = current.appendingPathComponent("src/mmo/__main__.py")
                if FileManager.default.fileExists(atPath: marker.path) {
                    return current
                }
                let parent = current.deletingLastPathComponent()
                if parent.path == current.path { break }
                current = parent
            }
        }

        // Fallback default workspace path.
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("PROJECTS/macos-memory-optimizer", isDirectory: true)
    }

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

    public func fetchPlanDryRun() async throws -> CLIDecodedResult<PlanData> {
        let result = try await runAndDecode(.planDryRun, as: PlanData.self)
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
            let measureRaw = try await execute(.measurePreview(samples: samples, intervalSeconds: intervalSeconds))
            // Validate JSON before saving.
            _ = try decoder.decode(Envelope<MeasureData>.self, from: measureRaw.stdout)
            try FileManager.default.createDirectory(
                at: scratchDirectory,
                withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700]
            )
            let tmpFile = scratchDirectory.appendingPathComponent("measure.tmp")
            try measureRaw.stdout.write(to: tmpFile, options: [.atomic])
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: tmpFile.path)
            if FileManager.default.fileExists(atPath: measureFile.path) {
                try FileManager.default.removeItem(at: measureFile)
            }
            try FileManager.default.moveItem(at: tmpFile, to: measureFile)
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

    // MARK: - Core Process Execution (No Shell, 20 s Timeout)

    public func runAndDecode<T: Codable & Sendable & Equatable>(
        _ command: CLICommand,
        as type: T.Type
    ) async throws -> CLIDecodedResult<T> {
        let raw = try await execute(command)
        if raw.timedOut {
            throw CLIBridgeError.timeout(subcommand: command.subcommandName, seconds: timeoutSeconds)
        }
        do {
            let envelope = try decoder.decode(Envelope<T>.self, from: raw.stdout)
            return CLIDecodedResult(envelope: envelope, raw: raw)
        } catch {
            let detail = raw.stderr.isEmpty ? error.localizedDescription : "\(error.localizedDescription); stderr: \(raw.stderr)"
            throw CLIBridgeError.decodingFailed(
                subcommand: command.subcommandName,
                exitCode: raw.exitCode,
                detail: detail
            )
        }
    }

    public func execute(_ command: CLICommand) async throws -> CLIProcessResult {
        guard repoExists else {
            throw CLIBridgeError.repositoryNotFound(repoRoot)
        }
        guard FileManager.default.isExecutableFile(atPath: pythonExecutable.path) else {
            throw CLIBridgeError.pythonNotFound
        }

        let args = try command.buildArguments(repoRoot: repoRoot, scratchDirectory: scratchDirectory)
        let executable = pythonExecutable
        let cwd = repoRoot
        let timeout = timeoutSeconds
        let sub = command.subcommandName

        return try await Self.spawnProcess(
            executableURL: executable,
            arguments: args,
            currentDirectoryURL: cwd,
            timeoutSeconds: timeout,
            subcommand: sub
        )
    }

    /// Low-level `Foundation.Process` runner (no shell, non-blocking pipe draining, hard timeout).
    public nonisolated static func spawnProcess(
        executableURL: URL,
        arguments: [String],
        currentDirectoryURL: URL,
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
                    "PYTHONPATH": currentDirectoryURL.appendingPathComponent("src").path,
                    "PYTHONDONTWRITEBYTECODE": "1",
                ]
                if let customPath = ProcessInfo.processInfo.environment["PATH"], !customPath.isEmpty {
                    env["PATH"] = customPath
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
                let rawErr = String(data: errBox.data, encoding: .utf8) ?? ""
                let trimmedErr = rawErr.count > maxStderrCharacters
                    ? String(rawErr.suffix(maxStderrCharacters))
                    : rawErr

                continuation.resume(returning: CLIProcessResult(
                    subcommand: subcommand,
                    exitCode: timedOut ? nil : Int(process.terminationStatus),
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
