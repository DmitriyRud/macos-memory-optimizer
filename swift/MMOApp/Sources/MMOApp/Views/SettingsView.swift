import AppKit
import MMOCore
import SwiftUI

struct SettingsView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    @AppStorage(CLILocator.settingsKey) private var cliPath: String = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 12) {
                Text("Text size")
                Spacer(minLength: 16)
                Button("−") { move(by: -1) }
                    .accessibilityLabel("Decrease text size")
                    .disabled(textSize == .xs)
                Text(textSize.rawValue)
                    .font(textSize.font(size: 14, weight: .semibold))
                    .frame(minWidth: round(32 * textSize.scale))
                Button("+") { move(by: 1) }
                    .accessibilityLabel("Increase text size")
                    .disabled(textSize == .xl)
            }

            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Text("mmo CLI")
                    Spacer(minLength: 16)
                    Button("Choose…", action: chooseCLI)
                    Button("Use built-in") { cliPath = "" }
                        .disabled(cliPath.isEmpty)
                }
                Text(cliPath.isEmpty ? "Built-in copy" : cliPath)
                    .font(textSize.font(size: 11, design: .monospaced))
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .textSelection(.enabled)
                Text(cliStatus)
                    .font(textSize.font(size: 11))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .font(textSize.font(size: 13))
        .padding(24)
        .frame(width: min(round(380 * textSize.scale), ScreenBounds.maxPopoverWidth))
        .fixedSize()
    }

    private var cliStatus: String {
        do {
            _ = try CLILocator.resolve(settingsPath: cliPath)
            return "Found. Used from the next refresh."
        } catch {
            return error.localizedDescription
        }
    }

    private func chooseCLI() {
        let panel = NSOpenPanel()
        panel.message = "Choose the installed mmo program or a folder that contains src/mmo"
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.showsHiddenFiles = true
        if panel.runModal() == .OK, let url = panel.url {
            cliPath = url.path
        }
    }

    private func move(by offset: Int) {
        let sizes = TextSize.allCases
        guard let index = sizes.firstIndex(of: textSize),
              sizes.indices.contains(index + offset) else { return }
        textSize = sizes[index + offset]
    }
}
