// couchly-spaces — which Desktop (Space) each WezTerm window is on, and switching Desktops.
//
//   couchly-spaces list        JSON: {"active": n, "count": k, "windows": [{"id", "bounds", "desktop"}]}
//   couchly-spaces switch <n>  go to Desktop n (presses the "Switch to Desktop n" shortcut) and
//                         wait until macOS is there
//
// macOS has no public API for Spaces. Reading them through the private CGS calls
// below still works; moving another app's window between Spaces does not, so
// `couchly` switches Desktop first and then opens the window there.
import AppKit
import CoreGraphics

@_silgen_name("CGSMainConnectionID") func CGSMainConnectionID() -> Int32
@_silgen_name("CGSGetActiveSpace") func CGSGetActiveSpace(_ cid: Int32) -> UInt64
@_silgen_name("CGSCopyManagedDisplaySpaces") func CGSCopyManagedDisplaySpaces(_ cid: Int32) -> CFArray
@_silgen_name("CGSCopySpacesForWindows")
func CGSCopySpacesForWindows(_ cid: Int32, _ mask: Int32, _ wids: CFArray) -> CFArray

let cid = CGSMainConnectionID()

/// Ordinary Desktops (not full-screen apps), in Mission Control order across displays.
func desktops() -> [UInt64] {
    var ids: [UInt64] = []
    for display in CGSCopyManagedDisplaySpaces(cid) as? [[String: Any]] ?? [] {
        for space in display["Spaces"] as? [[String: Any]] ?? [] where (space["type"] as? Int ?? 0) == 0 {
            if let id = (space["id64"] as? NSNumber ?? space["ManagedSpaceID"] as? NSNumber)?.uint64Value {
                ids.append(id)
            }
        }
    }
    return ids
}

func desktopNumber(_ space: UInt64) -> Int? {
    desktops().firstIndex(of: space).map { $0 + 1 }
}

func list() {
    let info = CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID)
        as? [[String: Any]] ?? []
    var out: [[String: Any]] = []
    for w in info where (w[kCGWindowOwnerName as String] as? String) == "WezTerm"
        && (w[kCGWindowLayer as String] as? Int) == 0 {
        guard let id = w[kCGWindowNumber as String] as? Int,
              let b = w[kCGWindowBounds as String] as? [String: Double],
              (b["Height"] ?? 0) > 50 else { continue }
        let spaces = CGSCopySpacesForWindows(cid, 7, [id] as CFArray) as? [NSNumber] ?? []
        guard let space = spaces.first?.uint64Value, let n = desktopNumber(space) else { continue }
        out.append(["id": id, "desktop": n,
                    "bounds": [b["X"], b["Y"], b["Width"], b["Height"]].map { Int($0 ?? 0) }])
    }
    let doc: [String: Any] = ["active": desktopNumber(CGSGetActiveSpace(cid)) ?? 0,
                              "count": desktops().count, "windows": out]
    let data = try! JSONSerialization.data(withJSONObject: doc, options: [.sortedKeys])
    print(String(data: data, encoding: .utf8)!)
}

/// The key code and modifiers bound to "Switch to Desktop n" (hot key 117+n), if it is on.
func shortcut(_ n: Int) -> (key: Int, mods: Int)? {
    let prefs = UserDefaults(suiteName: "com.apple.symbolichotkeys")
    let keys = prefs?.dictionary(forKey: "AppleSymbolicHotKeys") ?? [:]
    guard let entry = keys["\(117 + n)"] as? [String: Any],
          (entry["enabled"] as? Bool ?? (entry["enabled"] as? Int == 1)),
          let params = (entry["value"] as? [String: Any])?["parameters"] as? [Int],
          params.count == 3 else { return nil }
    return (params[1], params[2])
}

func switchTo(_ n: Int) -> Int32 {
    let all = desktops()
    guard n >= 1, n <= all.count else {
        FileHandle.standardError.write("no Desktop \(n); there are \(all.count)\n".data(using: .utf8)!)
        return 2
    }
    if CGSGetActiveSpace(cid) == all[n - 1] { return 0 }
    guard let (key, mods) = shortcut(n) else {
        FileHandle.standardError.write("""
            Switch to Desktop \(n) is off. Turn it on in System Settings > Keyboard >
            Keyboard Shortcuts > Mission Control.\n
            """.data(using: .utf8)!)
        return 3
    }
    var flags: CGEventFlags = []
    if mods & 0x20000 != 0 { flags.insert(.maskShift) }
    if mods & 0x40000 != 0 { flags.insert(.maskControl) }
    if mods & 0x80000 != 0 { flags.insert(.maskAlternate) }
    if mods & 0x100000 != 0 { flags.insert(.maskCommand) }
    let src = CGEventSource(stateID: .hidSystemState)
    for down in [true, false] {
        let e = CGEvent(keyboardEventSource: src, virtualKey: CGKeyCode(key), keyDown: down)
        e?.flags = flags
        e?.post(tap: .cghidEventTap)
    }
    for _ in 0..<40 {  // the slide takes about half a second
        if CGSGetActiveSpace(cid) == all[n - 1] {
            usleep(300_000)  // let the animation finish so new windows land here
            return 0
        }
        usleep(50_000)
    }
    FileHandle.standardError.write("did not reach Desktop \(n); check Accessibility\n".data(using: .utf8)!)
    return 4
}

let args = CommandLine.arguments.dropFirst()
switch args.first {
case "list": list()
case "switch": exit(switchTo(Int(args.dropFirst().first ?? "") ?? 0))
default:
    print("usage: couchly-spaces list | switch <n>")
    exit(64)
}
