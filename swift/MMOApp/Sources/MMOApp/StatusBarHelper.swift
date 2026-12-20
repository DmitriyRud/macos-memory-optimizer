import AppKit
import Observation
import SwiftUI
import MMOCore

/// Renders a crisp non-template NSImage for the macOS menu bar status item (`● mmo · NORMAL 79%`).
@MainActor
public enum StatusBarHelper {
    public static func makeStatusImage(
        pressureState: String,
        pressureLevel: Int?,
        memorystatusPercent: Int?
    ) -> NSImage {
        let dotColor: NSColor = switch pressureLevel {
        case 1: NSColor(srgbRed: 0.188, green: 0.820, blue: 0.345, alpha: 1.0) // #30d158
        case 2: NSColor(srgbRed: 1.000, green: 0.624, blue: 0.039, alpha: 1.0) // #ff9f0a
        case 4: NSColor(srgbRed: 1.000, green: 0.271, blue: 0.227, alpha: 1.0) // #ff453a
        default: NSColor(srgbRed: 0.655, green: 0.545, blue: 0.980, alpha: 1.0) // #a78bfa
        }

        let pctPart = memorystatusPercent.map { " \($0)%" } ?? ""
        let label = "mmo · \(pressureState)\(pctPart)"
        let font = NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold)
        let attrs: [NSAttributedString.Key: Any] = [
            .font: font,
            .foregroundColor: NSColor.labelColor,
        ]
        let textSize = (label as NSString).size(withAttributes: attrs)
        let dotSize: CGFloat = 7
        let gap: CGFloat = 5
        let paddingX: CGFloat = 4
        let height: CGFloat = 20
        let width = ceil(paddingX + dotSize + gap + textSize.width + paddingX)

        let image = NSImage(size: NSSize(width: width, height: height), flipped: false) { _ in
            let dotY = (height - dotSize) / 2.0
            let dotRect = NSRect(x: paddingX, y: dotY, width: dotSize, height: dotSize)
            dotColor.setFill()
            NSBezierPath(ovalIn: dotRect).fill()

            let textY = (height - textSize.height) / 2.0
            (label as NSString).draw(
                at: NSPoint(x: paddingX + dotSize + gap, y: textY),
                withAttributes: attrs
            )
            return true
        }
        image.isTemplate = false
        return image
    }

}

/// Owns the menu bar `NSStatusItem`. Left click toggles the popover (`NSPopover`, transient);
/// right click shows an `NSMenu` with Settings… and Quit. Replaces `MenuBarExtra`, which cannot
/// tell the two clicks apart.
@MainActor
final class StatusItemController: NSObject {
    private let statusItem: NSStatusItem
    private let popover = NSPopover()
    private let menu = NSMenu()
    private let renderImage: () -> NSImage
    private let onOpenSettings: () -> Void

    init(
        popoverContent: AnyView,
        renderImage: @escaping () -> NSImage,
        onOpenSettings: @escaping () -> Void
    ) {
        self.renderImage = renderImage
        self.onOpenSettings = onOpenSettings
        self.statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        super.init()

        let hosting = NSHostingController(rootView: popoverContent)
        hosting.sizingOptions = [.preferredContentSize]
        popover.behavior = .transient
        popover.contentViewController = hosting

        if let button = statusItem.button {
            button.target = self
            button.action = #selector(statusButtonClicked(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }

        let settingsItem = NSMenuItem(
            title: "Settings…",
            action: #selector(openSettingsFromMenu),
            keyEquivalent: ","
        )
        settingsItem.target = self
        menu.addItem(settingsItem)
        menu.addItem(.separator())
        let quitItem = NSMenuItem(
            title: "Quit macOS Memory Optimizer",
            action: #selector(quitFromMenu),
            keyEquivalent: "q"
        )
        quitItem.target = self
        menu.addItem(quitItem)

        trackStatusImage()
    }

    /// Opens the popover below the status item if it is not already shown.
    func showPopover() {
        guard let button = statusItem.button, !popover.isShown else { return }
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
    }

    /// Re-renders the status image whenever the observed `AppState` values it reads change.
    private func trackStatusImage() {
        withObservationTracking {
            statusItem.button?.image = renderImage()
        } onChange: { [weak self] in
            Task { @MainActor [weak self] in
                self?.trackStatusImage()
            }
        }
    }

    @objc private func statusButtonClicked(_ sender: NSStatusBarButton) {
        let event = NSApp.currentEvent
        let isSecondaryClick = event?.type == .rightMouseUp
            || event?.modifierFlags.contains(.control) == true
        if isSecondaryClick {
            if popover.isShown {
                popover.performClose(nil)
            }
            menu.popUp(positioning: nil, at: NSPoint(x: 0, y: sender.bounds.height + 5), in: sender)
        } else if popover.isShown {
            popover.performClose(nil)
        } else {
            showPopover()
        }
    }

    @objc private func openSettingsFromMenu() {
        onOpenSettings()
    }

    @objc private func quitFromMenu() {
        NSApplication.shared.terminate(nil)
    }
}
