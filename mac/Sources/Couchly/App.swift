import AppKit
import SwiftUI

@main
struct CouchlyApp: App {
    @NSApplicationDelegateAdaptor private var delegate: AppDelegate
    @State private var store = Store()
    @State private var projectWatcher: ProjectWatcher?

    var body: some Scene {
        Window("Couchly", id: "main") {
            ContentView()
                .environment(store)
                .frame(minWidth: 560, minHeight: 420)
                .onAppear {
                    store.reload()
                    if projectWatcher == nil {
                        projectWatcher = ProjectWatcher { [store] in store.reload() }
                    }
                }
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                    store.reload()
                }
                .onReceive(Timer.publish(every: 15, on: .main, in: .common).autoconnect()) { _ in
                    Task { await store.refreshStatus() }
                }
                .onReceive(Timer.publish(every: 60, on: .main, in: .common).autoconnect()) { _ in
                    Task { await store.refreshTrees() }
                }
        }
        .defaultSize(width: 640, height: 720)
        .commands {
            CommandGroup(after: .newItem) {
                Button("Reload Projects") { store.reload() }.keyboardShortcut("r")
            }
        }
    }
}

/// SwiftPM builds a bare executable; make it a regular Dock app with a menu bar.
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var hotKey: HotKey?
    private var watcher: WindowWatcher?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate()
        hotKey = HotKey { HotKey.toggleMainWindow() }
        HotKey.watch()
        watcher = WindowWatcher()
        for w in NSApp.windows where w.canBecomeMain {
            w.collectionBehavior.insert(.moveToActiveSpace)
        }
    }

    /// Closing the window just hides the app, so F5 can bring it straight back.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        HotKey.toggleMainWindow()
        return false
    }
}
