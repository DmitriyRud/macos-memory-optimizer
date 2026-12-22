import Foundation
import MMOCore

enum JSONLTailTests {
    static let allTests: [(String, @Sendable () async throws -> Void)] = [
        ("JSONLTailTests.testReadSnapshotParsesValidLinesAndSkipsMalformed", testReadSnapshotParsesValidLinesAndSkipsMalformed),
        ("JSONLTailTests.testReadSnapshotFiltersOtherBootTime", testReadSnapshotFiltersOtherBootTime),
        ("JSONLTailTests.testLine2IsRecordedUnderLegacyTolerance446", testLine2IsRecordedUnderLegacyTolerance446),
    ]

    // Строка 2 фикстуры снята по старому допуску 446 (до правила M1): в ней нет tolerance_min/tolerance_max,
    // и она намеренно не пересчитывается под M1. Состояние INCONSISTENT здесь корректно для старого правила,
    // и тест фиксирует именно его.
    static func testLine2IsRecordedUnderLegacyTolerance446() async throws {
        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("mmo-jsonltail-legacy-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }
        let fixtureURL = try unwrap(
            Bundle.module.url(forResource: "mmo-20261219.jsonl", withExtension: nil, subdirectory: "Fixtures")
        )
        try FileManager.default.copyItem(at: fixtureURL, to: tempDir.appendingPathComponent("mmo-20261219.jsonl"))
        let tail = JSONLTail(logDirectory: tempDir, maxAgeSeconds: 2 * 60 * 60)
        let refDate = try unwrap(DateParsing.parseISO8601("2026-12-19T22:11:00.000Z"))
        let snap = tail.readSnapshot(referenceDate: refDate, currentBootTime: 1797707503)
        try expectEqual(snap.samples.count, 2)
        let line2 = snap.samples[1]
        try expectEqual(line2.reconciliation, "INCONSISTENT")
        try expectEqual(line2.residualPages, 484)
        try expect(line2.inconsistentSnapshot)
        try expect(line2.isF01Triggered)
        // tolerance.value == 446, tolerance_min/tolerance_max == nil -> symmetric(446).
        try expectEqual(line2.tolerancePages, 446)
        try expectNil(line2.toleranceMinPages)
        try expectNil(line2.toleranceMaxPages)
        try expectEqual(line2.residualTolerance, .symmetric(446))
    }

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
        // Line 2: residual and reconciliation are COMPUTED (not MEASURED); read as is, never edited in the fixture.
        try expectEqual(snap.samples[1].reconciliation, "INCONSISTENT")
        try expectEqual(snap.samples[1].residualPages, 484)
        try expect(snap.samples[1].inconsistentSnapshot)
        try expect(snap.samples[1].isF01Triggered)

        // OUT_OF_RANGE is built in memory from line 2, not stored in the fixture.
        let outOfRange = try decodeLine2Memory(fixtureURL: fixtureURL) { memory, layer1 in
            for (key, value) in [
                ("free", 5_100), ("sum", 995_400), ("residual", 784),
                ("immediately_free", 98_304_000), ("reconciliation", "OUT_OF_RANGE"),
                ("tolerance", 700), ("tolerance_min", 100), ("tolerance_max", 700),
            ] as [(String, Any)] {
                var field = layer1[key] as? [String: Any]
                    ?? ["unit": "pages", "kind": "gauge", "source": "assumption M1", "provenance": "ASSUMED", "reason": NSNull()]
                field["value"] = value
                layer1[key] = field
            }
            memory["inconsistent_snapshot"] = false
        }
        let oorSample = try unwrap(HistorySample(memory: outOfRange, fromJSONL: true))
        try expectEqual(oorSample.reconciliation, "OUT_OF_RANGE")
        try expectEqual(oorSample.residualPages, 784)
        try expectEqual(oorSample.residualTolerance, .range(100...700))
        try expect(!oorSample.inconsistentSnapshot)
        try expect(oorSample.isF01Triggered)
        let oorResidual = try unwrap(oorSample.residualPages)
        try expect(!(100...700).contains(oorResidual))

        let rates = HistorySample.rateSeries(snap.samples, keyPath: \.pageouts)
        try expectNil(rates[0])
        let rate1 = try unwrap(rates[1])
        try expect(abs(rate1 - 1.0) < 0.01, "Expected pageouts rate ~1.0, got \(rate1)")

        try expectEqual(snap.latestRecord?.collectorSelf.pid, 773)
        try expectEqual(snap.latestRecord?.collectorSelf.footprintBytes, 19_251_656)
    }

    /// Reads fixture line 2, applies `edit` to memory / layer 1, decodes MemoryData.
    private static func decodeLine2Memory(
        fixtureURL: URL,
        edit: (inout [String: Any], inout [String: Any]) -> Void
    ) throws -> MemoryData {
        let lines = try String(contentsOf: fixtureURL, encoding: .utf8).split(separator: "\n")
        let record = try unwrap(JSONSerialization.jsonObject(with: Data(lines[1].utf8)) as? [String: Any])
        var memory = try unwrap(record["memory"] as? [String: Any])
        var levels = try unwrap(memory["levels"] as? [String: Any])
        var layer1 = try unwrap(levels["1"] as? [String: Any])
        edit(&memory, &layer1)
        levels["1"] = layer1
        memory["levels"] = levels
        let json = try JSONSerialization.data(withJSONObject: memory)
        return try JSONDecoder().decode(MemoryData.self, from: json)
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
