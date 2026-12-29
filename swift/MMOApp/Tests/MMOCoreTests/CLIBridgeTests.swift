import Foundation
import MMOCore

enum CLIBridgeTests {
    static let allTests: [(String, @Sendable () async throws -> Void)] = [
        ("CLIBridgeTests.testAllowedCommandArguments", testAllowedCommandArguments),
        ("CLIBridgeTests.testExplainRejectsUnsafeDomainAndLabel", testExplainRejectsUnsafeDomainAndLabel),
        ("CLIBridgeTests.testCollectRejectsDirectoryInsideCLI", testCollectRejectsDirectoryInsideCLI),
        ("CLIBridgeTests.testAdmissionRejectsInputOutsideScratch", testAdmissionRejectsInputOutsideScratch),
        ("CLIBridgeTests.testExplainRequiresObservedServiceKey", testExplainRequiresObservedServiceKey),
        ("CLIBridgeTests.testSpawnProcessTimeoutEnforced", testSpawnProcessTimeoutEnforced),
        ("CLIBridgeTests.testEstimateAndAdmitArguments", testEstimateAndAdmitArguments),
        ("CLIBridgeTests.testApplyArgumentsNeedTokenAndOutsideJournal", testApplyArgumentsNeedTokenAndOutsideJournal),
        ("CLIBridgeTests.testLocatorLooksOnlyAtNamedPlaces", testLocatorLooksOnlyAtNamedPlaces),
        ("CLIBridgeTests.testApplySendsExactlyTheConfirmedPreview", testApplySendsExactlyTheConfirmedPreview),
        ("CLIBridgeTests.testApplyWithoutTokenNeverStartsTheCLI", testApplyWithoutTokenNeverStartsTheCLI),
        ("CLIBridgeTests.testFullWindowIsJudgedByAdmissionAndAdmit", testFullWindowIsJudgedByAdmissionAndAdmit),
        ("CLIBridgeTests.testFullWindowPassesModelAndContext", testFullWindowPassesModelAndContext),
        ("CLIBridgeTests.testExitCodeOfTheProcessMustMatchTheJSON", testExitCodeOfTheProcessMustMatchTheJSON),
        ("CLIBridgeTests.testApplyWithAnotherExitCodeIsNotReportedAsDone", testApplyWithAnotherExitCodeIsNotReportedAsDone),
        ("CLIBridgeTests.testKilledProcessIsNotACodeOfTheCLI", testKilledProcessIsNotACodeOfTheCLI),
        ("CLIBridgeTests.testAllowNeedsTheWholeChain", testAllowNeedsTheWholeChain),
        ("CLIBridgeTests.testFullWindowRejectsUnsafeModelBeforeMeasure", testFullWindowRejectsUnsafeModelBeforeMeasure),
        ("CLIBridgeTests.testAdmitTargetResolutionAndValidation", testAdmitTargetResolutionAndValidation),
        ("CLIBridgeTests.testPreviewFixtureRequiresExplicitEnvironmentOptIn", testPreviewFixtureRequiresExplicitEnvironmentOptIn),
        ("CLIBridgeTests.testRealPlanPreviewPathDoesNotFakeOutputAndLocksOnFailure", testRealPlanPreviewPathDoesNotFakeOutputAndLocksOnFailure),
    ]

    private static let fakeCLI = URL(fileURLWithPath: "/tmp/mmo-fake-cli", isDirectory: true)
    private static let fakeScratch = URL(fileURLWithPath: "/tmp/mmo-fake-scratch", isDirectory: true)

