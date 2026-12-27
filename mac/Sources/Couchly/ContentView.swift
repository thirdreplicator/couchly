import AppKit
import SwiftUI

/// Sidebar choice: everything not archived, everything, only folders where something
/// waits for you, only folders with a Claude
/// window open, only folders with a phone session, or one tag.
enum Filter: Hashable {
    case active, all, needsYou, claude, phone, tag(String)

    /// Which sessions this filter is about, if any.
    var seat: Store.Seat? {
        switch self {
        case .claude: .desk
        case .phone: .phone
        default: nil
        }
    }
}

/// Colors a tag can have, saved by name in projects.json.
enum Palette {
    static let names = ["red", "orange", "yellow", "green", "mint", "teal", "blue", "indigo", "purple", "pink", "brown", "gray"]
    static func color(_ name: String?) -> Color? {
        switch name {
        case "red": .red
        case "orange": .orange
        case "yellow": .yellow
        case "green": .green
        case "mint": .mint
        case "teal": .teal
        case "blue": .blue
        case "indigo": .indigo
        case "purple": .purple
        case "pink": .pink
        case "brown": .brown
        case "gray": .gray
        default: nil
        }
    }
}

struct ContentView: View {
    @Environment(Store.self) private var store
    @State private var filter: Filter = .active
    @State private var search = ""
    @State private var newTagFor: Project?
    @State private var newWorktreeFor: Project?
    @State private var newProject = false
    @FocusState private var searching: Bool
    @State private var selection: String?
    /// Most used first, or the order you dragged them into.
    @AppStorage("sortByUse") private var byUse = true

    /// One row per session: a folder's own row is Claude's, and every other agent has one under it.
    /// Each project's main checkout comes first, then its worktrees.
    struct Row: Identifiable {
        var id: String { agent.map { "\(place.path)#\($0)" } ?? place.path }
        let project: Project
        let place: Place
        var agent: String?
        var isWorktree: Bool { place.path != project.main.path }
        var isMain: Bool { !isWorktree && agent == nil }
    }

    var rows: [Row] {
        visible.flatMap { p in
            // Under "Needs you", "Claude" and "Phone" a project keeps its main row (for context)
            // and only the worktrees that match.
            let trees = p.worktrees.filter { t in
                if filter == .needsYou { return store.needsYou(t.path) }
                return filter.seat.map { store.isRunning(t.path, on: $0) } ?? true
            }
            return ([p.main] + trees).flatMap { place in
                [Row(project: p, place: place)]
                    + agents(at: place.path).map { Row(project: p, place: place, agent: $0) }
            }
        }
    }

    /// The agents that get a row under this folder, as far as the filter is about them.
    func agents(at path: String) -> [String] {
        let all = store.otherAgents(path)
        return switch filter {
        case .needsYou: all.filter { store.isUnseen(path, $0) }
        case .claude: []
        case .phone: all.filter(store.agents(path, on: .phone).contains)
        default: all
        }
    }

    var visible: [Project] {
        let shown = filtered
        guard byUse else { return shown }
        // Most days used this week first; ties (and projects not used this week)
        // go by the past month, then 3 months, then all time, then name.
        let keyed = shown.map { ($0, store.usage($0)) }
        return keyed.sorted { a, b in
            if a.1 != b.1 { return a.1.lexicographicallyPrecedes(b.1, by: >) }
            return a.0.name.localizedCaseInsensitiveCompare(b.0.name) == .orderedAscending
        }.map(\.0)
    }

    /// Folders in the list with such a session (stale records for deleted folders don't count).
    func count(_ seat: Store.Seat) -> Int {
        store.projects.reduce(0) { n, p in
            n + ([p.main] + p.worktrees).filter { store.isRunning($0.path, on: seat) }.count
        }
    }

    var needsYouCount: Int {
        store.projects.reduce(0) { n, p in
            n + ([p.main] + p.worktrees).filter { store.needsYou($0.path) }.count
        }
    }

