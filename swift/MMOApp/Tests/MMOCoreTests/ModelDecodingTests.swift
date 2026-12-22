import Foundation
import MMOCore

enum ModelDecodingTests {
    static let allTests: [(String, @Sendable () async throws -> Void)] = [
        ("ModelDecodingTests.testDecodeProfile", testDecodeProfile),
        ("ModelDecodingTests.testDecodeMemoryLayersAndInvariants", testDecodeMemoryLayersAndInvariants),
        ("ModelDecodingTests.testDecodeMemoryWithoutToleranceRange", testDecodeMemoryWithoutToleranceRange),
        ("ModelDecodingTests.testDecodeMemoryUnknownTolerance", testDecodeMemoryUnknownTolerance),
        ("ModelDecodingTests.testDecodeMemoryInconsistentSnapshot", testDecodeMemoryInconsistentSnapshot),
        ("ModelDecodingTests.testResidualToleranceBounds", testResidualToleranceBounds),
        ("ModelDecodingTests.testDecodeProcessesUnknownNeverZero", testDecodeProcessesUnknownNeverZero),
        ("ModelDecodingTests.testDecodeServicesKeepAliveVariants", testDecodeServicesKeepAliveVariants),
        ("ModelDecodingTests.testDecodePlanDryRun", testDecodePlanDryRun),
        ("ModelDecodingTests.testDecodeExplain", testDecodeExplain),
        ("ModelDecodingTests.testDecodeMeasureAndAdmissionPermits", testDecodeMeasureAndAdmissionPermits),
        ("ModelDecodingTests.testDecodeCollect", testDecodeCollect),
    ]

    private static func fixtureData(_ name: String) throws -> Data {
        let url = try unwrap(
            Bundle.module.url(forResource: name, withExtension: nil, subdirectory: "Fixtures"),
            "Missing fixture \(name)"
        )
        return try Data(contentsOf: url)
    }

    static func testDecodeProfile() async throws {
        let env = try JSONDecoder().decode(Envelope<ProfileData>.self, from: try fixtureData("profile.json"))
        try expect(env.isSchemaValid)
        try expectEqual(env.status, .ok)
        try expectEqual(env.exitCode, 0)
        let data = try unwrap(env.data)
        try expectEqual(data.build, "25G342")
        try expect(data.buildVerified)
        try expectEqual(data.pageSize.resolvedValue, 16384)
        try expect(!data.capabilities.btm)
        try expect(!data.capabilities.sudoRead)
    }

    static func testDecodeMemoryLayersAndInvariants() async throws {
        let env = try JSONDecoder().decode(Envelope<MemoryData>.self, from: try fixtureData("memory.json"))
        try expectEqual(env.status, .ok)
        let data = try unwrap(env.data)
        try expect(!data.inconsistentSnapshot)
        try expectEqual(data.levels.layer0.memsize.resolvedValue, 17_179_869_184)
        try expectEqual(data.levels.layer1.residual.resolvedValue, 461)
        try expectEqual(data.levels.layer1.tolerance.resolvedValue, 700)
        try expectEqual(data.levels.layer1.toleranceMin?.resolvedValue, 100)
        try expectEqual(data.levels.layer1.toleranceMax?.resolvedValue, 700)
        try expectEqual(data.levels.layer1.residualTolerance, .range(100...700))
        try expectEqual(data.levels.layer1.reconciliation.resolvedValue, "VALID")
        try expectEqual(data.levels.layer2.compressionRatio.resolvedValue, 3.16)
        try expectEqual(data.levels.layer3.pressureLevel.resolvedValue, 1)
        try expectEqual(data.levels.layer3.pressureState.resolvedValue, "NORMAL")
        try expectEqual(data.levels.layer3.memorystatusLevel.unit, "percent")
        try expectEqual(data.levels.layer3.memorystatusLevel.resolvedValue, 79)
        try expectEqual(data.levels.layer4.swapUsed.resolvedValue, 0)
        try expectEqual(data.levels.layer4.pageouts.resolvedValue, 5671)
        try expect(data.levels.layer5.omitted)

        let sample = try unwrap(HistorySample(memory: data, fromJSONL: false))
        try expectEqual(sample.residualTolerance, .range(100...700))
        try expect(!sample.isF01Triggered)
    }

