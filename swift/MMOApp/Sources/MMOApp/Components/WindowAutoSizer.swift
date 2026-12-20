import AppKit
import SwiftUI

/// Screen geometry helpers based on `NSScreen.main?.visibleFrame` (or the hosting window's screen).
@MainActor
enum ScreenBounds {
    static func visibleFrame(for window: NSWindow? = nil) -> CGRect {
        window?.screen?.visibleFrame
            ?? NSScreen.main?.visibleFrame
            ?? NSScreen.screens.first?.visibleFrame
            ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
    }

    static var maxPopoverWidth: CGFloat {
        max(380, floor(visibleFrame().width - 32))
    }

    static var maxPopoverHeight: CGFloat {
        max(400, floor(visibleFrame().height - 32))
    }

    static func maxWindowContentSize(for window: NSWindow? = nil) -> CGSize {
        let visible = visibleFrame(for: window)
        let insetFrame = visible.insetBy(dx: 12, dy: 12)
        if let window {
            let contentRect = window.contentRect(forFrameRect: insetFrame)
            return CGSize(
                width: max(320, floor(contentRect.width)),
                height: max(240, floor(contentRect.height))
            )
        }
        return CGSize(
            width: max(320, floor(insetFrame.width)),
            height: max(240, floor(insetFrame.height - 28))
        )
    }
}

// MARK: - Natural Content Height Measurement

private struct MeasuredHeightKey: PreferenceKey {
    static let defaultValue: CGFloat = 0

    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        value = max(value, nextValue())
    }
}

extension View {
    /// Reports the natural rendered height of a view whenever it changes.
    func onMeasuredHeightChange(_ onChange: @escaping (CGFloat) -> Void) -> some View {
        background(
            GeometryReader { geo in
                Color.clear.preference(key: MeasuredHeightKey.self, value: ceil(geo.size.height))
            }
        )
        .onPreferenceChange(MeasuredHeightKey.self) { height in
            if height > 0 {
                onChange(height)
            }
        }
    }
}

// MARK: - NSWindow Content Auto-Sizer

/// Resizes the hosting `NSWindow` to fit `desiredContentSize`, clamped to the current screen's
/// `visibleFrame` (`window.screen?.visibleFrame ?? NSScreen.main?.visibleFrame`).
struct WindowAutoSizer: NSViewRepresentable {
    let desiredContentSize: CGSize
    var onMaxContentSizeChange: ((CGSize) -> Void)? = nil

    func makeNSView(context: Context) -> AutoSizingHostView {
        let view = AutoSizingHostView()
        view.desiredContentSize = desiredContentSize
        view.onMaxContentSizeChange = onMaxContentSizeChange
        return view
    }

    func updateNSView(_ nsView: AutoSizingHostView, context: Context) {
        nsView.desiredContentSize = desiredContentSize
        nsView.onMaxContentSizeChange = onMaxContentSizeChange
        nsView.applySizeIfNeeded()
    }

    final class AutoSizingHostView: NSView {
        var desiredContentSize: CGSize = .zero
        var onMaxContentSizeChange: ((CGSize) -> Void)?
        private var lastAppliedSize: CGSize = .zero
        private var lastReportedMaxSize: CGSize = .zero

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            applySizeIfNeeded()
        }

        func applySizeIfNeeded() {
            guard let window else { return }
            let visible = ScreenBounds.visibleFrame(for: window)
            let maxContent = ScreenBounds.maxWindowContentSize(for: window)

            if abs(maxContent.width - lastReportedMaxSize.width) > 1
                || abs(maxContent.height - lastReportedMaxSize.height) > 1 {
                lastReportedMaxSize = maxContent
                let callback = onMaxContentSizeChange
                DispatchQueue.main.async {
                    callback?(maxContent)
                }
            }

            guard desiredContentSize.width > 10, desiredContentSize.height > 10 else { return }

            let targetContent = CGSize(
                width: min(ceil(desiredContentSize.width), maxContent.width),
                height: min(ceil(desiredContentSize.height), maxContent.height)
            )

            guard abs(targetContent.width - lastAppliedSize.width) > 1
                || abs(targetContent.height - lastAppliedSize.height) > 1 else {
                return
            }
            lastAppliedSize = targetContent

            let currentFrame = window.frame
            let targetFrameSize = window.frameRect(
                forContentRect: NSRect(origin: .zero, size: targetContent)
            ).size

            // Keep the top-left corner anchored while clamping within visibleFrame.
            var newX = currentFrame.origin.x
            var newY = currentFrame.maxY - targetFrameSize.height

            if newX + targetFrameSize.width > visible.maxX {
                newX = visible.maxX - targetFrameSize.width
            }
            if newX < visible.minX {
                newX = visible.minX
            }
            if newY < visible.minY {
                newY = visible.minY
            }
            if newY + targetFrameSize.height > visible.maxY {
                newY = visible.maxY - targetFrameSize.height
            }

            let newFrame = NSRect(origin: NSPoint(x: floor(newX), y: floor(newY)), size: targetFrameSize)
            DispatchQueue.main.async { [weak window] in
                window?.setFrame(newFrame, display: true, animate: false)
            }
        }
    }
}
