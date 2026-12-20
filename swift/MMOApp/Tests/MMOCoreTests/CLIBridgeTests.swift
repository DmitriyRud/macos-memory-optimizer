import Foundation
import MMOCore

enum CLIBridgeTests {
    static let allTests: [(String, @Sendable () async throws -> Void)] = [
        ("CLIBridgeTests.testAllowedCommandArguments", testAllowedCommandArguments),
        ("CLIBridgeTests.testExplainRejectsUnsafeDomainAndLabel", testExplainRejectsUnsafeDomainAndLabel),
        ("CLIBridgeTests.testCollectRejectsDirectoryInsideRepo", testCollectRejectsDirectoryInsideRepo),
        ("CLIBridgeTests.testAdmissionRejectsInputOutsideScratch", testAdmissionRejectsInputOutsideScratch),
        ("CLIBridgeTests.testExplainRequiresObservedServiceKey", testExplainRequiresObservedServiceKey),
        ("CLIBridgeTests.testSpawnProcessTimeoutEnforced", testSpawnProcessTimeoutEnforced),
    ]

    private static let fakeRepo = URL(fileURLWithPath: "/tmp/mmo-fake-repo", isDirectory: true)
    private static let fakeScratch = URL(fileURLWithPath: "/tmp/mmo-fake-scratch", isDirectory: true)

    static func testAllowedCommandArguments() async throws {
        try expectEqual(
            try CLICommand.profile.buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch),
            ["-m", "mmo", "profile", "--json"]
        )
        try expectEqual(
            try CLICommand.memory.buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch),
            ["-m", "mmo", "memory", "--json"]
        )
        try expectEqual(
            try CLICommand.processes.buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch),
            ["-m", "mmo", "processes", "--json"]
        )
        try expectEqual(
            try CLICommand.services(domain: "gui/501").buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch),
            ["-m", "mmo", "services", "--domain", "gui/501", "--json"]
        )
        try expectEqual(
            try CLICommand.planDryRun.buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch),
            ["-m", "mmo", "plan", "--dry-run", "--json"]
        )
        let key = ServiceKey(domain: "gui/501", label: "com.example.agent")
        try expectEqual(
            try CLICommand.explain(key).buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch),
            ["-m", "mmo", "explain", "gui/501", "com.example.agent", "--json"]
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
            try CLICommand.explain(badKey).buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch)
        }
    }

    static func testCollectRejectsDirectoryInsideRepo() async throws {
        let inside = fakeRepo.appendingPathComponent("logs", isDirectory: true)
        try expectThrows {
            try CLICommand.collect(logDir: inside).buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch)
        }
    }

    static func testAdmissionRejectsInputOutsideScratch() async throws {
        let outside = URL(fileURLWithPath: "/tmp/other.json")
        try expectThrows {
            try CLICommand.admission(inputFile: outside).buildArguments(repoRoot: fakeRepo, scratchDirectory: fakeScratch)
        }
    }

    static func testExplainRequiresObservedServiceKey() async throws {
        let bridge = CLIBridge(repoRoot: fakeRepo, scratchDirectory: fakeScratch)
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
}
