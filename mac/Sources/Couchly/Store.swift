import Foundation
import Observation

/// One folder you can open Claude in: a project's main checkout or one of its worktrees.
struct Place: Identifiable, Hashable {
    var id: String { path }
    let path: String
    let branch: String?     // nil for a detached HEAD or a non-git folder
    let lastWorked: Date?   // newest Claude transcript for this folder
}

struct Project: Identifiable, Hashable {
    var id: String { main.path }
    let name: String
    let main: Place
    let worktrees: [Place]
    var tags: [String]
    var color: String? = nil  // WezTerm window background, "#rrggbb"; see Tint
    var pinned = false        // also listed in the sidebar, for a quick double-click
}

/// One agent's last turn in a folder. `unseen`: it finished or broke off and you have not looked yet.
struct Turn: Hashable {
    let folder: String, agent: String, state: String
    let unseen: Bool
}

/// How far a worktree is from landing on main.
struct TreeState: Decodable, Equatable {
    let dirty: Int   // changed files not committed
    let ahead: Int   // commits main does not have
    let merged: Bool // its commits are all on main
}

/// What the app remembers: priority order (list order), tags and window color, keyed by folder.
private struct Saved: Codable {
    // `pinned` is optional so old files still load; only true is written.
    struct Entry: Codable { var path: String; var tags: [String]; var color: String?; var pinned: Bool? }
    var projects: [Entry] = []
    var tagColors: [String: String]? = nil  // tag -> palette name; optional so old files still load
    var worktreeColors: [String: String]? = nil  // worktree folder -> "#rrggbb", only for ones given their own
}

@Observable
final class Store {
    /// ~/.config/couchly/settings.json, shared with mac/couchly_settings.py.
    private static let settings: [String: Any] = {
        let file = NSHomeDirectory() + "/.config/couchly/settings.json"
        guard let data = FileManager.default.contents(atPath: file) else { return [:] }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }()
    static let projectsDir = URL(fileURLWithPath:
        ((settings["projects_dir"] as? String ?? "~/Projects") as NSString).expandingTildeInPath)
    static let projectsName = (projectsDir.path as NSString).abbreviatingWithTildeInPath
    /// Subfolders of the projects folder that hold projects rather than being one.
    static let containers = settings["group_folders"] as? [String] ?? ["archived", "tmp"]
    static let defaultTags = ["daily", "features"] + containers
    static let hiddenTags: Set<String> = ["archived", "tmp"]

    var projects: [Project] = []
    var tagColors: [String: String] = [:]
    /// Worktrees given their own window color; the rest take their project's.
    var worktreeColors: [String: String] = [:]
    var running: Set<String> = []
    /// The subset of `running` that is a phone session (no window).
    var phone: Set<String> = []
    /// Folders where Claude is waiting for an answer to its question (AskUserQuestion).
    var asking: Set<String> = []
    /// Which coding agents run in each folder (claude, agy, codex, opencode), in a desk window or for the phone.
    var deskAgents: [String: [String]] = [:]
    var phoneAgents: [String: [String]] = [:]
    /// Where each agent stands, worked out by `couchly status`.
    var turns: [Turn] = []
    /// Uncommitted files and commits to land, per worktree folder (`couchly trees`).
    var trees: [String: TreeState] = [:]
    var toReopen: Set<String> = []
    var used: [String: [String]] = [:]  // folder -> days with Claude work (from `couchly status`)
    var message = ""
    var busy = false
    var speaking: String?  // folder whose last reply is being read out loud

    private let file: URL = {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Couchly")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("projects.json")
    }()

    var allTags: [String] {
        var seen = Store.defaultTags
        for t in projects.flatMap(\.tags) where !seen.contains(t) { seen.append(t) }
        return seen
    }

    // MARK: Loading

    /// Rescan the projects folder and git worktrees. Slow-ish (one git call per project), so
    /// it runs off the main thread.
    func reload() {
        Task.detached(priority: .userInitiated) {
            let saved = Self.readSaved(self.file)
            let found = Self.discover()
            var byPath = Dictionary(found.map { ($0.main.path, $0) }, uniquingKeysWith: { a, _ in a })
            var ordered: [Project] = []
            for entry in saved.projects {  // keep the saved priority order
                if var p = byPath.removeValue(forKey: entry.path) {
                    p.tags = entry.tags
                    p.color = entry.color
                    p.pinned = entry.pinned ?? false
                    ordered.append(p)
                }
            }
            // New folders go at the bottom; ones in a group folder start with its name as their tag.
            ordered += byPath.values.sorted { $0.name.lowercased() < $1.name.lowercased() }
            Tint.assign(&ordered)
            let result = ordered
            // Forget the colors of worktrees that are gone.
            let trees = Set(result.flatMap { $0.worktrees.map(\.path) })
            let treeColors = (saved.worktreeColors ?? [:]).filter { trees.contains($0.key) }
            await MainActor.run {
                self.projects = result
                self.tagColors = saved.tagColors ?? [:]
                self.worktreeColors = treeColors
                self.save()
            }
            await self.refreshStatus()
            await self.refreshTrees()
        }
    }

