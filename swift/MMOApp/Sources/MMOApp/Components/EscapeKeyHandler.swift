import AppKit
import SwiftUI

/// Attaches a local AppKit keyDown monitor for the Escape key (keyCode 53) while the view is visible,
/// ensuring `Esc → Back` works reliably regardless of focus state.
private struct EscapeKeyModifier: ViewModifier {
    let onEscape: () -> Void
    @State private var monitor: Any?

    func body(content: Content) -> some View {
        content
            .onAppear {
                monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
                    if event.keyCode == 53 {
                        onEscape()
                        return nil
                    }
                    return event
                }
            }
            .onDisappear {
                if let monitor {
                    NSEvent.removeMonitor(monitor)
                    self.monitor = nil
                }
            }
    }
}

public extension View {
    func onEscapeKey(perform action: @escaping () -> Void) -> some View {
        modifier(EscapeKeyModifier(onEscape: action))
    }
}
