import Foundation

/// Where the `mmo` CLI is: an installed program or the Python package inside the app bundle.
public enum CLILocation: Sendable, Equatable {
    /// An installed `mmo` program, started directly.
    case executable(URL)
    /// A folder that holds the Python package `mmo`, started as `python3 -m mmo`.
    case package(URL)

    /// Arguments that come before the subcommand.
    var argumentPrefix: [String] {
        switch self {
        case .executable: return []
        case .package: return ["-m", "mmo"]
        }
    }

    /// The folder of the program. Logs and journals must never be written into it.
    public var codeRoot: URL {
        switch self {
        case .executable(let url): return url.deletingLastPathComponent()
        case .package(let url): return url
        }
    }
}

/// Finds the CLI without searching the disk: only the places named here are looked at.
///
/// 1. `MMO_REPO`: a source checkout, for development only and only when set explicitly.
/// 2. The path chosen in Settings.
/// 3. The copy inside the app bundle (`Contents/Resources/mmo-cli`, see `make-app.sh`).
///
/// A path that was given but does not work is an error: the app never silently falls back
/// to another copy of the CLI.
public enum CLILocator {
    public static let settingsKey = "cliPath"
    public static let bundleFolder = "mmo-cli"

    public static func resolve(
        settingsPath: String? = UserDefaults.standard.string(forKey: settingsKey),
        bundleResources: URL? = Bundle.main.resourceURL,
        environment: [String: String] = ProcessInfo.processInfo.environment
    ) throws -> CLILocation {
        if let repo = environment["MMO_REPO"], !repo.isEmpty {
            guard let found = checkout(at: url(repo)) else {
                throw CLIBridgeError.cliNotFound("no src/mmo in the folder from MMO_REPO")
            }
            return found
        }
        if let path = settingsPath?.trimmingCharacters(in: .whitespacesAndNewlines), !path.isEmpty {
            guard let found = chosen(path) else {
                throw CLIBridgeError.cliNotFound(
                    "the path in Settings is neither an mmo program nor a folder with src/mmo")
            }
            return found
        }
        if let folder = bundleResources?.appendingPathComponent(bundleFolder, isDirectory: true),
           hasPackage(folder) {
            return .package(folder.standardizedFileURL)
        }
        throw CLIBridgeError.cliNotFound(
            "this copy of the app has no built-in CLI; choose the mmo program in Settings")
    }

    /// The location for a path typed or picked in Settings, or nil when it is not usable.
    public static func chosen(_ path: String) -> CLILocation? {
        let target = url(path)
        guard (path as NSString).expandingTildeInPath.hasPrefix("/") else { return nil }
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: target.path, isDirectory: &isDirectory) else {
            return nil
        }
        if isDirectory.boolValue { return checkout(at: target) }
        return FileManager.default.isExecutableFile(atPath: target.path) ? .executable(target) : nil
    }

    private static func url(_ path: String) -> URL {
        URL(fileURLWithPath: (path as NSString).expandingTildeInPath).standardizedFileURL
    }

    private static func checkout(at root: URL) -> CLILocation? {
        let sources = root.appendingPathComponent("src", isDirectory: true)
        return hasPackage(sources) ? .package(sources.standardizedFileURL) : nil
    }

    private static func hasPackage(_ folder: URL) -> Bool {
        FileManager.default.fileExists(
            atPath: folder.appendingPathComponent("mmo/__main__.py").path)
    }
}