    /// Decodes memory.json after `edit` changed its Layer 1 object.
    private static func decodeMemory(
        inconsistentSnapshot: Bool = false,
        editingLayer1 edit: (inout [String: Any]) -> Void
    ) throws -> MemoryData {
        var root = try unwrap(JSONSerialization.jsonObject(with: try fixtureData("memory.json")) as? [String: Any])
        var data = try unwrap(root["data"] as? [String: Any])
        var levels = try unwrap(data["levels"] as? [String: Any])
        var layer1 = try unwrap(levels["1"] as? [String: Any])
        edit(&layer1)
        levels["1"] = layer1
        data["levels"] = levels
        data["inconsistent_snapshot"] = inconsistentSnapshot
        root["data"] = data
        let json = try JSONSerialization.data(withJSONObject: root)
        return try unwrap(try JSONDecoder().decode(Envelope<MemoryData>.self, from: json).data)
    }

    static func testDecodeMemoryWithoutToleranceRange() async throws {
        // JSON written before tolerance_min / tolerance_max: decodes, compares with one number.
        let data = try decodeMemory { layer1 in
            layer1["tolerance_min"] = nil
            layer1["tolerance_max"] = nil
        }
        try expect(data.levels.layer1.toleranceMin == nil)
        try expect(data.levels.layer1.toleranceMax == nil)
        try expectEqual(data.levels.layer1.residualTolerance, .symmetric(700))
        try expectEqual(data.levels.layer1.residualTolerance?.label, "±700")
        let sample = try unwrap(HistorySample(memory: data, fromJSONL: true))
        try expectNil(sample.toleranceMinPages)
        try expect(!sample.isF01Triggered)
    }

    static func testDecodeMemoryUnknownTolerance() async throws {
        // Build without an M1 range: the three fields hold null values.
        let data = try decodeMemory { layer1 in
            for key in ["tolerance", "tolerance_min", "tolerance_max"] {
                layer1[key] = [
                    "value": NSNull(), "unit": "pages", "kind": "gauge", "source": "assumption M1",
                    "provenance": "UNKNOWN", "reason": "no verified tolerance for build 99Z999",
                ] as [String: Any]
            }
        }
        try expectNil(data.levels.layer1.tolerance.resolvedValue)
        try expectNil(data.levels.layer1.residualTolerance)
    }

    static func testDecodeMemoryInconsistentSnapshot() async throws {
        // M1: a residual above 1% of usable_pages (996184 -> 9961) rejects the snapshot.
        let data = try decodeMemory(inconsistentSnapshot: true) { layer1 in
            for (key, value) in [
                ("wired", 156_751), ("sum", 976_184), ("residual", 20_000), ("reconciliation", "INCONSISTENT"),
            ] as [(String, Any)] {
                var field = layer1[key] as? [String: Any] ?? [:]
                field["value"] = value
                layer1[key] = field
            }
        }
        try expect(data.inconsistentSnapshot)
        try expectEqual(data.levels.layer1.residual.resolvedValue, 20_000)
        try expectEqual(data.levels.layer1.reconciliation.resolvedValue, "INCONSISTENT")
        try expectEqual(data.levels.layer1.toleranceMin?.resolvedValue, 100)
        try expectEqual(data.levels.layer1.toleranceMax?.resolvedValue, 700)
        let sample = try unwrap(HistorySample(memory: data, fromJSONL: false))
        try expect(sample.inconsistentSnapshot)
        try expectEqual(sample.reconciliation, "INCONSISTENT")
        try expect(sample.isF01Triggered)

        // The flag alone triggers F-01, even with an in-range residual and VALID.
        let flagOnly = try decodeMemory(inconsistentSnapshot: true) { _ in }
        let flagOnlySample = try unwrap(HistorySample(memory: flagOnly, fromJSONL: false))
        try expect(flagOnlySample.isF01Triggered)
    }

    static func testResidualToleranceBounds() async throws {
        let range = try unwrap(ResidualTolerance(tolerance: 700, min: 100, max: 700))
        try expectEqual(range.label, "100–700")
        for (residual, expected) in [(99, false), (100, true), (700, true), (701, false), (0, false), (-400, false)] {
            try expectEqual(range.contains(residual), expected, "residual \(residual)")
        }
        let symmetric = try unwrap(ResidualTolerance(tolerance: 700, min: nil, max: nil))
        for (residual, expected) in [(-701, false), (-700, true), (0, true), (700, true), (701, false)] {
            try expectEqual(symmetric.contains(residual), expected, "residual \(residual)")
        }
        try expectNil(ResidualTolerance(tolerance: nil, min: nil, max: nil))
        // An inverted range must not trap; the single number is used instead.
        try expectEqual(ResidualTolerance(tolerance: 700, min: 700, max: 100), .symmetric(700))
    }