    var filtered: [Project] {
        store.projects.filter { p in
            let passes: Bool
            switch filter {
            case .active: passes = Store.hiddenTags.isDisjoint(with: p.tags)
            case .all: passes = true
            case .needsYou: passes = ([p.main] + p.worktrees).contains { store.needsYou($0.path) }
            case .claude: passes = store.isRunning(p, on: .desk)
            case .phone: passes = store.isRunning(p, on: .phone)
            case .tag(let t): passes = p.tags.contains(t)
            }
            return passes && (search.isEmpty || p.name.localizedCaseInsensitiveContains(search)
                || p.worktrees.contains { ($0.branch ?? "").localizedCaseInsensitiveContains(search)
                    || ($0.path as NSString).lastPathComponent.localizedCaseInsensitiveContains(search) })
        }
    }

    var body: some View {
        NavigationSplitView {
            List(selection: Binding(get: { filter }, set: { filter = $0 ?? .active })) {
                Label("Active", systemImage: "hammer").tag(Filter.active)
                Label("All", systemImage: "folder").tag(Filter.all)
                HStack {
                    Label("Needs you", systemImage: "bell")
                    Spacer()
                    Text("\(needsYouCount)").foregroundStyle(.secondary).monospacedDigit()
                }
                .tag(Filter.needsYou)
                .help("Only folders with a question for you, or finished work you have not looked at")
                HStack {
                    Label("Claude", systemImage: "sparkle")
                    Spacer()
                    Text("\(count(.desk))").foregroundStyle(.secondary).monospacedDigit()
                }
                .tag(Filter.claude)
                .help("Only folders with a Claude window open")
                HStack {
                    Label("Phone", systemImage: "iphone")
                    Spacer()
                    Text("\(count(.phone))").foregroundStyle(.secondary).monospacedDigit()
                }
                .tag(Filter.phone)
                .help("Only folders with a Claude session open on the phone")
                if store.projects.contains(where: \.pinned) {
                    // No tag, so these rows are not filters: double-click opens the project.
                    Section("Pinned") {
                        ForEach(store.projects.filter(\.pinned)) { p in
                            Label(p.name, systemImage: "pin")
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .contentShape(Rectangle())
                                .onTapGesture(count: 2) { store.open(p.main.path) }
                                .contextMenu {
                                    Button("Open Antigravity") { store.openAntigravity(p.main.path) }
                                    Button("Open Codex") { store.openCodex(p.main.path) }
                                    Button("Open OpenCode") { store.openOpenCode(p.main.path) }
                                    Button("Unpin from Sidebar") { store.togglePin(p.id) }
                                }
                                .help(p.main.path)
                        }
                    }
                }
                Section("Tags") {
                    ForEach(store.allTags, id: \.self) { t in
                        HStack {
                            Label(t, systemImage: t == "daily" ? "sun.max" : "tag")
                            if let c = Palette.color(store.tagColors[t]) {
                                Circle().fill(c).frame(width: 8, height: 8)
                            }
                            Spacer()
                            Text("\(store.projects.filter { $0.tags.contains(t) }.count)")
                                .foregroundStyle(.secondary).monospacedDigit()
                        }
                        .tag(Filter.tag(t))
                        .contextMenu { Menu("Color") { colorMenu(for: t) } }
                    }
                }
            }
            .navigationSplitViewColumnWidth(min: 150, ideal: 170)
        } detail: {
            VStack(spacing: 0) {
                searchBar
                // Plain List features only: gestures on the rows would swallow the
                // mouse-down that drag-to-reorder needs.
                List(selection: $selection) {
                    ForEach(rows) { r in
                        Group {
                            if let agent = r.agent {
                                AgentRow(path: r.place.path, agent: agent)
                            } else {
                                PlaceRow(place: r.place,
                                         title: r.isMain ? r.project.name
                                             : r.place.branch ?? (r.place.path as NSString).lastPathComponent,
                                         isMain: r.isMain, daily: r.isMain && r.project.tags.contains("daily"),
                                         tags: r.isMain ? r.project.tags : [],
                                         tint: store.windowColor(of: r.place, in: r.project),
                                         onNewWorktree: r.isMain && r.place.branch != nil ? { newWorktreeFor = r.project } : nil)
                            }
                        }
                            .padding(.leading, (r.isWorktree ? 20 : 0) + (r.agent == nil ? 0 : 20))
                            .listRowBackground(Palette.color(store.color(of: r.project)).map {
                                RoundedRectangle(cornerRadius: 5).fill($0.opacity(r.isMain ? 0.22 : 0.12))
                                    .padding(.horizontal, 6)
                            })
                            .tag(r.id)
                            .moveDisabled(byUse || !r.isMain)
                    }
                    .onMove(perform: move)
                }
                .contextMenu(forSelectionType: String.self) { ids in
                    if let r = rows.first(where: { ids.contains($0.id) }) {
                        if let agent = r.agent { agentMenu(r.place.path, agent) } else { menu(for: r) }
                    }
                } primaryAction: { ids in
                    rows.filter { ids.contains($0.id) }.forEach { store.open($0.place.path, $0.agent) }  // double-click or Return
                }
                .onChange(of: selection) { _, new in
                    if NSEvent.modifierFlags.contains(.shift), let r = rows.first(where: { $0.id == new }) {
                        store.open(r.place.path, r.agent)
                    }
                }
                .listStyle(.inset)
                .overlay {
                    if store.projects.isEmpty { ProgressView() }
                }
                Divider()
                HStack {
                    Text(store.message.isEmpty
                         ? (byUse ? "Double-click to open · Most used this week first, then this month, 3 months, all time"
                            : "Double-click to open · Drag to reorder · Right-click a tag to color it")
                         : store.message)
                        .lineLimit(1).truncationMode(.middle)
                        .foregroundStyle(.secondary)
                    Spacer()
                }
                .font(.callout)
                .padding(.horizontal, 12).padding(.vertical, 6)
            }
            .toolbar {
                ToolbarItem {
                    Button {
                        newProject = true
                    } label: {
                        Label("New Project", systemImage: "plus")
                    }
                    .help("Make a new folder in \(Store.projectsName) (a git repo) and open Claude there")
                }
                ToolbarItem {
                    Picker("Sort", selection: $byUse) {
                        Text("Most used").tag(true)
                        Text("My order").tag(false)
                    }
                    .pickerStyle(.segmented)
                    .help("Most used: by days used this week, then the past month, the past 3 months, all time")
                }
                ToolbarItem {
                    Button {
                        store.restoreAll()
                    } label: {
                        Label("Restore all (\(store.toReopen.count))", systemImage: "arrow.counterclockwise")
                            .labelStyle(.titleAndIcon)
                    }
                    .disabled(store.busy || store.toReopen.isEmpty)
                    .help("Reopen every Claude session that was running before the last shutdown, each on its own Desktop")
                }
            }
        }
        .sheet(item: $newTagFor) { p in
            NewTagSheet(project: p)
        }
        .sheet(item: $newWorktreeFor) { p in
            NewWorktreeSheet(project: p)
        }
        .sheet(isPresented: $newProject) {
            NewProjectSheet()
        }
    }

