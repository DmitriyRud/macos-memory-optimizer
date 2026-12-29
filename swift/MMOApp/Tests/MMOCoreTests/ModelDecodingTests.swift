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
        ("ModelDecodingTests.testConfirmationExpiresWithThePreview", testConfirmationExpiresWithThePreview),
        ("ModelDecodingTests.testPlanPreviewStateDecidesAboutApply", testPlanPreviewStateDecidesAboutApply),
        ("ModelDecodingTests.testRunM2DoesNotDependOnThePlan", testRunM2DoesNotDependOnThePlan),
        ("ModelDecodingTests.testAdmitPermitsMirrorsTheReferenceConsumer", testAdmitPermitsMirrorsTheReferenceConsumer),
        ("ModelDecodingTests.testAdmissionPermitsNeedsCalmLevelsAndNoProblems", testAdmissionPermitsNeedsCalmLevelsAndNoProblems),
        ("ModelDecodingTests.testAnswerOfOlderCLIStaysClosed", testAnswerOfOlderCLIStaysClosed),
        ("ModelDecodingTests.testDecodePlanApply", testDecodePlanApply),
        ("ModelDecodingTests.testDecodeAdmitAndEstimate", testDecodeAdmitAndEstimate),
        ("ModelDecodingTests.testDecodeEvidenceOfEstimateAndMatrix", testDecodeEvidenceOfEstimateAndMatrix),
        ("ModelDecodingTests.testDecodeEvidenceOfAdmit", testDecodeEvidenceOfAdmit),
        ("ModelDecodingTests.testAnswersWithoutEvidenceFieldsStillDecode", testAnswersWithoutEvidenceFieldsStillDecode),
        ("ModelDecodingTests.testUnknownEvidenceClassAndNullPeak", testUnknownEvidenceClassAndNullPeak),
        ("ModelDecodingTests.testAdmitAdmissionPermitsEvidenceClass", testAdmitAdmissionPermitsEvidenceClass),
        ("ModelDecodingTests.testVerdictPresentationDeferNotEnoughFreeMemoryNeverShowsAllow", testVerdictPresentationDeferNotEnoughFreeMemoryNeverShowsAllow),
        ("ModelDecodingTests.testVerdictPresentationWithoutAdmitAndConditionsOnly", testVerdictPresentationWithoutAdmitAndConditionsOnly),
        ("ModelDecodingTests.testDecodeExplain", testDecodeExplain),
        ("ModelDecodingTests.testDecodeMeasureAndAdmissionPermits", testDecodeMeasureAndAdmissionPermits),
        ("ModelDecodingTests.testDecodeCollect", testDecodeCollect),
    ]

    static func fixtureData(_ name: String) throws -> Data {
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
        try expect(data.applyAvailable)
        try expectEqual(data.applyStatus, "CONFIRMATION_REQUIRED")
        try expectEqual(data.confirmation?.validSeconds, 600)
        try expect(!data.hasExactRollback)
        try expectEqual(data.items.count, 2)
        try expectEqual(data.excluded.count, 2)
    }

    static func testConfirmationExpiresWithThePreview() async throws {
        let env = try JSONDecoder().decode(Envelope<PlanData>.self, from: try fixtureData("plan.json"))
        let issued = try unwrap(env.collectedDate)
        try expect(env.usableConfirmation(at: issued.addingTimeInterval(599)) != nil)
        try expect(env.usableConfirmation(at: issued.addingTimeInterval(600)) == nil)
        try expect(env.usableConfirmation() == nil)
    }

    static func testPlanPreviewStateDecidesAboutApply() async throws {
        let idle = FullWindowGate(isRunningFullWindow: false, isChangingPlan: false)
        // 1. Missing plan (not loading): Apply is locked and the state says Plan unavailable.
        let missing = PlanPreviewState(plan: nil, error: nil, isLoading: false)
        try expect(!missing.hasConfirmablePreview())
        try expect(!idle.canApply(missing))
        try expect(missing.isPlanUnavailable)
        try expectEqual(missing.unavailableSummary, "Plan unavailable")

        // 2. Real plan with valid, unexpired confirmation token unlocks Apply.
        let bytes = try fixtureData("plan.json")
        let env = try JSONDecoder().decode(Envelope<PlanData>.self, from: bytes)
        let issued = try unwrap(env.collectedDate)
        let validTime = issued.addingTimeInterval(60)
        let ready = PlanPreviewState(plan: env, error: nil, isLoading: false)
        try expect(ready.hasConfirmablePreview(at: validTime))
        try expect(idle.canApply(ready, at: validTime))
        try expect(!ready.isPlanUnavailable)
        try expectNil(ready.unavailableSummary)
        // Keeping every job leaves nothing to apply; keeping one of two does not.
        let labels = try unwrap(env.data).items.map(\.label)
        try expect(!idle.canApply(ready, keeping: Set(labels), at: validTime))
        try expect(idle.canApply(ready, keeping: [labels[0]], at: validTime))
        // A running window or change keeps Apply locked even with a valid token.
        for busy in [
            FullWindowGate(isRunningFullWindow: true, isChangingPlan: false),
            FullWindowGate(isRunningFullWindow: false, isChangingPlan: true),
        ] {
            try expect(!busy.canApply(ready, at: validTime))
        }

        // 3. Active plan error keeps Apply locked even if a stale plan result were passed.
        let errored = PlanPreviewState(plan: env, error: "mmo plan timed out", isLoading: false)
        try expect(!errored.hasConfirmablePreview(at: validTime))
        try expect(!idle.canApply(errored, at: validTime))

        // 4. Expired token locks Apply.
        let expiredTime = issued.addingTimeInterval(600)
        try expect(!ready.hasConfirmablePreview(at: expiredTime))
        try expect(!idle.canApply(ready, at: expiredTime))

        // 5. Empty items or partial exit_code != 0 never yields a usable confirmation even if token field is present.
        var emptyRoot = try unwrap(JSONSerialization.jsonObject(with: bytes) as? [String: Any])
        var emptyData = try unwrap(emptyRoot["data"] as? [String: Any])
        emptyData["items"] = []
        emptyRoot["data"] = emptyData
        let emptyEnv = try JSONDecoder().decode(
            Envelope<PlanData>.self,
            from: try JSONSerialization.data(withJSONObject: emptyRoot)
        )
        try expectNil(emptyEnv.usableConfirmation(at: validTime))
        try expect(!idle.canApply(PlanPreviewState(plan: emptyEnv), at: validTime))

        var partialRoot = try unwrap(JSONSerialization.jsonObject(with: bytes) as? [String: Any])
        partialRoot["status"] = "partial"
        partialRoot["exit_code"] = 3
        let partialEnv = try JSONDecoder().decode(
            Envelope<PlanData>.self,
            from: try JSONSerialization.data(withJSONObject: partialRoot)
        )
        try expectNil(partialEnv.usableConfirmation(at: validTime))
        try expect(!idle.canApply(PlanPreviewState(plan: partialEnv), at: validTime))
    }

    /// The window only reads: an empty, missing, failed or expired plan must not lock it.
    static func testRunM2DoesNotDependOnThePlan() async throws {
        let idle = FullWindowGate(isRunningFullWindow: false, isChangingPlan: false)
        try expect(idle.canRun)
        try expectNil(idle.lockedNote)

        var root = try unwrap(JSONSerialization.jsonObject(with: try fixtureData("plan.json")) as? [String: Any])
        var data = try unwrap(root["data"] as? [String: Any])
        data["items"] = []
        data["confirmation"] = NSNull()
        root["data"] = data
        let empty = try JSONDecoder().decode(
            Envelope<PlanData>.self, from: try JSONSerialization.data(withJSONObject: root))
        for state in [
            PlanPreviewState(plan: empty), PlanPreviewState(),
            PlanPreviewState(error: "mmo plan timed out"), PlanPreviewState(isLoading: true),
        ] {
            try expect(!idle.canApply(state), "Apply is open without a confirmable preview")
            try expect(idle.canRun, "Run M2 is locked by the plan")
        }

        let running = FullWindowGate(isRunningFullWindow: true, isChangingPlan: false)
        try expect(!running.canRun)
        try expectEqual(running.lockedNote, "The window is running")
        let changing = FullWindowGate(isRunningFullWindow: false, isChangingPlan: true)
        try expect(!changing.canRun)
        try expectEqual(changing.lockedNote, "Waits for the plan change")
    }

    static func testDecodePlanApply() async throws {
        let env = try JSONDecoder().decode(Envelope<PlanChangeData>.self, from: try fixtureData("plan-apply.json"))
        let data = try unwrap(env.data)
        try expect(!data.dryRun)
        try expectEqual(data.items.map(\.state), ["changed", "changed"])
        try expect(data.verification.verified)
        try expectEqual(data.journal, "<HOME>/Library/Logs/mmo/changes.jsonl")
    }

    private static let evidenceKeys: Set<String> = [
        "evidence_class", "evidence_note", "interrupted_runs", "risk_peak_lower_bound",
    ]

    /// The fixture with every object passed through `change`.
    private static func rewrittenFixture(
        _ name: String, _ change: ([String: Any]) -> [String: Any]
    ) throws -> Data {
        func walk(_ value: Any) -> Any {
            if let object = value as? [String: Any] { return change(object.mapValues(walk)) }
            if let array = value as? [Any] { return array.map(walk) }
            return value
        }
        let object = try JSONSerialization.jsonObject(with: try fixtureData(name))
        return try JSONSerialization.data(withJSONObject: walk(object))
    }

    static func testDecodeEvidenceOfEstimateAndMatrix() async throws {
        let estimate = try unwrap(try JSONDecoder().decode(
            Envelope<EstimateData>.self, from: try fixtureData("estimate-interrupted.json")).data)
        try expectEqual(estimate.evidenceClass, .interrupted)
        try expect(estimate.evidenceNote?.isEmpty == false)
        try expectEqual(estimate.interruptedRuns, 3)
        try expectEqual(estimate.riskPeakLowerBound?.resolvedValue, 11_880_536_712)

        let matrix = try unwrap(try JSONDecoder().decode(
            Envelope<MatrixData>.self, from: try fixtureData("matrix-interrupted.json")).data)
        try expectEqual(matrix.evidenceClass, .advisory)
        try expectEqual(matrix.interruptedRuns, 3)
        try expectEqual(matrix.riskPeakLowerBound?.resolvedValue, 11_880_536_712)
        let cell = try unwrap(matrix.rows.first?.cells.first)
        try expectEqual(cell.evidenceClass, .interrupted)
        try expectEqual(cell.riskPeakLowerBound?.unit, "bytes")
    }

    /// `admit` is not run for a fixture: the fields are added to the old answer here.
    static func testDecodeEvidenceOfAdmit() async throws {
        let peak: [String: Any] = [
            "value": 11_880_536_712, "unit": "bytes", "kind": "gauge",
            "source": "synthetic", "provenance": "MEASURED", "reason": NSNull(),
        ]
        let json = try rewrittenFixture("admit.json") { object in
            guard object["decision"] != nil else { return object }
            return object.merging([
                "evidence_class": "measured", "evidence_note": "synthetic",
                "risk_peak_lower_bound": peak,
            ]) { _, new in new }
        }
        let data = try unwrap(try JSONDecoder().decode(Envelope<AdmitData>.self, from: json).data)
        try expectEqual(data.evidenceClass, .measured)
        try expectEqual(data.evidenceNote, "synthetic")
        try expectEqual(data.riskPeakLowerBound?.resolvedValue, 11_880_536_712)
    }

    static func testAnswersWithoutEvidenceFieldsStillDecode() async throws {
        let strip: ([String: Any]) -> [String: Any] = { object in
            object.filter { !evidenceKeys.contains($0.key) }
        }
        let admit = try unwrap(try JSONDecoder().decode(
            Envelope<AdmitData>.self, from: try rewrittenFixture("admit.json", strip)).data)
        try expectNil(admit.evidenceClass)
        try expectNil(admit.evidenceNote)
        try expectNil(admit.riskPeakLowerBound)
        try expectNil(admit.estimate?.interruptedRuns)

        let estimate = try unwrap(try JSONDecoder().decode(
            Envelope<EstimateData>.self,
            from: try rewrittenFixture("estimate-interrupted.json", strip)).data)
        try expectNil(estimate.evidenceClass)
        try expectNil(estimate.interruptedRuns)
        try expectNil(estimate.riskPeakLowerBound)

        let matrix = try unwrap(try JSONDecoder().decode(
            Envelope<MatrixData>.self,
            from: try rewrittenFixture("matrix-interrupted.json", strip)).data)
        try expectNil(matrix.evidenceClass)
        try expectNil(matrix.interruptedRuns)
        try expectNil(matrix.riskPeakLowerBound)
        try expectNil(matrix.rows.first?.cells.first?.evidenceClass)
    }

    static func testUnknownEvidenceClassAndNullPeak() async throws {
        let json = try rewrittenFixture("estimate-interrupted.json") { object in
            guard object["evidence_class"] != nil else { return object }
            return object.merging([
                "evidence_class": "future_class", "risk_peak_lower_bound": NSNull(),
            ]) { _, new in new }
        }
        let data = try unwrap(try JSONDecoder().decode(Envelope<EstimateData>.self, from: json).data)
        try expectEqual(data.evidenceClass, .other("future_class"))
        try expectEqual(data.evidenceClass?.rawValue, "future_class")
        try expectNil(data.riskPeakLowerBound)
    }

    static func testAdmitAdmissionPermitsEvidenceClass() async throws {
        func makeAllowAdmit(
            dataEvidence: String?,
            estimateEvidence: String?
        ) throws -> Envelope<AdmitData> {
            var root = try unwrap(
                JSONSerialization.jsonObject(with: try fixtureData("admit-allow.json")) as? [String: Any])
            var data = try unwrap(root["data"] as? [String: Any])
            data["evidence_class"] = dataEvidence
            var estimate = try unwrap(data["estimate"] as? [String: Any])
            estimate["evidence_class"] = estimateEvidence
            data["estimate"] = estimate
            root["data"] = data
            let encoded = try JSONSerialization.data(withJSONObject: root)
            return try JSONDecoder().decode(Envelope<AdmitData>.self, from: encoded)
        }

        let missingBoth = try makeAllowAdmit(dataEvidence: nil, estimateEvidence: nil)
        let measuredBoth = try makeAllowAdmit(dataEvidence: "measured", estimateEvidence: "measured")
        let measuredDataOnly = try makeAllowAdmit(dataEvidence: "measured", estimateEvidence: nil)
        let measuredEstimateOnly = try makeAllowAdmit(dataEvidence: nil, estimateEvidence: "measured")
        try expect(missingBoth.admissionPermits())
        try expect(measuredBoth.admissionPermits())
        try expect(measuredDataOnly.admissionPermits())
        try expect(measuredEstimateOnly.admissionPermits())

        for blocked in ["advisory", "interrupted", "unknown_future"] {
            let blockedData = try makeAllowAdmit(dataEvidence: blocked, estimateEvidence: "measured")
            try expect(
                !blockedData.admissionPermits(),
                "data.evidence_class=\(blocked) must not permit admission"
            )
            let blockedEstimate = try makeAllowAdmit(dataEvidence: "measured", estimateEvidence: blocked)
            try expect(
                !blockedEstimate.admissionPermits(),
                "estimate.evidence_class=\(blocked) must not permit admission"
            )
        }
    }

    /// Decodes `admit-allow.json` after `change`; the path is a list of keys below the root.
    private static func allowAdmit(_ path: [String] = [], _ value: Any = NSNull()) throws -> Envelope<AdmitData> {
        func set(_ object: [String: Any], _ keys: ArraySlice<String>) throws -> [String: Any] {
            guard let key = keys.first else { return object }
            var copy = object
            copy[key] = keys.count == 1
                ? value : try set(try unwrap(object[key] as? [String: Any]), keys.dropFirst())
            return copy
        }
        let root = try unwrap(
            JSONSerialization.jsonObject(with: try fixtureData("admit-allow.json")) as? [String: Any])
        return try JSONDecoder().decode(
            Envelope<AdmitData>.self,
            from: try JSONSerialization.data(withJSONObject: try set(root, path[...])))
    }

    static func testAdmitPermitsMirrorsTheReferenceConsumer() async throws {
        let allow = try allowAdmit()
        try expect(allow.admissionPermits())
        try expectEqual(allow.data?.calibration?.status, "NOT_VALIDATED")
        try expect(allow.data?.calibration?.reason.isEmpty == false)

        let problem: [Any] = [["code": "pressure_conflict", "detail": "d"]]
        let broken: [([String], Any)] = [
            (["schema_version"], 2), (["command"], "admission"), (["exit_code"], 3),
            (["data", "decision"], "DEFER"), (["data", "answer"], "неизвестно"), (["data", "model"], NSNull()),
            (["data", "model"], ""),
            (["data", "window_valid"], false), (["data", "problems"], problem),
            (["data", "window"], NSNull()), (["data", "window", "decision"], "UNKNOWN"),
            (["data", "window", "window_valid"], false), (["data", "window", "problems"], problem),
            (["data", "window", "pressure_levels"], [Any]()),
            (["data", "window", "pressure_levels"], [1, 2, 1]),
            (["data", "window", "pressure_levels"], [1, NSNull(), 1] as [Any]),
            (["data", "estimate"], NSNull()),
            (["data", "estimate", "engine_overhead_calibrated"], false),
            (["data", "estimate", "weights_confirmed"], false),
            (["data", "estimate", "weights_confirmed"], NSNull()),
            (["data", "estimate", "weights", "provenance"], "APPROXIMATE"),
            (["data", "estimate", "weights", "provenance"], "ASSUMED"),
            (["data", "estimate", "weights", "value"], NSNull()),
            (["data", "estimate", "calibration_identity"], NSNull()),
            (["data", "estimate", "calibration_identity", "confirmed"], false),
        ]
        for (path, value) in broken {
            try expect(try !allowAdmit(path, value).admissionPermits(), "permits with \(path) = \(value)")
        }
        for code in [
            "engine_overhead_unknown", "engine_overhead_uncalibrated",
            "weights_approximate", "weights_not_confirmed",
        ] {
            let warning: [Any] = [["code": code, "field": "f", "message": "m"]]
            try expect(try !allowAdmit(["warnings"], warning).admissionPermits(), "permits with \(code)")
        }
        // A pressure level that is a boolean is not a number: the answer does not even decode.
        try expectThrows { try allowAdmit(["data", "window", "pressure_levels"], [true]) }
    }

    static func testAnswerOfOlderCLIStaysClosed() async throws {
        let added: Set<String> = ["weights_confirmed", "weights_note", "calibration_identity", "calibration"]
        let old = try JSONDecoder().decode(
            Envelope<AdmitData>.self,
            from: try rewrittenFixture("admit-allow.json") { $0.filter { !added.contains($0.key) } })
        try expectEqual(old.data?.decision, "ALLOW")
        try expectNil(old.data?.calibration)
        try expectNil(old.data?.estimate?.weightsConfirmed)
        try expect(!old.admissionPermits())
        let shown = AdmissionVerdictPresentation.make(admit: old, admission: nil, windowNote: "61 pts · 600 s")
        try expectEqual(shown.popoverTitle, "CONDITIONS OK")
        try expect(shown.tone != .ok)
    }

    static func testAdmissionPermitsNeedsCalmLevelsAndNoProblems() async throws {
        func answer(levels: String = "[1, 1]", problems: String = "[]", valid: Bool = true) throws
            -> Envelope<AdmissionData> {
            try JSONDecoder().decode(Envelope<AdmissionData>.self, from: Data("""
            {"schema_version": 1, "command": "admission", "status": "ok", "exit_code": 0,
             "collected_at": "2026-12-19T22:58:20.000Z", "build": "25G342", "samples": 61, "window_s": 600,
             "data": {"decision": "ALLOW", "reason": "STABLE", "window_valid": \(valid), "problems": \(problems),
                      "pressure_levels": \(levels), "trends": {}, "policy": "M2", "limitations": [],
                      "source": "fresh_window"},
             "warnings": [], "errors": []}
            """.utf8))
        }
        try expect(try answer().admissionPermits())
        try expect(try !answer(levels: "[]").admissionPermits())
        try expect(try !answer(levels: "[1, 2]").admissionPermits())
        try expect(try !answer(levels: "[1, null]").admissionPermits())
        try expect(try !answer(valid: false).admissionPermits())
        try expect(try !answer(problems: "[{\"code\": \"pressure_conflict\", \"detail\": \"d\"}]").admissionPermits())
        try expectThrows { try answer(levels: "[true]") }
    }

    static func testDecodeAdmitAndEstimate() async throws {
        let env = try JSONDecoder().decode(Envelope<AdmitData>.self, from: try fixtureData("admit.json"))
        let data = try unwrap(env.data)
        try expectEqual(data.decision, "DEFER")
        try expect(!env.admissionPermits())
        let advice = try unwrap(data.freeMemory)
        try expect(!advice.consumers.isEmpty)
        try expect((advice.consumers[0].footprint.resolvedValue ?? 0) > (advice.consumers[1].footprint.resolvedValue ?? 0))
        let estimate = try unwrap(data.estimate)
        try expect(estimate.engineOverheadCalibrated)
        try expectEqual(estimate.inputs.contextSource, "assumed")
        try expectEqual(estimate.engineOverhead.resolvedValue, 2176 * 1024 * 1024)
    }

    private static func makeStableAdmissionEnvelope() throws -> Envelope<AdmissionData> {
        let json = Data("""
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
        return try JSONDecoder().decode(Envelope<AdmissionData>.self, from: json)
    }

    static func testVerdictPresentationDeferNotEnoughFreeMemoryNeverShowsAllow() async throws {
        let admitEnv = try JSONDecoder().decode(Envelope<AdmitData>.self, from: try fixtureData("admit.json"))
        let stableAdmission = try makeStableAdmissionEnvelope()

        let presentation = AdmissionVerdictPresentation.make(
            admit: admitEnv,
            admission: stableAdmission,
            windowNote: "61 pts · 600 s"
        )
        try expect(presentation.hasAdmit)
        try expectEqual(presentation.tone, .warn)
        try expect(presentation.tone != .ok, "DEFER/NOT_ENOUGH_FREE_MEMORY must never get green .ok tone")
        try expectEqual(presentation.popoverTitle, "DEFER")
        try expectEqual(presentation.popoverBadgeText, "exit 0")
        try expect(presentation.popoverSubtitle.contains("NOT_ENOUGH_FREE_MEMORY"))
        try expectEqual(presentation.planHeaderBadgeText, "DEFER / NOT_ENOUGH_FREE_MEMORY · exit 0")
        try expectEqual(presentation.admitSummary, "DEFER / NOT_ENOUGH_FREE_MEMORY")
        try expectEqual(presentation.memoryConditionsSummary, "memory conditions OK · model NOT verified by this run")
        try expect(AdmissionVerdictPresentation.memoryConditionsTone(for: "ALLOW") != .ok)

        let allLines = [
            presentation.popoverTitle,
            presentation.popoverBadgeText,
            presentation.popoverSubtitle,
            presentation.planHeaderBadgeText,
            presentation.memoryConditionsSummary,
            presentation.admitSummary,
            AdmissionVerdictPresentation.cascadeStableBadgeText,
        ]
        for line in allLines {
            try expect(
                !line.localizedCaseInsensitiveContains("ALLOW"),
                "Rendered text must not contain ALLOW for DEFER verdict: \(line)"
            )
        }

        // Also check DENY paired with ALLOW/STABLE memory conditions.
        var denyRoot = try unwrap(JSONSerialization.jsonObject(with: try fixtureData("admit.json")) as? [String: Any])
        var denyData = try unwrap(denyRoot["data"] as? [String: Any])
        denyData["decision"] = "DENY"
        denyData["reason"] = "GPU_LIMIT_EXCEEDED"
        denyRoot["data"] = denyData
        let denyEnv = try JSONDecoder().decode(
            Envelope<AdmitData>.self,
            from: try JSONSerialization.data(withJSONObject: denyRoot)
        )
        let denyPresentation = AdmissionVerdictPresentation.make(
            admit: denyEnv,
            admission: stableAdmission,
            windowNote: "61 pts · 600 s"
        )
        try expectEqual(denyPresentation.tone, .crit)
        try expectEqual(denyPresentation.popoverTitle, "DENY")
        try expectEqual(denyPresentation.planHeaderBadgeText, "DENY / GPU_LIMIT_EXCEEDED · exit 0")
        for line in [
            denyPresentation.popoverTitle,
            denyPresentation.popoverSubtitle,
            denyPresentation.planHeaderBadgeText,
            denyPresentation.memoryConditionsSummary,
            denyPresentation.admitSummary,
        ] {
            try expect(
                !line.localizedCaseInsensitiveContains("ALLOW"),
                "Rendered text must not contain ALLOW for DENY verdict: \(line)"
            )
        }
    }

    static func testVerdictPresentationWithoutAdmitAndConditionsOnly() async throws {
        let stableAdmission = try makeStableAdmissionEnvelope()

        // 1. admit not run: must show "admit not run", never green, never ALLOW.
        let noAdmit = AdmissionVerdictPresentation.make(
            admit: nil,
            admission: stableAdmission,
            windowNote: "61 pts · 600 s"
        )
        try expect(!noAdmit.hasAdmit)
        try expect(noAdmit.tone != .ok)
        try expectEqual(noAdmit.popoverTitle, "admit not run")
        try expectEqual(noAdmit.planHeaderBadgeText, "admit not run")
        try expectEqual(noAdmit.admitSummary, "admit not run")
        try expectEqual(noAdmit.memoryConditionsSummary, "memory conditions OK · model NOT verified by this run")
        for line in [
            noAdmit.popoverTitle,
            noAdmit.popoverBadgeText,
            noAdmit.popoverSubtitle,
            noAdmit.planHeaderBadgeText,
            noAdmit.memoryConditionsSummary,
            noAdmit.admitSummary,
        ] {
            try expect(!line.localizedCaseInsensitiveContains("ALLOW"), "No-admit text must not contain ALLOW: \(line)")
        }

        // 2. conditions-only admit (decision=ALLOW, model=nil): never green, never ALLOW.
        var condRoot = try unwrap(JSONSerialization.jsonObject(with: try fixtureData("admit.json")) as? [String: Any])
        condRoot["warnings"] = []
        var condData = try unwrap(condRoot["data"] as? [String: Any])
        condData["decision"] = "ALLOW"
        condData["reason"] = "STABLE"
        condData["answer"] = "можно"
        condData["model"] = NSNull()
        condRoot["data"] = condData
        let condEnv = try JSONDecoder().decode(
            Envelope<AdmitData>.self,
            from: try JSONSerialization.data(withJSONObject: condRoot)
        )
        let condOnly = AdmissionVerdictPresentation.make(
            admit: condEnv,
            admission: stableAdmission,
            windowNote: "61 pts · 600 s"
        )
        try expect(condOnly.tone != .ok)
        try expectEqual(condOnly.admitSummary, "memory conditions OK · model NOT verified by this run")
        for line in [
            condOnly.popoverTitle,
            condOnly.popoverSubtitle,
            condOnly.planHeaderBadgeText,
            condOnly.admitSummary,
        ] {
            try expect(!line.localizedCaseInsensitiveContains("ALLOW"), "Conditions-only text must not contain ALLOW: \(line)")
        }

        // 3. verified model ALLOW (admissionPermits() == true): green .ok + ALLOW.
        let allowEnv = try allowAdmit()
        try expect(allowEnv.admissionPermits())
        let allowed = AdmissionVerdictPresentation.make(
            admit: allowEnv,
            admission: stableAdmission,
            windowNote: "61 pts · 600 s"
        )
        try expectEqual(allowed.tone, .ok)
        try expectEqual(allowed.popoverTitle, "ALLOW")
        try expectEqual(allowed.planHeaderBadgeText, "ALLOW / FITS_AND_STABLE · exit 0")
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
