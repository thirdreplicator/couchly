import SwiftUI

/// Picks each project's WezTerm window background, saved as "#rrggbb" in
/// projects.json. Shades are dark because the terminal text is light, and all
/// equally dark to the eye; the hue is what tells windows apart.
enum Tint {
    /// Projects with one of these tags get the pure hues, at full strength.
    static let primaryTags: Set<String> = ["important", "websites"]
    /// Red, blue, yellow, green, magenta, cyan.
    static let primaryHues: [Double] = [0, 240, 60, 120, 300, 180]

    /// Hues you can pick by hand from a row's menu.
    static let choices: [(name: String, hue: Double)] = [
        ("Red", 0), ("Orange", 30), ("Yellow", 60), ("Lime", 90), ("Green", 120), ("Mint", 150),
        ("Cyan", 180), ("Azure", 210), ("Blue", 240), ("Purple", 270), ("Magenta", 300), ("Pink", 330),
    ]

    /// The window shade for a hue picked by hand.
    static func picked(_ hue: Double) -> String { hex(hue: hue, saturation: 0.8, luminance: 0.028) }

    /// Gives a color to every project that has none. A color, once given, stays.
    /// Primary-tagged projects take the free pure hues. Everyone else takes the
    /// middle of the widest gap between the hues already in use, so each new
    /// color is as far from the others as it can be.
    static func assign(_ projects: inout [Project]) {
        let todo = projects.indices.filter { projects[$0].color == nil }
        let primary = Set(todo.filter { !primaryTags.isDisjoint(with: projects[$0].tags) })
        let hidden = Set(todo.filter { !Store.hiddenTags.isDisjoint(with: projects[$0].tags) })
        let isPrimary = primary.contains
        // Hidden projects pick last, so the ones you open get the widest gaps.
        let order = todo.filter(isPrimary)
            + todo.filter { !primary.contains($0) && !hidden.contains($0) }
            + todo.filter { !primary.contains($0) && hidden.contains($0) }
        var used = projects.compactMap { $0.color.flatMap(hue) }
        // The pure hues stay reserved for primary projects.
        var taken = used + primaryHues
        for (n, i) in order.enumerated() {
            // 4 degrees of slack: a hue read back from a dark hex is a little off.
            if isPrimary(i), let free = primaryHues.first(where: { p in !used.contains { distance($0, p) < 4 } }) {
                projects[i].color = hex(hue: free, saturation: 0.8, luminance: 0.028)
                used.append(free)
            } else {
                let h = widestGap(taken)
                // Two brightness levels, so close hues still differ a little.
                projects[i].color = hex(hue: h, saturation: 0.5, luminance: n % 2 == 0 ? 0.016 : 0.032)
                used.append(h)
                taken.append(h)
            }
        }
    }

    /// A bright version of a saved color, for the list. The saved shade itself
    /// is too dark to tell apart at swatch size.
    static func swatch(_ hex: String?) -> Color? {
        hex.flatMap(hue).map { Color(hue: $0 / 360, saturation: 0.75, brightness: 0.9) }
    }

    static func distance(_ a: Double, _ b: Double) -> Double {
        let d = abs(a - b).truncatingRemainder(dividingBy: 360)
        return min(d, 360 - d)
    }

    /// The hue in the middle of the largest empty stretch of the color wheel.
    private static func widestGap(_ hues: [Double]) -> Double {
        let sorted = hues.sorted()
        guard let first = sorted.first else { return 0 }
        var best = (start: first, size: 0.0)
        for (i, h) in sorted.enumerated() {
            let next = i + 1 < sorted.count ? sorted[i + 1] : first + 360
            if next - h > best.size + 0.001 { best = (h, next - h) }
        }
        return (best.start + best.size / 2).truncatingRemainder(dividingBy: 360)
    }

    /// The shade of a hue with the given brightness as the eye sees it (WCAG
    /// relative luminance, 0 black to 1 white). At equal HSL lightness a yellow
    /// is ten times brighter than a blue and washes out the text, so every
    /// color is darkened or lightened until it matches.
    static func hex(hue: Double, saturation: Double, luminance: Double) -> String {
        var lo = 0.0, hi = 0.5
        for _ in 0..<20 {
            let mid = (lo + hi) / 2
            if Self.luminance(rgb(hue: hue, saturation: saturation, lightness: mid)) < luminance { lo = mid } else { hi = mid }
        }
        let (r, g, b) = rgb(hue: hue, saturation: saturation, lightness: lo)
        return String(format: "#%02x%02x%02x", Int((r * 255).rounded()), Int((g * 255).rounded()),
                      Int((b * 255).rounded()))
    }

    private static func luminance(_ c: (Double, Double, Double)) -> Double {
        let lin = { (v: Double) in v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4) }
        return 0.2126 * lin(c.0) + 0.7152 * lin(c.1) + 0.0722 * lin(c.2)
    }

    private static func rgb(hue: Double, saturation s: Double, lightness l: Double) -> (Double, Double, Double) {
        let c = (1 - abs(2 * l - 1)) * s
        let x = c * (1 - abs((hue / 60).truncatingRemainder(dividingBy: 2) - 1))
        let (r, g, b): (Double, Double, Double) = switch Int(hue / 60) % 6 {
        case 0: (c, x, 0)
        case 1: (x, c, 0)
        case 2: (0, c, x)
        case 3: (0, x, c)
        case 4: (x, 0, c)
        default: (c, 0, x)
        }
        let m = l - c / 2
        return (r + m, g + m, b + m)
    }

    /// Hue in degrees of "#rrggbb"; nil for a gray or a string that is not a color.
    static func hue(_ hex: String) -> Double? {
        guard hex.count == 7, hex.hasPrefix("#"), let v = Int(hex.dropFirst(), radix: 16) else { return nil }
        let r = Double(v >> 16 & 0xff), g = Double(v >> 8 & 0xff), b = Double(v & 0xff)
        let hi = max(r, g, b), span = hi - min(r, g, b)
        guard span > 0 else { return nil }
        let h = hi == r ? (g - b) / span : hi == g ? (b - r) / span + 2 : (r - g) / span + 4
        return (h * 60 + 360).truncatingRemainder(dividingBy: 360)
    }
}