    /// Full-width search above the list (the toolbar's .searchable field is small and
    /// can't be made wider). Cmd+F focuses it, Escape clears it.
    private var searchBar: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField("Search projects and worktrees", text: $search)
                .textFieldStyle(.plain)
                .font(.title3)
                .focused($searching)
                .onExitCommand { search = ""; searching = false }
            if !search.isEmpty {
                Button { search = "" } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                }
                .buttonStyle(.borderless)
                .help("Clear search")
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(.quaternary.opacity(0.6), in: RoundedRectangle(cornerRadius: 8))
        .padding(.horizontal, 12).padding(.top, 10).padding(.bottom, 4)
        .background {
            Button("") { searching = true }.keyboardShortcut("f").hidden()
        }
    }

    @ViewBuilder
    private func colorMenu(for tag: String) -> some View {
        ForEach(Palette.names, id: \.self) { name in
            Toggle(name.capitalized, isOn: Binding(get: { store.tagColors[tag] == name },
                                                   set: { _ in store.setColor(name, for: tag) }))
        }
        Divider()
        Button("None") { store.setColor(nil, for: tag) }
    }

    @ViewBuilder
    private func windowColorMenu(for r: Row) -> some View {
        let now = store.windowColor(of: r.place, in: r.project).flatMap(Tint.hue)
        ForEach(Tint.choices, id: \.name) { choice in
            Toggle(choice.name, isOn: Binding(
                get: { now.map { Tint.distance($0, choice.hue) < 8 } ?? false },
                set: { _ in store.setWindowColor(Tint.picked(choice.hue), for: r.place, in: r.project) }))
        }
        if !r.isMain {
            Divider()
            Button("Same as Project") { store.setWindowColor(nil, for: r.place, in: r.project) }
                .disabled(store.worktreeColors[r.place.path] == nil)
        }
    }

    @ViewBuilder
    private func agentMenu(_ path: String, _ agent: String) -> some View {
        Button("Open \(Store.agentNames[agent] ?? agent)") { store.open(path, agent) }
        if store.isUnseen(path, agent) {
            Button("Mark as Seen") { store.markSeen(path, agent) }
        }
    }

    @ViewBuilder
    private func menu(for r: Row) -> some View {
        let project = r.project
        Button("Open Antigravity") { store.openAntigravity(r.place.path) }
        Button("Open Codex") { store.openCodex(r.place.path) }
        Button("Open OpenCode") { store.openOpenCode(r.place.path) }
        Button(store.speaking == r.place.path ? "Stop Reading" : "Read Last Reply Aloud") { store.speak(r.place.path) }
        if store.isUnseen(r.place.path, "claude") {
            Button("Mark as Seen") { store.markSeen(r.place.path, "claude") }
        }
        if r.place.branch != nil || !r.isMain {
            Button("Show Changes") { store.showChanges(r.place.path) }
        }
        if r.isMain && r.place.branch != nil {
            Button("New Worktree…") { newWorktreeFor = project }
        }
        Button("Show in Finder") {
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: r.place.path)])
        }
        Divider()
        Menu("Tags") {
            ForEach(store.allTags, id: \.self) { t in
                Toggle(t, isOn: Binding(get: { project.tags.contains(t) },
                                        set: { _ in store.toggle(t, on: project.id) }))
            }
            Divider()
            Button("New Tag…") { newTagFor = project }
        }
        if !project.tags.isEmpty {
            Menu("Tag Color") {
                ForEach(project.tags, id: \.self) { t in
                    Menu(t) { colorMenu(for: t) }
                }
            }
        }
        Menu("Window Color") { windowColorMenu(for: r) }
        Button(project.pinned ? "Unpin from Sidebar" : "Pin to Sidebar") { store.togglePin(project.id) }
        Divider()
        if !byUse {  // moving only shows in "My order"
            Button("Move to Top") { store.move(project.id, before: store.projects.first?.id) }
            Button("Move Up") { store.nudge(project.id, by: -1, among: visible) }
            Button("Move Down") { store.nudge(project.id, by: 1, among: visible) }
        }
    }

    /// Only project rows move (worktrees follow their project). The project lands
    /// before the next project row at or below the drop point.
    private func move(_ from: IndexSet, _ to: Int) {
        let rows = rows
        guard let i = from.first, rows[i].isMain else { return }
        let id = rows[i].project.id
        var target = rows[min(to, rows.count)...].first { $0.isMain && $0.project.id != id }?.project.id
        if target == nil, let last = visible.last, last.id != id,
           let j = store.projects.firstIndex(where: { $0.id == last.id }), j + 1 < store.projects.count {
            target = store.projects[j + 1].id  // dropped at the very bottom of a filtered list
        }
        store.move(id, before: target)
    }
}

