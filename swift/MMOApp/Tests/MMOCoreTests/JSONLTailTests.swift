import Foundation
import MMOCore

enum JSONLTailTests {
    static let allTests: [(String, @Sendable () async throws -> Void)] = [
        ("JSONLTailTests.testReadSnapshotParsesValidLinesAndSkipsMalformed", testReadSnapshotParsesValidLinesAndSkipsMalformed),
        ("JSONLTailTests.testReadSnapshotFiltersOtherBootTime", testReadSnapshotFiltersOtherBootTime),
    ]

    static func testReadSnapshotParsesValidLinesAndSkipsMalformed() async throws {
        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("mmo-jsonltail-test-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }

        let fixtureURL = try unwrap(
            Bundle.module.url(forResource: "mmo-20261219.jsonl", withExtension: nil, subdirectory: "Fixtures")
        )
        let targetURL = tempDir.appendingPathComponent("mmo-20261219.jsonl")
        try FileManager.default.copyItem(at: fixtureURL, to: targetURL)
        try "ignored".write(to: tempDir.appendingPathComponent("launchd.log"), atomically: true, encoding: .utf8)

        let tail = JSONLTail(logDirectory: tempDir, maxAgeSeconds: 2 * 60 * 60)
        let refDate = try unwrap(DateParsing.parseISO8601("2026-12-19T22:11:00.000Z"))
        let snap = tail.readSnapshot(referenceDate: refDate, currentBootTime: 1797707503)

        try expectEqual(snap.dailyFiles.count, 1)
        try expectEqual(snap.totalParsedLines, 2)
        try expectEqual(snap.skippedMalformedLines, 1)
        try expectEqual(snap.samples.count, 2)
        try expectEqual(snap.samples[0].pressureLevel, 1)
        try expectEqual(snap.samples[0].memorystatusLevel, 80)
        try expect(!snap.samples[0].isF01Triggered)

        try expectEqual(snap.samples[1].pressureLevel, 2)
        try expectEqual(snap.samples[1].memorystatusLevel, 68)
        try expect(snap.samples[1].isF01Triggered)

        let rates = HistorySample.rateSeries(snap.samples, keyPath: \.pageouts)
        try expectNil(rates[0])
        let rate1 = try unwrap(rates[1])
        try expect(abs(rate1 - 1.0) < 0.01, "Expected pageouts rate ~1.0, got \(rate1)")

        try expectEqual(snap.latestRecord?.collectorSelf.pid, 773)
        try expectEqual(snap.latestRecord?.collectorSelf.footprintBytes, 19_251_656)
    }

    static func testReadSnapshotFiltersOtherBootTime() async throws {
        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("mmo-jsonltail-boot-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }

        let fixtureURL = try unwrap(
            Bundle.module.url(forResource: "mmo-20261219.jsonl", withExtension: nil, subdirectory: "Fixtures")
        )
        try FileManager.default.copyItem(at: fixtureURL, to: tempDir.appendingPathComponent("mmo-20261219.jsonl"))

        let tail = JSONLTail(logDirectory: tempDir, maxAgeSeconds: 2 * 60 * 60)
        let refDate = try unwrap(DateParsing.parseISO8601("2026-12-19T22:11:00.000Z"))
        let snap = tail.readSnapshot(referenceDate: refDate, currentBootTime: 9_999_999_999)
        try expect(snap.samples.isEmpty)
    }
}
