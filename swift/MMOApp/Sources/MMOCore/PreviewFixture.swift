import Foundation

public enum PreviewFixtureError: Error, LocalizedError, Equatable, Sendable {
    case disabled

    public var errorDescription: String? {
        "Preview fixture mode is disabled unless \(PreviewFixtureMode.environmentVariable)=1 is set"
    }
}

/// Explicit environment gate for developer-only preview fixtures.
/// Never active in the real app path unless `MMO_ALLOW_PREVIEW_FIXTURE=1` is set alongside CLI flags.
public enum PreviewFixtureMode {
    public static let environmentVariable = "MMO_ALLOW_PREVIEW_FIXTURE"

    public static func isEnabled(
        arguments: [String] = CommandLine.arguments,
        environment: [String: String] = ProcessInfo.processInfo.environment
    ) -> Bool {
        environment[environmentVariable] == "1"
            && arguments.contains("--preview")
            && arguments.contains("--fixture-defer")
    }
}

extension FullWindowResult {
    /// Developer preview using the checkout's existing model estimate.
    /// Refuses to run unless `MMO_ALLOW_PREVIEW_FIXTURE=1` is explicitly present in `environment`.
    package static func deferPreview(
        environment: [String: String] = ProcessInfo.processInfo.environment
    ) throws -> Self {
        guard environment[PreviewFixtureMode.environmentVariable] == "1" else {
            throw PreviewFixtureError.disabled
        }
        let date = Date().ISO8601Format()
        let stable = Data("""
        {"schema_version":1,"command":"admission","status":"ok","exit_code":0,
         "collected_at":"\(date)","build":"25G342","samples":61,"window_s":600,
         "data":{"decision":"ALLOW","reason":"STABLE","window_valid":true,"problems":[],
                 "pressure_levels":[1],"trends":{},"policy":"M2","limitations":[],"source":"fresh_window"},
         "warnings":[],"errors":[]}
        """.utf8)
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../Tests/MMOCoreTests/Fixtures/admit.json")
        var json = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any]
        var data = json?["data"] as? [String: Any]
        data?["evidence_class"] = "measured"
        json?["data"] = data
        json?["collected_at"] = date
        func decode<T>(_ bytes: Data) throws -> CLIDecodedResult<T> {
            let envelope = try JSONDecoder().decode(Envelope<T>.self, from: bytes)
            return .init(envelope: envelope, raw: .init(subcommand: envelope.command ?? "preview",
                exitCode: 0, timedOut: false, stdout: bytes, stderr: "", elapsedSeconds: 0))
        }
        return try .init(admission: decode(stable), admit: decode(JSONSerialization.data(withJSONObject: json ?? [:])))
    }
}
