import AppKit
import MMOCore
import SwiftUI

struct AboutView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    private let logo: NSImage? = AboutView.loadLogo()

    /// Logo A (AppIcon-1024.png): app bundle first, SwiftPM resource bundle as fallback.
    private static func loadLogo() -> NSImage? {
        let url = Bundle.main.url(forResource: "AppIcon-1024", withExtension: "png")
            ?? Bundle.module.url(forResource: "AppIcon-1024", withExtension: "png")
        return url.flatMap { NSImage(contentsOf: $0) }
    }

    var body: some View {
        VStack(spacing: 16) {
            if let logo {
                Image(nsImage: logo)
                    .resizable()
                    .interpolation(.high)
                    .aspectRatio(contentMode: .fit)
                    .frame(width: 84, height: 84)
                    .accessibilityHidden(true)
            }

            VStack(spacing: 4) {
                Text("macOS Memory Optimizer").font(textSize.font(size: 26, weight: .bold))
                Text("Version \(appVersion)").foregroundStyle(.secondary)
            }

            VStack(spacing: 4) {
                Text("Diagnostics for macOS memory pressure.")
                Text("mmo does not clean memory and changes nothing without your confirmation.")
            }

            HStack(spacing: 20) {
                Link("methodgrain.dev", destination: URL(string: "https://methodgrain.dev")!)
                Link("GitHub", destination: URL(string: "https://github.com/DmitriyRud/macos-memory-optimizer")!)
            }
            .environment(\.openURL, OpenURLAction { url in
                NSWorkspace.shared.open(url) ? .handled : .discarded
            })

            Text("© 2026 Dmitriy Rudakov")
                .font(textSize.font(size: 10))
                .foregroundStyle(.secondary)
        }
        .font(textSize.font(size: 13))
        .fixedSize()
        .padding(28)
    }
}
