import AppKit
import SwiftUI
import MMOCore

@MainActor
final class MMOAppDelegate: NSObject, NSApplicationDelegate {
    static let displayName = "macOS Memory Optimizer"
    var onLaunchPreview: ((String) -> Void)?
    var statusItemController: StatusItemController?

    static func loadAppIcon() -> NSImage? {
        let candidates: [URL?] = [
            Bundle.main.url(forResource: "AppIcon", withExtension: "icns"),
            Bundle.main.url(forResource: "AppIcon-1024", withExtension: "png"),
            Bundle.module.url(forResource: "AppIcon", withExtension: "icns"),
            Bundle.module.url(forResource: "AppIcon-1024", withExtension: "png"),
        ]
        for case let url? in candidates {
            if let icon = NSImage(contentsOf: url) {
                return icon
            }
        }
        return nil
    }

    static func applyAppIdentity() {
        if let icon = loadAppIcon() {
            NSApp.applicationIconImage = icon
        }
        if let appMenuItem = NSApp.mainMenu?.items.first {
            appMenuItem.title = displayName
            appMenuItem.submenu?.title = displayName
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        if let idx = args.firstIndex(of: "--preview"), idx + 1 < args.count {
            let target = args[idx + 1]
            NSApp.setActivationPolicy(.regular)
            Self.applyAppIdentity()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in
                self?.onLaunchPreview?(target)
            }
        } else {
            NSApp.setActivationPolicy(.accessory)
            Self.applyAppIdentity()
        }
    }
}

@main
struct MMOAppMain: App {
    @NSApplicationDelegateAdaptor(MMOAppDelegate.self) private var appDelegate
    @Environment(\.openWindow) private var openWindow
    @Environment(\.dismissWindow) private var dismissWindow

    @AppStorage(TextSize.defaultsKey) private var textSize: TextSize = .m
    @State private var appState = AppState()
    @State private var previewWindow: NSWindow?

    init() {
        let args = CommandLine.arguments
        if let idx = args.firstIndex(of: "--preview"), idx + 1 < args.count {
            let spec = args[idx + 1]
            if spec.hasSuffix("-light") {
                _appState = State(initialValue: {
                    let s = AppState()
                    s.theme = .light
                    return s
                }())
            }
        }
    }

    var body: some Scene {
        // Menu bar NSStatusItem, created once. Called from body because the Settings
        // menu item needs `presentWindow` (SwiftUI's openWindow) and this is the only place it is in scope.
        let _ = installStatusItemIfNeeded()

        // Screen B: Instruments-style History window
        Window("mmo — History", id: "history") {
            HistoryView(
                state: appState,
                onBack: { returnToPopover(closing: "history") },
                onOpenPlan: {
                    dismissWindow(id: "history")
                    presentWindow(id: "plan")
                }
            )
            .onAppear {
                appState.startIfNeeded()
            }
        }
        .defaultSize(width: 1320, height: 900)
        .defaultLaunchBehavior(.suppressed)
        .restorationBehavior(.disabled)

        // Screen C: Decisions M2 & Plan S1 window
        Window("mmo — Decisions and plan S1", id: "plan") {
            PlanView(
                state: appState,
                onBack: { returnToPopover(closing: "plan") },
                onOpenHistory: {
                    dismissWindow(id: "plan")
                    presentWindow(id: "history")
                }
            )
            .onAppear {
                appState.startIfNeeded()
            }
        }
        .defaultSize(width: 1320, height: 920)
        .defaultLaunchBehavior(.suppressed)
        .restorationBehavior(.disabled)

        Window("Settings", id: "settings") {
            SettingsView()
        }
        .windowResizability(.contentSize)
        .defaultLaunchBehavior(.suppressed)
        .restorationBehavior(.disabled)
        .commands {
            CommandGroup(replacing: .appSettings) {
                Button("Settings…") {
                    presentWindow(id: "settings")
                }
                .keyboardShortcut(",", modifiers: .command)
            }
        }

        Window("About macOS Memory Optimizer", id: "about") {
            AboutView()
        }
        .windowResizability(.contentSize)
        .defaultLaunchBehavior(.suppressed)
        .restorationBehavior(.disabled)
        .commands {
            CommandGroup(replacing: .appInfo) {
                Button("About macOS Memory Optimizer") {
                    presentWindow(id: "about")
                }
            }
        }
    }