/// A session of an agent other than Claude, under its folder's row.
struct AgentRow: View {
    @Environment(Store.self) private var store
    let path: String
    let agent: String

    var onDesk: Bool { store.agents(path, on: .desk).contains(agent) }
    var onPhone: Bool { store.agents(path, on: .phone).contains(agent) }

    var body: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(onDesk || onPhone ? Color.green : Color.clear)
                .overlay(Circle().strokeBorder(.quaternary, lineWidth: onDesk || onPhone ? 0 : 1))
                .frame(width: 8, height: 8)
            AgentLogo(agent: agent)
            Text(Store.agentNames[agent] ?? agent).lineLimit(1)
            if onPhone {
                Image(systemName: "iphone").foregroundStyle(.secondary).font(.caption).help("On the phone")
            }
            ForEach(["working", "done", "stopped"], id: \.self) { state in
                TurnPill(state: state, agents: store.agents(path, state).filter { $0 == agent })
            }
            Spacer()
        }
        .help(path)
    }
}

/// A folder, and Claude's session in it.
struct PlaceRow: View {
    @Environment(Store.self) private var store
    let place: Place
    let title: String
    let isMain: Bool
    let daily: Bool
    let tags: [String]
    let tint: String?
    var onNewWorktree: (() -> Void)?