    /// Git state of the worktrees: on every reload, and once a minute (App.swift).
    func refreshTrees() async {
        let paths = await MainActor.run { self.projects.flatMap { $0.worktrees.map(\.path) } }
        guard !paths.isEmpty, let out = await Self.run(Self.tool, ["trees"] + paths),
              let found = try? JSONDecoder().decode([String: TreeState].self, from: Data(out.utf8)) else { return }
        await MainActor.run { if self.trees != found { self.trees = found } }
    }

    /// Which folders have Claude running now, and which the last shutdown left behind.
    func refreshStatus() async {
        guard let out = await Self.run(Self.tool, ["status"]),
              let data = out.data(using: .utf8),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        await MainActor.run {
            self.running = Set(json["running"] as? [String] ?? [])
            self.phone = Set(json["remote"] as? [String] ?? [])
            self.asking = Set(json["asking"] as? [String] ?? [])
            self.turns = (json["turns"] as? [[String: Any]] ?? []).compactMap { t in
                guard let folder = t["folder"] as? String, let agent = t["agent"] as? String,
                      let state = t["state"] as? String else { return nil }
                return Turn(folder: folder, agent: agent, state: state, unseen: t["unseen"] as? Bool ?? false)
            }
            let agents = json["agents"] as? [String: [String: [String]]] ?? [:]
            self.deskAgents = agents.compactMapValues { $0["desk"].flatMap { $0.isEmpty ? nil : $0 } }
            self.phoneAgents = agents.compactMapValues { $0["phone"].flatMap { $0.isEmpty ? nil : $0 } }
            self.toReopen = Set(json["to_reopen"] as? [String] ?? [])
            self.used = json["used"] as? [String: [String]] ?? [:]
        }
    }

    /// Where a Claude session runs: anywhere, in a desk window, or for the phone.
    enum Seat { case any, desk, phone }

    /// Claude is running in this folder or a subfolder of it.
    func isRunning(_ path: String, on seat: Seat = .any) -> Bool {
        let set = switch seat {
        case .any: running
        case .desk: running.subtracting(phone)
        case .phone: phone
        }
        return set.contains(path) || set.contains { $0.hasPrefix(path + "/") }
    }

    /// The agents running in this folder or a subfolder of it, Claude first, at the desk or for the phone.
    func agents(_ path: String, on seat: Seat) -> [String] {
        let map = seat == .phone ? phoneAgents : deskAgents
        let found = Set(map.filter { $0.key == path || $0.key.hasPrefix(path + "/") }.values.joined())
        return Self.agentOrder.filter(found.contains)
    }

    static let agentOrder = ["claude", "codex", "agy", "opencode"]
    static let agentNames = ["claude": "Claude", "agy": "Antigravity", "codex": "Codex", "opencode": "OpenCode"]

    /// Claude is waiting for an answer in this folder or a subfolder of it.
    func isAsking(_ path: String) -> Bool {
        asking.contains(path) || asking.contains { $0.hasPrefix(path + "/") }
    }

    /// Agents in this folder or a subfolder that are in this state; "done" and "stopped" only until seen.
    func agents(_ path: String, _ state: String) -> [String] {
        let found = Set(turns.filter {
            $0.state == state && (state == "working" || $0.unseen)
                && ($0.folder == path || $0.folder.hasPrefix(path + "/"))
        }.map(\.agent))
        return Self.agentOrder.filter(found.contains)
    }

    /// Agents other than Claude with a session here: running, or ended and not looked at yet.
    /// Each gets its own row under the folder, whose own row is Claude's.
    func otherAgents(_ path: String) -> [String] {
        let found = Set(agents(path, on: .desk) + agents(path, on: .phone)
            + ["working", "done", "stopped"].flatMap { agents(path, $0) })
        return Self.agentOrder.filter { $0 != "claude" && found.contains($0) }
    }

