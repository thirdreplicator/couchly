import AppKit
import Carbon.HIToolbox

/// F5 anywhere: bring the Couchly window to the Desktop you're on, at the spot
/// you last left it (centered the first time), or hide it if it's already in front. Carbon hot keys need no Accessibility.
final class HotKey {
    private var ref: EventHotKeyRef?
    private let action: () -> Void

    init(keyCode: Int = kVK_F5, action: @escaping () -> Void) {
        self.action = action
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, data in
            Unmanaged<HotKey>.fromOpaque(data!).takeUnretainedValue().action()
            return noErr
        }, 1, &spec, Unmanaged.passUnretained(self).toOpaque(), nil)
        RegisterEventHotKey(UInt32(keyCode), 0, EventHotKeyID(signature: OSType(0x57524b42), id: 1),
                            GetApplicationEventTarget(), 0, &ref)
    }

    private static var mainWindow: NSWindow? {
        NSApp.windows.first(where: { $0.identifier?.rawValue == "main" })
            ?? NSApp.windows.first(where: { $0.canBecomeMain })
    }

    static func toggleMainWindow() {
        guard let window = mainWindow else { return }
        if NSApp.isActive && window.isKeyWindow && window.isOnActiveSpace {
            saveSpot(window)
            NSApp.hide(nil)
            return
        }
        // Bring it to whichever Desktop you're on: join every Desktop for a moment,
        // come forward, then settle here. (.moveToActiveSpace alone doesn't do it.)
        window.collectionBehavior = [.canJoinAllSpaces]
        if let screen = NSScreen.main {
            window.setFrame(placed(savedSpot() ?? window.frame, on: screen.visibleFrame,
                                   center: savedSpot() == nil), display: false)
        }
        window.level = onTop
        NSApp.unhide(nil)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
            window.collectionBehavior = [.moveToActiveSpace]
        }
    }

    /// Above floating windows and overlays, below menus.
    /// Only while Couchly is in front; it drops to normal when you switch away,
    /// so the terminals it opens aren't covered.
    private static let onTop = NSWindow.Level.statusBar

    // MARK: Remembered spot

    private static let spotKey = "mainWindowFrame"

    private static func saveSpot(_ window: NSWindow) {
        UserDefaults.standard.set(NSStringFromRect(window.frame), forKey: spotKey)
    }

    private static func savedSpot() -> NSRect? {
        UserDefaults.standard.string(forKey: spotKey).map(NSRectFromString).flatMap { $0.isEmpty ? nil : $0 }
    }

    /// Called once at launch. Save the spot on every move or resize too, so it
    /// survives a quit or reboot, and stay on top only while Couchly is active.
    static func watch() {
        let nc = NotificationCenter.default
        for name in [NSWindow.didMoveNotification, NSWindow.didEndLiveResizeNotification] {
            nc.addObserver(forName: name, object: nil, queue: .main) { note in
                if let w = note.object as? NSWindow, w === mainWindow { saveSpot(w) }
            }
        }
        nc.addObserver(forName: NSApplication.didResignActiveNotification, object: nil, queue: .main) { _ in
            mainWindow?.level = .normal
        }
        nc.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            mainWindow?.level = onTop
        }
    }

    /// The frame shrunk to fit the screen and slid fully onto it, so the window
    /// can never end up off screen, whatever pushed it there.
    static func placed(_ frame: NSRect, on v: NSRect, center: Bool) -> NSRect {
        var f = frame
        f.size.width = min(f.width, v.width)
        f.size.height = min(f.height, v.height)
        if center {
            f.origin = NSPoint(x: v.midX - f.width / 2, y: v.midY - f.height / 2)
        }
        f.origin.x = min(max(f.minX, v.minX), v.maxX - f.width)
        f.origin.y = min(max(f.minY, v.minY), v.maxY - f.height)
        return f
    }
}

