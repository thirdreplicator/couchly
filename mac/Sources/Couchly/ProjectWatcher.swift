import CoreServices
import Foundation

/// Reloads the list when a project folder or a git worktree comes or goes, so a
/// `git worktree add/remove` shows up without Cmd+R.
///
/// FSEvents watches the projects folder (recursively) and ~/.worktrees. Most events are
/// ordinary file edits, so only these count:
///   - anything under a repo's `.git/worktrees/` (git adds and removes an entry
///     there for every worktree, wherever the worktree folder lives)
///   - a folder appearing or vanishing directly in the projects folder, a group
///     folder (archived, tmp) or ~/.worktrees
final class ProjectWatcher {
    private var stream: FSEventStreamRef?
    private let onChange: () -> Void
    private let roots: [String]
    private let shallow: Set<String>

    init(onChange: @escaping () -> Void) {
        self.onChange = onChange
        let projects = Store.projectsDir.path
        let worktrees = NSHomeDirectory() + "/.worktrees"
        roots = [projects, worktrees].filter { FileManager.default.fileExists(atPath: $0) }
        shallow = Set([projects, worktrees] + Store.containers.map { "\(projects)/\($0)" })
        start()
    }

    deinit {
        if let stream {
            FSEventStreamStop(stream)
            FSEventStreamInvalidate(stream)
            FSEventStreamRelease(stream)
        }
    }

    private func start() {
        guard !roots.isEmpty else { return }
        var context = FSEventStreamContext(
            version: 0, info: Unmanaged.passUnretained(self).toOpaque(),
            retain: nil, release: nil, copyDescription: nil)
        let callback: FSEventStreamCallback = { _, info, count, paths, _, _ in
            guard let info else { return }
            let me = Unmanaged<ProjectWatcher>.fromOpaque(info).takeUnretainedValue()
            let list = unsafeBitCast(paths, to: NSArray.self) as? [String] ?? []
            if list.prefix(count).contains(where: me.matters) { me.onChange() }
        }
        // Latency 1s coalesces a burst (a `git worktree remove` touches many files).
        guard let s = FSEventStreamCreate(
            nil, callback, &context, roots as CFArray,
            FSEventStreamEventId(kFSEventStreamEventIdSinceNow), 1.0,
            FSEventStreamCreateFlags(kFSEventStreamCreateFlagUseCFTypes))
        else { return }
        FSEventStreamSetDispatchQueue(s, .main)
        FSEventStreamStart(s)
        stream = s
    }

    /// Paths arrive as directories, usually with a trailing slash.
    private func matters(_ raw: String) -> Bool {
        let path = raw.hasSuffix("/") ? String(raw.dropLast()) : raw
        if path.contains("/.git/worktrees") { return true }
        return shallow.contains(path)
    }
}