    static func testDecodeProcessesUnknownNeverZero() async throws {
        let env = try JSONDecoder().decode(Envelope<ProcessesData>.self, from: try fixtureData("processes.json"))
        let data = try unwrap(env.data)
        try expectEqual(data.items.count, 3)

        let measured = try unwrap(data.items.first { $0.pid == 937 })
        try expectEqual(measured.footprintBytes, 639_631_360)

        let foreign = try unwrap(data.items.first { $0.pid == 410 })
        try expectEqual(foreign.footprint.provenance, .unknown)
        try expect(foreign.footprint.isUnknown)
        // Foreign processes without root must resolve to nil (rendered as UNKNOWN), never 0.
        try expectNil(foreign.footprintBytes)
        try expect(foreign.footprint.reason != nil)
        try expectEqual(data.coverage.processes, 673)
        try expectEqual(data.coverage.footprintAvailable, 372)
    }

    static func testDecodeServicesKeepAliveVariants() async throws {
        let env = try JSONDecoder().decode(Envelope<ServicesData>.self, from: try fixtureData("services.json"))
        let data = try unwrap(env.data)
        try expect(!data.graphComplete)
        try expectEqual(data.items.count, 3)

        let updater = try unwrap(data.items.first { $0.label == "com.example.updater" })
        try expectNil(updater.definition.keepAlive)

        let ws = try unwrap(data.items.first { $0.label == "com.apple.WindowServer" })
        try expectEqual(ws.definition.keepAlive, .conditions(["SuccessfulExit"]))
        try expectEqual(ws.running.pid, 410)
        try expectNil(ws.footprint.resolvedValue)

        let collector = try unwrap(data.items.first { $0.label == "local.mmo.collect" })
        try expectEqual(collector.definition.keepAlive, .bool(true))
        try expectEqual(collector.footprint.resolvedValue, 19_251_656)
    }

    static func testDecodePlanDryRun() async throws {
        let env = try JSONDecoder().decode(Envelope<PlanData>.self, from: try fixtureData("plan.json"))
        let data = try unwrap(env.data)
        try expect(data.dryRun)
        try expect(!data.applyAvailable)
        try expectEqual(data.applyStatus, "NOT_SHIPPED_IN_MVP")
        try expect(!data.hasExactRollback)
        try expectEqual(data.items.count, 1)
        try expectEqual(data.excluded.count, 2)
    }

    static func testDecodeExplain() async throws {
        let env = try JSONDecoder().decode(Envelope<ExplainData>.self, from: try fixtureData("explain.json"))
        let data = try unwrap(env.data)
        try expect(!data.graphComplete)
        try expectEqual(data.service?.label, "com.example.updater")
        try expectEqual(data.service?.identity.teamId, "TEAM123456")
        try expectEqual(data.evidence.count, 2)
    }

    static func testDecodeMeasureAndAdmissionPermits() async throws {
        let measureEnv = try JSONDecoder().decode(Envelope<MeasureData>.self, from: try fixtureData("measure.json"))
        try expectEqual(measureEnv.exitCode, 3)
        try expectEqual(measureEnv.status, .partial)
        try expectEqual(measureEnv.data?.summary["free"]?.median, 5700.0)

        let admEnv = try JSONDecoder().decode(Envelope<AdmissionData>.self, from: try fixtureData("admission.json"))
        try expectEqual(admEnv.exitCode, 3)
        try expectEqual(admEnv.data?.decision, "UNKNOWN")
        try expectEqual(admEnv.data?.reason, "INVALID_WINDOW")
        try expect(!admEnv.admissionPermits())

        let allowJSON = Data("""
        {
          "schema_version": 1,
          "command": "admission",
          "status": "ok",
          "exit_code": 0,
          "collected_at": "2026-12-19T22:58:20.000Z",
          "build": "25G342",
          "samples": 61,
          "window_s": 600,
          "data": {
            "decision": "ALLOW",
            "reason": "STABLE",
            "window_valid": true,
            "problems": [],
            "pressure_levels": [1],
            "trends": {},
            "policy": "M2",
            "limitations": [],
            "source": "fresh_window"
          },
          "warnings": [],
          "errors": []
        }
        """.utf8)
        let allowed = try JSONDecoder().decode(Envelope<AdmissionData>.self, from: allowJSON)
        try expect(allowed.admissionPermits())
    }

    static func testDecodeCollect() async throws {
        let env = try JSONDecoder().decode(Envelope<CollectData>.self, from: try fixtureData("collect.json"))
        let data = try unwrap(env.data)
        try expectEqual(data.recordsWritten, 1)
        try expectEqual(data.keepDays, 14)
    }
}
