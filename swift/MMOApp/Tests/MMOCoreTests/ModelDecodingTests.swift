import Foundation
import MMOCore

enum ModelDecodingTests {
    static let allTests: [(String, @Sendable () async throws -> Void)] = [
        ("ModelDecodingTests.testDecodeProfile", testDecodeProfile),
        ("ModelDecodingTests.testDecodeMemoryLayersAndInvariants", testDecodeMemoryLayersAndInvariants),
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
        try expect(data.inconsistentSnapshot)
        try expectEqual(data.levels.layer0.memsize.resolvedValue, 17_179_869_184)
        try expectEqual(data.levels.layer1.residual.resolvedValue, 461)
        try expectEqual(data.levels.layer1.tolerance.resolvedValue, 446)
        try expectEqual(data.levels.layer1.reconciliation.resolvedValue, "INCONSISTENT")
        try expectEqual(data.levels.layer2.compressionRatio.resolvedValue, 3.16)
        try expectEqual(data.levels.layer3.pressureLevel.resolvedValue, 1)
        try expectEqual(data.levels.layer3.pressureState.resolvedValue, "NORMAL")
        try expectEqual(data.levels.layer3.memorystatusLevel.unit, "percent")
        try expectEqual(data.levels.layer3.memorystatusLevel.resolvedValue, 79)
        try expectEqual(data.levels.layer4.swapUsed.resolvedValue, 0)
        try expectEqual(data.levels.layer4.pageouts.resolvedValue, 5671)
        try expect(data.levels.layer5.omitted)

        let sample = try unwrap(HistorySample(memory: data, fromJSONL: false))
        try expect(sample.isF01Triggered)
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