    var isRunning: Bool { store.isRunning(place.path) }
    var onPhone: Bool {
        store.isRunning(place.path, on: .phone) || store.agents(place.path, on: .phone).contains("claude")
    }
    var isAsking: Bool { store.isAsking(place.path) }
    var onDesk: Bool { store.agents(place.path, on: .desk).contains("claude") }
    var hasClaude: Bool { isRunning || onDesk || onPhone }
    var wasOpen: Bool { store.toReopen.contains(place.path) }
    var doneToday: Bool { place.lastWorked.map(Calendar.current.isDateInToday) ?? false }

    var body: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(hasClaude ? Color.green : wasOpen ? Color.orange : Color.clear)
                .overlay(Circle().strokeBorder(.quaternary, lineWidth: hasClaude || wasOpen ? 0 : 1))
                .frame(width: 8, height: 8)
                .help(hasClaude ? "Claude is running here" : wasOpen ? "Was open before the last shutdown" : "")
            if !isMain {
                Image(systemName: "arrow.triangle.branch").foregroundStyle(.secondary).font(.caption)
            }
            Text(title).fontWeight(isMain ? .semibold : .regular)
                .lineLimit(1).layoutPriority(1)  // on a crowded row the labels give way, not the name
            // Claude's logo for a desk window, then the phone. Other agents have rows of their own.
            if onDesk { AgentLogos(agents: ["claude"], where_: "in a window") }
            if onPhone {
                HStack(spacing: 3) {
                    Image(systemName: "iphone").foregroundStyle(.secondary).font(.caption)
                    AgentLogos(agents: ["claude"], where_: "on the phone")
                }
            }
            if isAsking { QuestionPill() }
            ForEach(["working", "done", "stopped"], id: \.self) { state in
                TurnPill(state: state, agents: store.agents(place.path, state).filter { $0 == "claude" })
            }
            if !isMain, let t = store.trees[place.path] { TreeLabel(tree: t) }
            if isMain, let b = place.branch, b != "main", b != "master" {
                Text(b).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            ForEach(tags.filter { $0 != "daily" }, id: \.self) { t in
                let c = Palette.color(store.tagColors[t])
                Text(t).font(.caption2).lineLimit(1)
                    .padding(.horizontal, 5).padding(.vertical, 1)
                    .background(c.map { AnyShapeStyle($0.opacity(0.45)) } ?? AnyShapeStyle(.quaternary), in: Capsule())
            }
            Spacer()
            if daily && !doneToday {
                Text("not yet today").font(.caption).foregroundStyle(.orange)
            }
            // Fixed-width slots so the speaker icons line up down the list
            // whatever the "ago" text says and whether a row has a swatch.
            Group {
                if place.lastWorked != nil {
                    let on = store.speaking == place.path
                    Button { store.speak(place.path) } label: {
                        Image(systemName: on ? "stop.circle.fill" : "speaker.wave.2")
                            .foregroundStyle(on ? Color.accentColor : .secondary)
                    }
                    .buttonStyle(.borderless)
                    .help(on ? "Stop reading" : "Read Claude's last reply out loud")
                } else {
                    Color.clear  // keeps the slot so the dates line up
                }
            }
            .frame(width: 20, height: 16, alignment: .leading)
            Text(place.lastWorked.map(Self.ago) ?? "")
                .font(.caption).foregroundStyle(.secondary).monospacedDigit()
                .frame(width: 58, alignment: .leading)
            Group {
                if let c = Tint.swatch(tint) {
                    RoundedRectangle(cornerRadius: 3).fill(c).frame(width: 12, height: 12)
                        .help("WezTerm window color")
                }
            }
            .frame(width: 12)
            // Same slot on every row so the right edge lines up; only project rows
            // that are git repos get the button.
            Group {
                if let onNewWorktree {
                    Button(action: onNewWorktree) {
                        Image(systemName: "plus").foregroundStyle(.secondary)
                    }
                    .buttonStyle(.borderless)
                    .help("New worktree: type a branch name or describe the work")
                } else {
                    Color.clear  // an empty Group takes no width; this keeps the slot
                }
            }
            .frame(width: 16, height: 1)
        }
        .help(place.path)
    }

    static func ago(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return "today" }
        let days = Calendar.current.dateComponents([.day], from: Calendar.current.startOfDay(for: d),
                                                   to: Calendar.current.startOfDay(for: .now)).day ?? 0
        return days == 1 ? "yesterday" : days < 60 ? "\(days)d ago" : "\(days / 30)mo ago"
    }
}