    /// This agent ended its work here and you have not looked at it.
    func isUnseen(_ path: String, _ agent: String) -> Bool {
        (agents(path, "done") + agents(path, "stopped")).contains(agent)
    }

    /// Something here waits for you: a question, or work that ended and you have not looked at.
    func needsYou(_ path: String) -> Bool {
        isAsking(path) || turns.contains {
            $0.unseen && ($0.folder == path || $0.folder.hasPrefix(path + "/"))
        }
    }

    /// `couchly seen`: take the "done" and "stopped" labels off without opening anything.
    func markSeen(_ path: String, _ agent: String) {
        let folders = Set(turns.filter { $0.unseen && $0.agent == agent && ($0.folder == path || $0.folder.hasPrefix(path + "/")) }.map(\.folder))
        Task {
            for f in folders { _ = await Self.run(Self.tool, ["seen", f, agent]) }
            await refreshStatus()
        }
    }

    /// `couchly diff`: a WezTerm window with everything the folder changed since main.
    func showChanges(_ path: String) { openAgent("diff", "changes", path) }

    /// Claude is running in the project's folder, a subfolder or one of its worktrees.
    func isRunning(_ p: Project, on seat: Seat = .any) -> Bool {
        ([p.main] + p.worktrees).contains { isRunning($0.path, on: seat) }
    }

    /// Days with Claude work anywhere in the project (its folder, subfolders and
    /// worktrees) in the last 7, 30 and 90 days, then all time. Drives "Most used".
    func usage(_ p: Project) -> [Int] {
        let roots = [p.main.path] + p.worktrees.map(\.path)
        var days = Set<String>()
        for (folder, d) in used where roots.contains(where: { folder == $0 || folder.hasPrefix($0 + "/") }) {
            days.formUnion(d)
        }
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        return [7, 30, 90].map { n in
            let cutoff = f.string(from: Date().addingTimeInterval(-Double(n - 1) * 86400))
            return days.filter { $0 >= cutoff }.count
        } + [days.count]
    }

    private static func readSaved(_ file: URL) -> Saved {
        guard let data = try? Data(contentsOf: file) else { return Saved() }
        return (try? JSONDecoder().decode(Saved.self, from: data)) ?? Saved()
    }

    func save() {
        let s = Saved(projects: projects.map { .init(path: $0.main.path, tags: $0.tags, color: $0.color,
                                                     pinned: $0.pinned ? true : nil) },
                      tagColors: tagColors, worktreeColors: worktreeColors)
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        try? enc.encode(s).write(to: file, options: .atomic)
        saveWindowColors(enc)
    }

    /// Folder -> color for ~/.config/wezterm/wezterm.lua, worktrees included.
    /// WezTerm reloads its config when this file changes, so only write a real change.
    private func saveWindowColors(_ enc: JSONEncoder) {
        var colors: [String: String] = [:]
        for p in projects {
            guard let c = p.color else { continue }
            for place in [p.main] + p.worktrees { colors[place.path] = worktreeColors[place.path] ?? c }
        }
        let out = file.deletingLastPathComponent().appendingPathComponent("window-colors.json")
        guard let data = try? enc.encode(colors), data != (try? Data(contentsOf: out)) else { return }
        try? data.write(to: out, options: .atomic)
    }

    private static func discover() -> [Project] {
        let fm = FileManager.default
        let root = projectsDir.path
        func dirs(_ path: String) -> [String] {
            ((try? fm.contentsOfDirectory(atPath: path)) ?? []).filter { name in
                var isDir: ObjCBool = false
                return !name.hasPrefix(".") && !name.hasPrefix("_")
                    && fm.fileExists(atPath: "\(path)/\(name)", isDirectory: &isDir) && isDir.boolValue
            }
        }
        var out: [Project] = []
        for name in dirs(root) where !containers.contains(name) {
            out.append(project(name: name, path: "\(root)/\(name)", tags: []))
        }
        for box in containers {
            for name in dirs("\(root)/\(box)") {
                out.append(project(name: name, path: "\(root)/\(box)/\(name)", tags: [box]))
            }
        }
        return out
    }

    private static func project(name: String, path: String, tags: [String]) -> Project {
        var main = Place(path: path, branch: nil, lastWorked: lastWorked(path))
        var trees: [Place] = []
        if FileManager.default.fileExists(atPath: "\(path)/.git") {
            for (i, wt) in worktrees(path).enumerated() {
                if i == 0 {
                    main = Place(path: path, branch: wt.branch, lastWorked: main.lastWorked)
                } else if FileManager.default.fileExists(atPath: wt.path) {
                    trees.append(Place(path: wt.path, branch: wt.branch, lastWorked: lastWorked(wt.path)))
                }
            }
        }
        return Project(name: name, main: main, worktrees: trees, tags: tags)
    }