    static func testAllowedCommandArguments() async throws {
        try expectEqual(
            try CLICommand.profile.buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch),
            ["profile", "--json"]
        )
        try expectEqual(
            try CLICommand.memory.buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch),
            ["memory", "--json"]
        )
        try expectEqual(
            try CLICommand.processes.buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch),
            ["processes", "--json"]
        )
        try expectEqual(
            try CLICommand.services(domain: "gui/501").buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch),
            ["services", "--domain", "gui/501", "--json"]
        )
        try expectEqual(
            try CLICommand.planPreview().buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch),
            ["plan", "--dry-run", "--json"]
        )
        let key = ServiceKey(domain: "gui/501", label: "com.example.agent")
        try expectEqual(
            try CLICommand.explain(key).buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch),
            ["explain", "gui/501", "com.example.agent", "--json"]
        )
    }

    static func testExplainRejectsUnsafeDomainAndLabel() async throws {
        try expect(!CLICommand.isValidDomain("gui/501; rm -rf /"))
        try expect(!CLICommand.isValidDomain("user/501"))
        try expect(CLICommand.isValidDomain("system"))
        try expect(CLICommand.isValidDomain("gui/501"))

        try expect(!CLICommand.isValidLabel("-flag"))
        try expect(!CLICommand.isValidLabel("bad label"))
        try expect(!CLICommand.isValidLabel("bad;label"))
        try expect(CLICommand.isValidLabel("com.google.GoogleUpdater.wake"))

        let badKey = ServiceKey(domain: "gui/501", label: "-leading-dash")
        try expectThrows {
            try CLICommand.explain(badKey).buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch)
        }
    }

    static func testCollectRejectsDirectoryInsideCLI() async throws {
        let inside = fakeCLI.appendingPathComponent("logs", isDirectory: true)
        try expectThrows {
            try CLICommand.collect(logDir: inside).buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch)
        }
    }

    static func testAdmissionRejectsInputOutsideScratch() async throws {
        let outside = URL(fileURLWithPath: "/tmp/other.json")
        try expectThrows {
            try CLICommand.admission(inputFile: outside).buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch)
        }
    }

    static func testExplainRequiresObservedServiceKey() async throws {
        let bridge = CLIBridge(location: .package(fakeCLI), scratchDirectory: fakeScratch)
        let key = ServiceKey(domain: "gui/501", label: "com.example.unobserved")
        do {
            _ = try await bridge.fetchExplain(for: key)
            throw TestFailure(message: "Expected unregisteredServiceKey error", file: #file, line: #line)
        } catch let error as CLICommandError {
            try expectEqual(error, .unregisteredServiceKey(key))
        }
    }

    static func testSpawnProcessTimeoutEnforced() async throws {
        let result = try await CLIBridge.spawnProcess(
            executableURL: URL(fileURLWithPath: "/bin/sleep"),
            arguments: ["5"],
            currentDirectoryURL: URL(fileURLWithPath: "/tmp"),
            timeoutSeconds: 0.3,
            subcommand: "sleep-test"
        )
        try expect(result.timedOut)
        try expectNil(result.exitCode)
        try expect(result.elapsedSeconds < 2.0)
    }

    // MARK: - estimate, admit, apply

    private static func arguments(_ command: CLICommand) throws -> [String] {
        try command.buildArguments(codeRoot: fakeCLI, scratchDirectory: fakeScratch)
    }

    static func testEstimateAndAdmitArguments() async throws {
        let window = fakeScratch.appendingPathComponent("measure-full.json")
        let input = window.resolvingSymlinksInPath().path
        try expectEqual(try arguments(.estimate(model: "qwen3.5:4b")), ["estimate", "qwen3.5:4b", "--json"])
        try expectEqual(
            try arguments(.estimate(model: "user/name:tag", contextTokens: 8192)),
            ["estimate", "user/name:tag", "--context", "8192", "--json"]
        )
        try expectEqual(try arguments(.admit(inputFile: window)), ["admit", "--input", input, "--json"])
        try expectEqual(
            try arguments(.admit(model: "qwen3.5:4b", contextTokens: 4096, inputFile: window)),
            ["admit", "qwen3.5:4b", "--context", "4096", "--input", input, "--json"]
        )
        try expectEqual(
            try arguments(.measureFull), ["measure", "--samples", "61", "--interval", "10", "--json"]
        )
        for bad in ["--policy", "", "a b", "../x", "a/b/c/d", "a:b:c", "a;b", "a\n"] {
            try expect(!CLICommand.isValidModel(bad), "accepted model \(bad)")
            try expectThrows { try arguments(.estimate(model: bad)) }
        }
        try expectThrows { try arguments(.estimate(model: "a:b", contextTokens: 0)) }
        try expectThrows { try arguments(.admit(inputFile: URL(fileURLWithPath: "/tmp/other.json"))) }
        for command in [CLICommand.measureFull, .estimate(model: "a:b"), .admit(inputFile: window), .planPreview()] {
            try expect(!command.changesSystem)
        }
    }

    private static let token = "00000000-0000000000000000000a"

    static func testApplyArgumentsNeedTokenAndOutsideJournal() async throws {
        let journal = URL(fileURLWithPath: "/tmp/mmo-fake-logs/changes.jsonl")
        let path = journal.resolvingSymlinksInPath().path
        let command = CLICommand.planApply(token: token, keep: ["b.label", "a.label"], journal: journal)
        try expect(command.changesSystem)
        try expectEqual(try arguments(command), [
            "plan", "--apply", "--yes", "--token", token, "--journal", path,
            "--keep", "a.label", "--keep", "b.label", "--json",
        ])
        try expectEqual(
            try arguments(.planPreview(keep: ["a.label"])),
            ["plan", "--dry-run", "--keep", "a.label", "--json"]
        )
        for bad in ["", "--yes", "6b2528f2", token + "0", token.uppercased(), token + "\n"] {
            try expectThrows { try arguments(.planApply(token: bad, keep: [], journal: journal)) }
        }
        try expectThrows { try arguments(.planApply(token: token, keep: ["-x"], journal: journal)) }
        for place in [fakeCLI.appendingPathComponent("changes.jsonl"), URL(fileURLWithPath: "/tmp/x.txt")] {
            try expectThrows { try arguments(.planApply(token: token, keep: [], journal: place)) }
        }
    }

    // MARK: - Where the CLI is

    private static func temporaryFolder() throws -> URL {
        let folder = FileManager.default.temporaryDirectory
            .appendingPathComponent("mmo-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.resolvingSymlinksInPath()
    }

    private static func addPackage(to folder: URL) throws {
        let package = folder.appendingPathComponent("mmo", isDirectory: true)
        try FileManager.default.createDirectory(at: package, withIntermediateDirectories: true)
        try Data().write(to: package.appendingPathComponent("__main__.py"))
    }

    static func testLocatorLooksOnlyAtNamedPlaces() async throws {
        let root = try temporaryFolder()
        defer { try? FileManager.default.removeItem(at: root) }
        let checkout = root.appendingPathComponent("checkout", isDirectory: true)
        let sources = checkout.appendingPathComponent("src", isDirectory: true)
        try addPackage(to: sources)
        let resources = root.appendingPathComponent("Resources", isDirectory: true)
        let program = root.appendingPathComponent("mmo-program")
        try Data("#!/bin/sh\n".utf8).write(to: program)

        // Nothing given and nothing in the bundle: an error, no search for a checkout.
        try expectThrows { try CLILocator.resolve(settingsPath: nil, bundleResources: resources, environment: [:]) }
        try expectThrows { try CLILocator.resolve(settingsPath: "", bundleResources: nil, environment: [:]) }

        let builtIn = resources.appendingPathComponent(CLILocator.bundleFolder, isDirectory: true)
        try addPackage(to: builtIn)
        let bundled = try CLILocator.resolve(settingsPath: nil, bundleResources: resources, environment: [:])
        try expectEqual(bundled.codeRoot.path, builtIn.path)

        // A chosen path wins; a broken one is an error and not a silent fallback to the bundle.
        try expectThrows {  // not executable yet
            try CLILocator.resolve(settingsPath: program.path, bundleResources: resources, environment: [:])
        }
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: program.path)
        try expectEqual(
            try CLILocator.resolve(settingsPath: program.path, bundleResources: resources, environment: [:]),
            .executable(program)
        )
        let chosen = try CLILocator.resolve(
            settingsPath: checkout.path, bundleResources: resources, environment: [:])
        try expectEqual(chosen.codeRoot.path, sources.path)
        for bad in [root.path, root.path + "/missing", "relative/mmo"] {
            try expectThrows {
                try CLILocator.resolve(settingsPath: bad, bundleResources: resources, environment: [:])
            }
        }

        // MMO_REPO is an explicit switch for development.
        let developer = try CLILocator.resolve(
            settingsPath: program.path, bundleResources: resources, environment: ["MMO_REPO": checkout.path])
        try expectEqual(developer.codeRoot.path, sources.path)
        try expectThrows {
            try CLILocator.resolve(
                settingsPath: program.path, bundleResources: resources, environment: ["MMO_REPO": root.path])
        }
    }

    // MARK: - Bridge against a fake CLI (a script that prints fixtures, no system calls)

    /// The script ends with `exit_code` of the fixture, as the CLI does, unless `exits` names
    /// another code for the command.
    private static func withFakeCLI(
        plan: String? = nil,
        admit: String = "admit.json",
        exits: [String: Int] = [:],
        _ body: (CLIBridge, URL) async throws -> Void
    ) async throws {
        let root = try temporaryFolder()
        defer { try? FileManager.default.removeItem(at: root) }
        for name in ["plan.json", "plan-apply.json", "measure.json", "admission.json", "admit.json"] {
            var data = try ModelDecodingTests.fixtureData(name == "admit.json" ? admit : name)
            if name == "plan.json", let plan { data = Data(plan.utf8) }
            try data.write(to: root.appendingPathComponent(name))
            let object = try unwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
            let command = String(name.dropLast(".json".count))
            let code = try exits[command] ?? unwrap(object["exit_code"] as? Int)
            try Data("\(code)".utf8).write(to: root.appendingPathComponent("\(command).exit"))
        }
        let calls = root.appendingPathComponent("calls.txt")
        let program = root.appendingPathComponent("mmo")
        let script = """
        #!/bin/sh
        echo "$*" >> '\(calls.path)'
        case "$1 $2" in
          "plan --apply") name=plan-apply ;;
          *) name="$1" ;;
        esac
        cat '\(root.path)/'"$name.json"
        exit "$(cat '\(root.path)/'"$name.exit")"
        """
        try Data(script.utf8).write(to: program)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: program.path)
        let bridge = CLIBridge(
            location: .executable(program),
            changeJournal: URL(fileURLWithPath: "/tmp/mmo-fake-logs/changes.jsonl"),
            scratchDirectory: root.appendingPathComponent("scratch", isDirectory: true)
        )
        try await body(bridge, calls)
    }

    private static func lines(_ file: URL) -> [String] {
        (try? String(contentsOf: file, encoding: .utf8))?.split(separator: "\n").map(String.init) ?? []
    }

    static func testApplySendsExactlyTheConfirmedPreview() async throws {
        try await withFakeCLI { bridge, calls in
            let preview = try await bridge.fetchPlanPreview(keep: ["com.vendor.other"])
            let result = try await bridge.applyPlan(preview)
            try expectEqual(result.data?.changed, 2)
            let journal = URL(fileURLWithPath: "/tmp/mmo-fake-logs/changes.jsonl").resolvingSymlinksInPath().path
            try expectEqual(lines(calls), [
                "plan --dry-run --keep com.vendor.other --json",
                "plan --apply --yes --token \(token) --journal \(journal) --json",
            ])
        }
    }

    static func testApplyWithoutTokenNeverStartsTheCLI() async throws {
        let text = String(decoding: try ModelDecodingTests.fixtureData("plan.json"), as: UTF8.self)
        let start = try unwrap(text.range(of: "\"confirmation\": {"))
        let end = try unwrap(text.range(of: "}", range: start.upperBound..<text.endIndex))
        let locked = text.replacingCharacters(in: start.lowerBound..<end.upperBound, with: "\"confirmation\": null")
        try await withFakeCLI(plan: locked) { bridge, calls in
            let preview = try await bridge.fetchPlanPreview()
            try expect(preview.usableConfirmation() == nil)
            do {
                _ = try await bridge.applyPlan(preview)
                throw TestFailure(message: "Applied without a token", file: #file, line: #line)
            } catch CLIBridgeError.previewWithoutToken {}
            try expectEqual(lines(calls), ["plan --dry-run --json"])
        }
    }

    static func testFullWindowIsJudgedByAdmissionAndAdmit() async throws {
        try await withFakeCLI { bridge, calls in
            let result = try await bridge.runFullWindow()
            try expectEqual(result.admission.data?.decision, "UNKNOWN")
            try expectEqual(result.admit.data?.freeMemory?.consumers.first?.name, "Google Chrome")
            let ran = lines(calls)
            try expectEqual(ran.first, "measure --samples 61 --interval 10 --json")
            try expect(ran[1].hasPrefix("admission --input ") && ran[1].hasSuffix("measure-full.json --json"))
            try expect(ran[2].hasPrefix("admit --input ") && ran[2].hasSuffix("measure-full.json --json"))
            try expectEqual(ran.count, 3)
        }
    }

    static func testFullWindowPassesModelAndContext() async throws {
        try await withFakeCLI { bridge, calls in
            let target = AdmitTarget.default
            let result = try await bridge.runFullWindow(
                model: target.model,
                contextTokens: target.contextTokens
            )
            try expectEqual(result.admission.data?.decision, "UNKNOWN")
            try expectEqual(result.admit.data?.model, "qwen3.5:4b")
            let ran = lines(calls)
            try expectEqual(ran.count, 3)
            try expectEqual(ran[0], "measure --samples 61 --interval 10 --json")
            try expect(ran[1].hasPrefix("admission --input ") && ran[1].hasSuffix("measure-full.json --json"))
            try expect(
                ran[2].hasPrefix("admit qwen3.5:4b --context 4096 --input ")
                    && ran[2].hasSuffix("measure-full.json --json"),
                "Unexpected admit invocation: \(ran[2])"
            )
        }
    }

    private static func expectMismatch<T>(
        _ subcommand: String, process: Int, json: Int, _ body: () async throws -> T
    ) async throws {
        do {
            _ = try await body()
        } catch CLIBridgeError.exitCodeMismatch(let sub, let actual, let named) {
            try expectEqual(sub, subcommand)
            try expectEqual(actual, process)
            try expectEqual(named, json)
            return
        }
        throw TestFailure(message: "Used the answer of \(subcommand)", file: #file, line: #line)
    }

    static func testExitCodeOfTheProcessMustMatchTheJSON() async throws {
        // ALLOW in the JSON of a process that failed: no answer at all.
        try await withFakeCLI(admit: "admit-allow.json", exits: ["admit": 1]) { bridge, _ in
            try await expectMismatch("admit", process: 1, json: 0) {
                try await bridge.runFullWindow(model: "qwen3.5:4b", contextTokens: 4096)
            }
        }
        // A window of a failed measure is not saved and not judged.
        try await withFakeCLI(exits: ["measure": 0]) { bridge, calls in
            try await expectMismatch("measure", process: 0, json: 3) { try await bridge.runFullWindow() }
            try expectEqual(lines(calls).count, 1)
        }
        // A preview with a token from a failed process never reaches Apply.
        try await withFakeCLI(exits: ["plan": 5]) { bridge, _ in
            try await expectMismatch("plan", process: 5, json: 0) { try await bridge.fetchPlanPreview() }
        }
    }

    static func testApplyWithAnotherExitCodeIsNotReportedAsDone() async throws {
        try await withFakeCLI(exits: ["plan-apply": 1]) { bridge, _ in
            let preview = try await bridge.fetchPlanPreview()
            try await expectMismatch("plan", process: 1, json: 0) { try await bridge.applyPlan(preview) }
        }
    }

    static func testKilledProcessIsNotACodeOfTheCLI() async throws {
        // Signal 3 (SIGQUIT) must not look like exit code 3 (partial).
        let result = try await CLIBridge.spawnProcess(
            executableURL: URL(fileURLWithPath: "/bin/sh"),
            arguments: ["-c", "kill -QUIT $$"],
            currentDirectoryURL: URL(fileURLWithPath: "/tmp"),
            timeoutSeconds: 10,
            subcommand: "signal-test"
        )
        try expect(!result.timedOut)
        try expectEqual(result.exitCode, 131)
    }

    static func testAllowNeedsTheWholeChain() async throws {
        try await withFakeCLI(admit: "admit-allow.json") { bridge, _ in
            let result = try await bridge.runFullWindow(model: "qwen3.5:4b", contextTokens: 4096)
            try expect(result.admit.raw.isOK && result.admit.admissionPermits())
        }
        try await withFakeCLI { bridge, _ in  // DEFER also ends with code 0
            let result = try await bridge.runFullWindow(model: "qwen3.5:4b", contextTokens: 4096)
            try expect(result.admit.raw.isOK && !result.admit.admissionPermits())
        }
    }

    static func testFullWindowRejectsUnsafeModelBeforeMeasure() async throws {
        try await withFakeCLI { bridge, calls in
            do {
                _ = try await bridge.runFullWindow(model: "../evil", contextTokens: 4096)
                throw TestFailure(message: "Expected invalidModel error", file: #file, line: #line)
            } catch CLICommandError.invalidModel("../evil") {}

            do {
                _ = try await bridge.runFullWindow(model: "qwen3.5:4b", contextTokens: 0)
                throw TestFailure(message: "Expected invalidContext error", file: #file, line: #line)
            } catch CLICommandError.invalidContext(0) {}

            try expectEqual(lines(calls), [])
        }
    }

    static func testAdmitTargetResolutionAndValidation() async throws {
        try expectEqual(
            try AdmitTarget.resolve(storedModel: nil, storedContext: nil),
            AdmitTarget(model: "qwen3.5:4b", contextTokens: 4096)
        )
        try expectEqual(
            try AdmitTarget.resolve(storedModel: "", storedContext: "4096"),
            .conditionsOnly
        )
        try expectEqual(
            try AdmitTarget.resolve(storedModel: "   ", storedContext: "4096"),
            .conditionsOnly
        )
        try expectEqual(
            try AdmitTarget.resolve(storedModel: "user/name:tag", storedContext: "8192"),
            AdmitTarget(model: "user/name:tag", contextTokens: 8192)
        )
        try expectEqual(
            try AdmitTarget.resolve(storedModel: "qwen3.5:4b", storedContext: ""),
            AdmitTarget(model: "qwen3.5:4b", contextTokens: nil)
        )
        for badModel in ["--policy", "../x", "a;b", "a b"] {
            try expectThrows {
                try AdmitTarget.resolve(storedModel: badModel, storedContext: "4096")
            }
        }
        for badContext in ["0", "-1", "abc", "100000001"] {
            try expectThrows {
                try AdmitTarget.resolve(storedModel: "qwen3.5:4b", storedContext: badContext)
            }
        }
    }

    static func testPreviewFixtureRequiresExplicitEnvironmentOptIn() async throws {
        let previewArgs = ["MMOApp", "--preview", "plan-dark", "--fixture-defer"]
        // Flags alone never enable preview fixtures without the explicit environment variable.
        try expect(!PreviewFixtureMode.isEnabled(arguments: previewArgs, environment: [:]))
        try expect(!PreviewFixtureMode.isEnabled(
            arguments: previewArgs,
            environment: [PreviewFixtureMode.environmentVariable: "0"]
        ))
        // Env var alone without preview flags does not enable preview fixtures either.
        try expect(!PreviewFixtureMode.isEnabled(
            arguments: ["MMOApp"],
            environment: [PreviewFixtureMode.environmentVariable: "1"]
        ))
        try expect(PreviewFixtureMode.isEnabled(
            arguments: previewArgs,
            environment: [PreviewFixtureMode.environmentVariable: "1"]
        ))

        do {
            _ = try FullWindowResult.deferPreview(environment: [:])
            throw TestFailure(message: "Expected PreviewFixtureError.disabled", file: #file, line: #line)
        } catch let error as PreviewFixtureError {
            try expectEqual(error, .disabled)
        }
    }

    static func testRealPlanPreviewPathDoesNotFakeOutputAndLocksOnFailure() async throws {
        // 1. Real CLI failure (e.g., broken/missing output) throws instead of returning fake launchctl/plan data.
        let root = try temporaryFolder()
        defer { try? FileManager.default.removeItem(at: root) }
        let calls = root.appendingPathComponent("calls.txt")
        let failingCLI = root.appendingPathComponent("mmo-failing")
        let failingScript = """
        #!/bin/sh
        echo "$*" >> '\(calls.path)'
        echo "launchctl print-disabled failed" >&2
        exit 5
        """
        try Data(failingScript.utf8).write(to: failingCLI)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: failingCLI.path)

        let failingBridge = CLIBridge(
            location: .executable(failingCLI),
            changeJournal: URL(fileURLWithPath: "/tmp/mmo-fake-logs/changes.jsonl"),
            scratchDirectory: root.appendingPathComponent("scratch", isDirectory: true)
        )
        var capturedError: String?
        do {
            _ = try await failingBridge.fetchPlanPreview()
            throw TestFailure(message: "Expected decodingFailed when CLI fails", file: #file, line: #line)
        } catch let error as CLIBridgeError {
            capturedError = error.localizedDescription
        }
        // Only read-only `plan --dry-run --json` was attempted; never `--apply`.
        try expectEqual(lines(calls), ["plan --dry-run --json"])
        let failedState = PlanPreviewState(plan: nil, error: capturedError, isLoading: false)
        try expect(!failedState.hasConfirmablePreview())
        let idle = FullWindowGate(isRunningFullWindow: false, isChangingPlan: false)
        try expect(!idle.canApply(failedState))
        try expect(failedState.isPlanUnavailable)
        try expect(failedState.unavailableSummary?.hasPrefix("Plan unavailable:") == true)

        // 2. CLI returns an envelope with data: null (e.g., exit 5 error envelope) -> Apply stays locked.
        let noDataPlan = """
        {
          "schema_version": 1,
          "command": "plan",
          "status": "error",
          "exit_code": 5,
          "collected_at": "2026-12-29T10:00:00.000Z",
          "build": "25G450",
          "samples": 1,
          "window_s": 0,
          "data": null,
          "warnings": [],
          "errors": [{"code": "inventory_failed", "field": "gui/501", "message": "launchctl unavailable"}]
        }
        """
        try await withFakeCLI(plan: noDataPlan) { bridge, fakeCalls in
            let result = try await bridge.fetchPlanPreview()
            try expectEqual(lines(fakeCalls), ["plan --dry-run --json"])
            try expectNil(result.data)
            try expectNil(result.usableConfirmation())
            let state = PlanPreviewState(plan: result.envelope, error: nil, isLoading: false)
            try expect(!state.hasConfirmablePreview())
            try expect(!idle.canApply(state))
            try expect(state.isPlanUnavailable)
            try expectEqual(state.unavailableSummary, "Plan unavailable: inventory_failed: launchctl unavailable")
        }
    }
}