struct NewTagSheet: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    let project: Project
    @State private var name = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("New tag for \(project.name)").font(.headline)
            TextField("Tag", text: $name).onSubmit(add)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Add", action: add).keyboardShortcut(.defaultAction)
                    .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20).frame(width: 300)
    }

    private func add() {
        let t = name.trimmingCharacters(in: .whitespaces).lowercased()
        if !t.isEmpty && !project.tags.contains(t) { store.toggle(t, on: project.id) }
        dismiss()
    }
}

/// Type a branch name or a description of the work; `couchly new` turns a
/// description into a branch name, makes the worktree and opens Claude there.
struct NewWorktreeSheet: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    let project: Project
    @State private var text = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("New worktree of \(project.name)").font(.headline)
            TextField("Branch name, or what the work is about", text: $text, axis: .vertical)
                .lineLimit(1...4)
                .onSubmit(make)
            Text("A description gets a short branch name from Haiku. The worktree goes in ~/.worktrees, off fresh main, and Claude opens there.")
                .font(.caption).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Create", action: make).keyboardShortcut(.defaultAction)
                    .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(20).frame(width: 420)
    }

    private func make() {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        store.newWorktree(in: project.main.path, from: t)
        dismiss()
    }
}

/// Name a new project: a folder in the projects folder with `git init`, then Claude opens there.
struct NewProjectSheet: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""

    private var clean: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var problem: String? {
        if clean.isEmpty { return nil }
        if clean.contains("/") || clean.hasPrefix(".") { return "Use a plain folder name." }
        if FileManager.default.fileExists(atPath: Store.projectsDir.appendingPathComponent(clean).path) {
            return "\(Store.projectsName)/\(clean) already exists."
        }
        return nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("New project").font(.headline)
            TextField("Folder name", text: $name).onSubmit(make)
            Text(problem ?? "Makes \(Store.projectsName)/\(clean.isEmpty ? "name" : clean), runs git init and opens Claude there.")
                .font(.caption).foregroundStyle(problem == nil ? .secondary : Color.red)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Create", action: make).keyboardShortcut(.defaultAction)
                    .disabled(clean.isEmpty || problem != nil)
            }
        }
        .padding(20).frame(width: 380)
    }

    private func make() {
        guard !clean.isEmpty, problem == nil else { return }
        store.newProject(named: clean)
        dismiss()
    }
}

/// Blue, slowly flashing label on a row whose Claude is waiting for an answer to its question.
struct QuestionPill: View {
    @State private var dim = false