    /// `git worktree list --porcelain`; the first entry is the main checkout.
    private static func worktrees(_ repo: String) -> [(path: String, branch: String?)] {
        guard let out = runSync("/usr/bin/git", ["-C", repo, "worktree", "list", "--porcelain"]) else { return [] }
        var result: [(String, String?)] = []
        for block in out.components(separatedBy: "\n\n") {
            var path: String?, branch: String?
            for line in block.split(separator: "\n") {
                if line.hasPrefix("worktree ") { path = String(line.dropFirst(9)) }
                if line.hasPrefix("branch ") {
                    branch = String(line.dropFirst(7)).replacingOccurrences(of: "refs/heads/", with: "")
                }
            }
            if let path { result.append((path, branch)) }
        }
        return result
    }

    /// Claude Code keeps transcripts in ~/.claude/projects/<path with every
    /// non-alphanumeric character turned into "-">.
    /// Subfolders count too (shop may be worked on from shop/website).
    static func lastWorked(_ path: String) -> Date? {
        let enc = String(path.map { $0.isASCII && ($0.isLetter || $0.isNumber) ? $0 : "-" })
        let root = "\(NSHomeDirectory())/.claude/projects"
        let fm = FileManager.default
        let dirs = ((try? fm.contentsOfDirectory(atPath: root)) ?? []).filter { $0 == enc || $0.hasPrefix(enc + "-") }
        return dirs.flatMap { d in
            ((try? fm.contentsOfDirectory(atPath: "\(root)/\(d)")) ?? []).filter { $0.hasSuffix(".jsonl") }
                .compactMap { try? fm.attributesOfItem(atPath: "\(root)/\(d)/\($0)")[.modificationDate] as? Date }
        }.max()
    }

    // MARK: Editing

    func move(_ id: Project.ID, before target: Project.ID?) {
        guard let from = projects.firstIndex(where: { $0.id == id }) else { return }
        let p = projects.remove(at: from)
        let to = target.flatMap { t in projects.firstIndex(where: { $0.id == t }) } ?? projects.endIndex
        projects.insert(p, at: to)
        save()
    }

    /// Swap places with the neighbour you can see (the list may be filtered).
    func nudge(_ id: Project.ID, by step: Int, among shown: [Project]) {
        guard let i = shown.firstIndex(where: { $0.id == id }), shown.indices.contains(i + step) else { return }
        if step < 0 {
            move(id, before: shown[i - 1].id)
        } else {
            move(shown[i + 1].id, before: id)
        }
    }

    func toggle(_ tag: String, on id: Project.ID) {
        guard let i = projects.firstIndex(where: { $0.id == id }) else { return }
        if let j = projects[i].tags.firstIndex(of: tag) {
            projects[i].tags.remove(at: j)
        } else {
            projects[i].tags.append(tag)
        }
        save()
    }

    func togglePin(_ id: Project.ID) {
        guard let i = projects.firstIndex(where: { $0.id == id }) else { return }
        projects[i].pinned.toggle()
        save()
    }

    /// nil clears the color.
    func setColor(_ name: String?, for tag: String) {
        tagColors[tag] = name
        save()
    }

    /// A project's row color comes from its first tag that has one.
    func color(of p: Project) -> String? {
        p.tags.lazy.compactMap { self.tagColors[$0] }.first
    }

    /// A worktree's own window color if it has one, else its project's.
    func windowColor(of place: Place, in p: Project) -> String? {
        worktreeColors[place.path] ?? p.color
    }

    /// Sets the window color of a project, or of one worktree alone. nil puts a
    /// worktree back on its project's color.
    func setWindowColor(_ hex: String?, for place: Place, in p: Project) {
        if place.path != p.main.path {
            worktreeColors[place.path] = hex
        } else if let hex, let i = projects.firstIndex(where: { $0.id == p.id }) {
            projects[i].color = hex
        } else {
            return
        }
        save()
    }

    // MARK: Actions

    static let tool = "\(NSHomeDirectory())/.local/bin/couchly"

    func open(_ path: String) {
        message = "Opening \((path as NSString).lastPathComponent)…"
        Task {
            let out = await Self.run(Self.tool, ["open", path]) ?? "couchly open failed"
            await MainActor.run { self.message = out.trimmingCharacters(in: .whitespacesAndNewlines) }
            await refreshStatus()
        }
    }