    private func installStatusItemIfNeeded() {
        guard appDelegate.statusItemController == nil else { return }
        appState.startIfNeeded()
        appDelegate.statusItemController = StatusItemController(
            popoverContent: AnyView(
                PopoverView(
                    state: appState,
                    onOpenSettings: { presentWindow(id: "settings") },
                    onOpenHistory: { presentWindow(id: "history") },
                    onOpenPlan: { presentWindow(id: "plan") }
                )
            ),
            renderImage: { [appState] in
                StatusBarHelper.makeStatusImage(
                    pressureState: appState.memoryResult != nil ? appState.pressureStateName : "No data",
                    pressureLevel: appState.pressureLevel,
                    memorystatusPercent: appState.memorystatusLevelPercent
                )
            },
            onOpenSettings: { presentWindow(id: "settings") }
        )
        configurePreviewHook()
    }

    private func configurePreviewHook() {
        appDelegate.onLaunchPreview = { [self] spec in
            appState.startIfNeeded()
            if spec.hasSuffix("-light") {
                appState.theme = .light
            } else {
                appState.theme = .dark
            }

            let args = CommandLine.arguments
            let snapshotPath: String? = {
                if let idx = args.firstIndex(of: "--snapshot-out"), idx + 1 < args.count {
                    return args[idx + 1]
                }
                return nil
            }()

            if spec.hasPrefix("popover") {
                openPreviewWindow(
                    title: "mmo — Popover",
                    size: NSSize(width: textSize.popoverWidth, height: 960),
                    rootView: AnyView(
                        PopoverView(
                            state: appState,
                            onOpenSettings: { presentWindow(id: "settings") },
                            onOpenHistory: { presentWindow(id: "history") },
                            onOpenPlan: { presentWindow(id: "plan") }
                        )
                    ),
                    snapshotPath: snapshotPath
                )
            } else if spec.hasPrefix("history") {
                openPreviewWindow(
                    title: "mmo — History",
                    size: NSSize(width: 1360, height: 940),
                    rootView: AnyView(
                        HistoryView(
                            state: appState,
                            onBack: { returnToPopover(closing: "history") },
                            onOpenPlan: { presentWindow(id: "plan") }
                        )
                    ),
                    snapshotPath: snapshotPath
                )
            } else if spec.hasPrefix("plan") {
                openPreviewWindow(
                    title: "mmo — Decisions and plan S1",
                    size: NSSize(width: 1360, height: 960),
                    rootView: AnyView(
                        PlanView(
                            state: appState,
                            onBack: { returnToPopover(closing: "plan") },
                            onOpenHistory: { presentWindow(id: "history") }
                        )
                    ),
                    snapshotPath: snapshotPath
                )
            }
        }
    }

    private func openPreviewWindow(
        title: String,
        size: NSSize,
        rootView: AnyView,
        snapshotPath: String?
    ) {
        let hosting = NSHostingController(rootView: rootView)
        let win = NSWindow(contentViewController: hosting)
        win.title = title
        win.styleMask = [.titled, .closable, .resizable, .fullSizeContentView]
        win.titlebarAppearsTransparent = true
        win.titleVisibility = .hidden
        win.isMovableByWindowBackground = true
        win.setContentSize(size)
        win.center()
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        self.previewWindow = win
        print("MMO_PREVIEW_WINDOW_ID=\(win.windowNumber)")
        fflush(stdout)

        if let snapshotPath {
            scheduleSnapshot(window: win, outputPath: snapshotPath)
        }
    }

    private func scheduleSnapshot(window: NSWindow, outputPath: String) {
        Task { @MainActor in
            // Wait until initial CLI refresh + first explain call complete (up to 25 s).
            for _ in 0..<125 {
                if appState.lastRefreshAt != nil && !appState.isRefreshing && appState.explainLoadingKey == nil {
                    break
                }
                try? await Task.sleep(for: .milliseconds(200))
            }
            // Allow SwiftUI + Swift Charts one extra layout pass.
            try? await Task.sleep(for: .milliseconds(700))

            if let contentView = window.contentView {
                contentView.layoutSubtreeIfNeeded()
                let bounds = contentView.bounds
                if let rep = contentView.bitmapImageRepForCachingDisplay(in: bounds) {
                    contentView.cacheDisplay(in: bounds, to: rep)
                    if let png = rep.representation(using: .png, properties: [:]) {
                        try? png.write(to: URL(fileURLWithPath: outputPath))
                        print("MMO_SNAPSHOT_WRITTEN=\(outputPath)")
                        fflush(stdout)
                    }
                }
            }
            NSApp.terminate(nil)
        }
    }

    private func presentWindow(id: String) {
        NSApp.setActivationPolicy(.regular)
        MMOAppDelegate.applyAppIdentity()
        openWindow(id: id)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func returnToPopover(closing windowID: String) {
        dismissWindow(id: windowID)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {
            appDelegate.statusItemController?.showPopover()
        }
    }
}
