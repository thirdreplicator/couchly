import AppKit
import ApplicationServices

/// Runs `couchly save` once a WezTerm window has been moved or resized, and after a Desktop
/// switch, so the saved window spots are current between the 5-minute saves.
/// Needs Accessibility for Couchly.app (System Settings > Privacy & Security).
final class WindowWatcher {
    private static let wezID = "com.github.wez.wezterm"
    private var observer: AXObserver?
    private var pending: DispatchWorkItem?
    private var asked = false
    private var tokens: [NSObjectProtocol] = []

    init() {
        let nc = NSWorkspace.shared.notificationCenter
        tokens.append(nc.addObserver(forName: NSWorkspace.didLaunchApplicationNotification,
                                     object: nil, queue: .main) { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            guard app?.bundleIdentifier == Self.wezID else { return }
            // A fresh WezTerm doesn't answer Accessibility calls right away.
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self?.attach() }
        })
        // Windows on another Desktop can't be read until you go there.
        tokens.append(nc.addObserver(forName: NSWorkspace.activeSpaceDidChangeNotification,
                                     object: nil, queue: .main) { [weak self] _ in self?.saveSoon() })
        attach()
    }

    /// Watch the running WezTerm. Notifications asked for on the app cover all its windows.
    private func attach() {
        if let old = observer {
            CFRunLoopRemoveSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(old), .defaultMode)
            observer = nil
        }
        guard AXIsProcessTrusted() else {
            // Ask once (macOS shows its own dialog), then keep checking until it is granted.
            if !asked {
                asked = true
                let prompt = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
                _ = AXIsProcessTrustedWithOptions([prompt: true] as CFDictionary)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in self?.attach() }
            return
        }
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: Self.wezID).first
        else { return }
        var made: AXObserver?
        let err = AXObserverCreate(app.processIdentifier, { _, _, _, ref in
            Unmanaged<WindowWatcher>.fromOpaque(ref!).takeUnretainedValue().saveSoon()
        }, &made)
        guard err == .success, let made else { return }
        let element = AXUIElementCreateApplication(app.processIdentifier)
        let me = Unmanaged.passUnretained(self).toOpaque()
        for name in [kAXWindowMovedNotification, kAXWindowResizedNotification] {
            let added = AXObserverAddNotification(made, element, name as CFString, me)
            if added != .success {
                NSLog("Couchly: cannot watch WezTerm windows (%d); check Accessibility", added.rawValue)
            }
        }
        CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(made), .defaultMode)
        observer = made
    }

    /// Save a second after the last change, and not while the window is still being dragged.
    private func saveSoon() {
        pending?.cancel()
        let item = DispatchWorkItem { [weak self] in
            if NSEvent.pressedMouseButtons & 1 != 0 {
                self?.saveSoon()
                return
            }
            Task { _ = await Store.run(Store.tool, ["save"]) }
        }
        pending = item
        DispatchQueue.main.asyncAfter(deadline: .now() + 1, execute: item)
    }
}