    /// `couchly ag` / `couchly codex` / `couchly opencode`: a WezTerm window running Antigravity, Codex
    /// or OpenCode in path.
    func openAntigravity(_ path: String) { openAgent("ag", "Antigravity", path) }
    func openCodex(_ path: String) { openAgent("codex", "Codex", path) }
    func openOpenCode(_ path: String) { openAgent("opencode", "OpenCode", path) }

    /// Open a row: Claude's folder, or another agent's session.
    func open(_ path: String, _ agent: String?) {
        switch agent {
        case "codex": openCodex(path)
        case "agy": openAntigravity(path)
        case "opencode": openOpenCode(path)
        default: open(path)
        }
    }

    private func openAgent(_ cmd: String, _ name: String, _ path: String) {
        message = "Opening \(name) in \((path as NSString).lastPathComponent)…"
        Task {
            let out = await Self.run(Self.tool, [cmd, path]) ?? "couchly \(cmd) failed"
            await MainActor.run { self.message = out.trimmingCharacters(in: .whitespacesAndNewlines) }
            await refreshStatus()
        }
    }

    /// `couchly new`: make a worktree of the repo at path (branch named from text by
    /// Haiku unless text already is a branch name) and open Claude in it.
    /// The list picks the new worktree up by itself (ProjectWatcher).
    func newWorktree(in path: String, from text: String) {
        message = "Making a worktree of \((path as NSString).lastPathComponent)…"
        Task {
            let out = await Self.run(Self.tool, ["new", path, text]) ?? "couchly new failed"
            let lines = out.split(separator: "\n").map(String.init)
            await MainActor.run { self.message = lines.last ?? "" }
            await refreshStatus()
        }
    }

    /// Make a folder for it, `git init` it and open Claude there. The list picks the
    /// folder up by itself (ProjectWatcher).
    func newProject(named name: String) {
        let dir = Self.projectsDir.appendingPathComponent(name)
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        } catch {
            message = "Couldn't make \(dir.path): \(error.localizedDescription)"
            return
        }
        message = "Made \(dir.path)"
        Task {
            _ = await Self.run("/usr/bin/git", ["init", "-q", "-b", "main", dir.path])
            await MainActor.run { self.open(dir.path) }
        }
    }

    /// Read Claude's last reply in path out loud; tapping again (any row) stops it.
    func speak(_ path: String) {
        let stopOnly = speaking != nil
        speaking = stopOnly ? nil : path
        message = stopOnly ? "Stopped reading" : "Reading the last reply in \((path as NSString).lastPathComponent)…"
        Task {
            let out = await Self.run(Self.tool, ["speak", path]) ?? "couchly speak failed"
            await MainActor.run {
                if self.speaking == path { self.speaking = nil }
                let said = out.trimmingCharacters(in: .whitespacesAndNewlines)
                if !stopOnly, !said.isEmpty { self.message = said }  // empty: stopped from another tap
            }
        }
    }

    func restoreAll() {
        busy = true
        message = "Reopening saved sessions…"
        Task {
            let out = await Self.run(Self.tool, ["restore"]) ?? "couchly restore failed"
            let lines = out.split(separator: "\n")
            await MainActor.run {
                self.busy = false
                self.message = lines.count > 1 ? "Reopened \(lines.count) windows" : (lines.first.map(String.init) ?? "")
            }
            await refreshStatus()
        }
    }

    // MARK: Processes

    /// Finder gives apps a bare PATH; `couchly` and git need Homebrew and ~/.local/bin.
    /// An app launched from a WezTerm pane inherits that pane's WEZTERM_UNIX_SOCKET, which
    /// goes dead when WezTerm restarts, and `wezterm cli` then fails instead of finding the
    /// live one. Dropping these lets it find WezTerm itself.
    private static let env: [String: String] = {
        var e = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("WEZTERM_") }
        e["PATH"] = "\(NSHomeDirectory())/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        return e
    }()

    static func runSync(_ exe: String, _ args: [String]) -> String? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = args
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        p.standardInput = FileHandle.nullDevice
        do { try p.run() } catch { return nil }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return p.terminationStatus == 0 ? String(data: data, encoding: .utf8) : String(data: data, encoding: .utf8).map { "error: \($0)" }
    }

    static func run(_ exe: String, _ args: [String]) async -> String? {
        await Task.detached { runSync(exe, args) }.value
    }
}
