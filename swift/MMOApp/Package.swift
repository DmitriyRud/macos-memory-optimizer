// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "MMOApp",
    platforms: [
        .macOS(.v14),
    ],
    products: [
        .library(name: "MMOCore", targets: ["MMOCore"]),
        .executable(name: "MMOApp", targets: ["MMOApp"]),
    ],
    targets: [
        .target(
            name: "MMOCore",
            path: "Sources/MMOCore"
        ),
        .executableTarget(
            name: "MMOApp",
            dependencies: ["MMOCore"],
            path: "Sources/MMOApp",
            resources: [
                .process("Resources"),
            ]
        ),
        // Executable test harness so unit tests run with Command Line Tools alone
        // (no full Xcode.app / XCTest.framework required).
        .executableTarget(
            name: "MMOCoreTests",
            dependencies: ["MMOCore"],
            path: "Tests/MMOCoreTests",
            resources: [
                .copy("Fixtures"),
            ]
        ),
    ]
)
