import Foundation

/// Snapshot produced by passively reading daily `mmo-YYYYMMDD.jsonl` files.
public struct JSONLTailSnapshot: Sendable, Equatable {
    public let logDirectory: URL
    public let dailyFiles: [URL]
    public let samples: [HistorySample]
    public let latestRecord: JSONLHistoryRecord?
    public let totalParsedLines: Int
    public let skippedMalformedLines: Int

    public init(
        logDirectory: URL,
        dailyFiles: [URL],
        samples: [HistorySample],
        latestRecord: JSONLHistoryRecord?,
        totalParsedLines: Int,
        skippedMalformedLines: Int
    ) {
        self.logDirectory = logDirectory
        self.dailyFiles = dailyFiles
        self.samples = samples
        self.latestRecord = latestRecord
        self.totalParsedLines = totalParsedLines
        self.skippedMalformedLines = skippedMalformedLines
    }
}

/// Passive, strictly read-only reader and watcher for daily `mmo-YYYYMMDD.jsonl` logs.
///
/// Uses `DispatchSourceFileSystemObject` on the log directory plus a fallback timer so
/// newly rotated daily files or appended lines are observed without ever modifying files.
public final class JSONLTail: @unchecked Sendable {
    public static let defaultMaxAgeSeconds: TimeInterval = 2 * 60 * 60

    public let logDirectory: URL
    public let maxAgeSeconds: TimeInterval

    private let queue = DispatchQueue(label: "local.mmo.jsonltail", qos: .utility)
    private var dirFD: CInt = -1
    private var fileSystemSource: DispatchSourceFileSystemObject?
    private var pollTimer: DispatchSourceTimer?

    public init(
        logDirectory: URL? = nil,
        maxAgeSeconds: TimeInterval = JSONLTail.defaultMaxAgeSeconds
    ) {
        self.logDirectory = logDirectory ?? Self.defaultLogDirectory()
        self.maxAgeSeconds = maxAgeSeconds
    }

    deinit {
        stopWatching()
    }

    public static func defaultLogDirectory() -> URL {
        if let envDir = ProcessInfo.processInfo.environment["MMO_LOG_DIR"], !envDir.isEmpty {
            return URL(fileURLWithPath: (envDir as NSString).expandingTildeInPath).standardizedFileURL
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/mmo", isDirectory: true)
    }

    /// Lists all `mmo-YYYYMMDD.jsonl` files in `logDirectory`, sorted oldest to newest.
    public static func discoverDailyFiles(in directory: URL) -> [URL] {
        guard let entries = try? FileManager.default.contentsOfDirectory(
            at: directory,
            includingPropertiesForKeys: [.isRegularFileKey],
            options: [.skipsHiddenFiles]
        ) else {
            return []
        }
        let pattern = #"^mmo-[0-9]{8}\.jsonl$"#
        return entries
            .filter { url in
                url.lastPathComponent.range(of: pattern, options: .regularExpression) != nil
            }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    /// Reads recent daily files (newest 2 files to span midnight cleanly) and returns
    /// normalized `HistorySample` entries filtered to `maxAgeSeconds` and matching `bootTime`.
    public func readSnapshot(
        referenceDate: Date = Date(),
        currentBootTime: Int? = nil
    ) -> JSONLTailSnapshot {
        let allFiles = Self.discoverDailyFiles(in: logDirectory)
        let filesToRead = Array(allFiles.suffix(2))
        let decoder = JSONDecoder()

        var parsedRecords: [JSONLHistoryRecord] = []
        var malformedCount = 0

        for file in filesToRead {
            guard let data = try? Data(contentsOf: file, options: [.mappedIfSafe]) else {
                continue
            }
            // Split on LF (0x0A) to avoid decoding the entire multi-MB file as one String first.
            for lineSlice in data.split(separator: 0x0A, omittingEmptySubsequences: true) {
                let lineData = Data(lineSlice)
                do {
                    let record = try decoder.decode(JSONLHistoryRecord.self, from: lineData)
                    if record.schemaVersion == 1 {
                        parsedRecords.append(record)
                    } else {
                        malformedCount += 1
                    }
                } catch {
                    malformedCount += 1
                }
            }
        }

        let cutoff = referenceDate.addingTimeInterval(-maxAgeSeconds)
        let effectiveBoot = currentBootTime ?? parsedRecords.last?.bootTime

        var byTimestamp: [TimeInterval: HistorySample] = [:]
        for record in parsedRecords {
            guard let sample = HistorySample(memory: record.memory, fromJSONL: true) else {
                continue
            }
            if let effectiveBoot, let sampleBoot = sample.bootTime, sampleBoot != effectiveBoot {
                continue
            }
            guard sample.timestamp >= cutoff else {
                continue
            }
            byTimestamp[sample.timestamp.timeIntervalSince1970] = sample
        }

        let sortedSamples = byTimestamp.values.sorted { $0.timestamp < $1.timestamp }

        return JSONLTailSnapshot(
            logDirectory: logDirectory,
            dailyFiles: allFiles,
            samples: sortedSamples,
            latestRecord: parsedRecords.last,
            totalParsedLines: parsedRecords.count,
            skippedMalformedLines: malformedCount
        )
    }

    /// Starts passive directory observation via `DispatchSourceFileSystemObject` plus a periodic timer.
    public func startWatching(
        pollIntervalSeconds: TimeInterval = 15,
        onUpdate: @escaping @Sendable (JSONLTailSnapshot) -> Void
    ) {
        queue.async { [weak self] in
            guard let self else { return }
            self.stopWatchingLocked()

            // Deliver initial snapshot immediately.
            onUpdate(self.readSnapshot())

            // Attach FSEvent-level dispatch source if directory exists.
            let fd = open(self.logDirectory.path, O_EVTONLY)
            if fd >= 0 {
                self.dirFD = fd
                let source = DispatchSource.makeFileSystemObjectSource(
                    fileDescriptor: fd,
                    eventMask: [.write, .extend, .rename, .attrib],
                    queue: self.queue
                )
                source.setEventHandler { [weak self] in
                    guard let self else { return }
                    onUpdate(self.readSnapshot())
                }
                source.setCancelHandler {
                    close(fd)
                }
                source.resume()
                self.fileSystemSource = source
            }

            // Fallback timer handles newly created directories and file appends cleanly.
            let timer = DispatchSource.makeTimerSource(queue: self.queue)
            timer.schedule(
                deadline: .now() + pollIntervalSeconds,
                repeating: pollIntervalSeconds,
                leeway: .seconds(2)
            )
            timer.setEventHandler { [weak self] in
                guard let self else { return }
                onUpdate(self.readSnapshot())
            }
            timer.resume()
            self.pollTimer = timer
        }
    }

    public func stopWatching() {
        queue.sync {
            self.stopWatchingLocked()
        }
    }

    private func stopWatchingLocked() {
        pollTimer?.cancel()
        pollTimer = nil
        if let source = fileSystemSource {
            source.cancel()
            fileSystemSource = nil
            dirFD = -1
        } else if dirFD >= 0 {
            close(dirFD)
            dirFD = -1
        }
    }
}