    var body: some View {
        HStack(spacing: 3) {
            AgentLogo(agent: "claude", size: 11)
            Text("question").font(.caption2).foregroundStyle(.white)
        }
            .padding(.horizontal, 6).padding(.vertical, 1)
            .background(Color.blue, in: Capsule())
            .opacity(dim ? 0.35 : 1)
            .onAppear {
                withAnimation(.easeInOut(duration: 0.8).repeatForever(autoreverses: true)) { dim = true }
            }
            .help("Claude is waiting for your answer")
    }
}

/// "working" (quiet), "done" (green) or "stopped" (orange). `logos` says whose state it is, for rows
/// with more than one agent.
struct TurnPill: View {
    let state: String
    let agents: [String]

    var body: some View {
        if !agents.isEmpty {
            HStack(spacing: 3) {
                Text(state).font(.caption2)
                    .foregroundStyle(state == "working" ? AnyShapeStyle(.secondary) : AnyShapeStyle(.white))
            }
            .fixedSize()
            .padding(.horizontal, 6).padding(.vertical, 1)
            .background(state == "done" ? AnyShapeStyle(Color(red: 0.13, green: 0.5, blue: 0.25))
                        : state == "stopped" ? AnyShapeStyle(Color(red: 0.72, green: 0.36, blue: 0.0))
                        : AnyShapeStyle(.quaternary), in: Capsule())
            .help(agents.compactMap { Store.agentNames[$0] }.joined(separator: ", ")
                  + (state == "working" ? " is working" : state == "done" ? " finished; you have not looked yet"
                     : " broke off before finishing"))
        }
    }
}

/// What a worktree still needs before it can go: "3 changed", "2 to land" or "merged".
struct TreeLabel: View {
    let tree: TreeState

    private var text: String {
        var parts: [String] = []
        if tree.dirty > 0 { parts.append("\(tree.dirty) changed") }
        if tree.ahead > 0 { parts.append("\(tree.ahead) to land") }
        if parts.isEmpty && tree.merged { parts.append("merged") }
        return parts.joined(separator: " · ")
    }

    private var short: String {
        [tree.dirty > 0 ? "±\(tree.dirty)" : "", tree.ahead > 0 ? "↑\(tree.ahead)" : ""]
            .filter { !$0.isEmpty }.joined(separator: " ")
    }

    var body: some View {
        if !text.isEmpty {
            ViewThatFits(in: .horizontal) {
                Text(text).fixedSize()
                Text(short).fixedSize()  // a cut-off "3 changed" would read as a bare 3
                Color.clear.frame(width: 0, height: 1)
            }
            .font(.caption).foregroundStyle(.secondary).monospacedDigit()
                .help("Files not committed: \(tree.dirty). Commits not on main: \(tree.ahead)."
                      + (tree.merged ? " Its commits are all on main." : ""))
        }
    }
}

/// One coding agent's logo (claude, agy, codex, opencode). build.sh copies logos/agent-*.png
/// into the app's Resources.
struct AgentLogo: View {
    let agent: String
    var size: CGFloat = 14

    static var cache: [String: NSImage] = [:]
    static func image(_ agent: String) -> NSImage? {
        if let i = cache[agent] { return i }
        guard let url = Bundle.main.url(forResource: "agent-\(agent)", withExtension: "png"),
              let i = NSImage(contentsOf: url) else { return nil }
        cache[agent] = i
        return i
    }

    var body: some View {
        if let img = Self.image(agent) {
            Image(nsImage: img).resizable().interpolation(.high)
                .aspectRatio(contentMode: .fit).frame(width: size, height: size)
        } else {
            Text(Store.agentNames[agent] ?? agent).font(.caption2).foregroundStyle(.secondary)
        }
    }
}

/// The logos of the agents running in a row's folder, with a tooltip naming them.
struct AgentLogos: View {
    let agents: [String]
    let where_: String

    var body: some View {
        if !agents.isEmpty {
            HStack(spacing: 2) {
                ForEach(agents, id: \.self) { AgentLogo(agent: $0) }
            }
            .help(agents.compactMap { Store.agentNames[$0] }.joined(separator: ", ") + " running \(where_)")
        }
    }
}
