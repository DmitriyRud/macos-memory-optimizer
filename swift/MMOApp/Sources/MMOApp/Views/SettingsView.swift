import SwiftUI

struct SettingsView: View {
    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m

    var body: some View {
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
        .font(textSize.font(size: 13))
        .padding(24)
        .frame(minWidth: min(round(320 * textSize.scale), ScreenBounds.maxPopoverWidth))
        .fixedSize()
    }

    private func move(by offset: Int) {
        let sizes = TextSize.allCases
        guard let index = sizes.firstIndex(of: textSize),
              sizes.indices.contains(index + offset) else { return }
        textSize = sizes[index + offset]
    }
}
