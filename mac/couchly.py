#!/usr/bin/env python3
"""couchly: bring back your Claude Code windows, and open agents from the Mac app or the phone.

  couchly restore   reopen the Claude sessions that were running before the last
                    shutdown, one WezTerm window each, at the spot and size
                    each window had when last saved
  couchly list      show what `couchly restore` would reopen
  couchly save      snapshot the Claude sessions and window spots right now
                    (a Stop hook runs it after every Claude reply; launchd every 5 min)
  couchly quit      save, then close every WezTerm window and quit WezTerm (-n: only save)
  couchly open DIR  bring up Claude for one folder: focus its window if Claude is
                    already running there, else open WezTerm and run `claude`, resuming
                    the session last saved for DIR (or the newest one there)
  couchly ag DIR    open a WezTerm window in DIR running Antigravity (`agy`),
                    resuming DIR's newest conversation if it has one
  couchly codex DIR the same with Codex
  couchly opencode DIR  the same with OpenCode, on the model named in the settings
  couchly status    JSON for the Couchly app: running and saved sessions per folder,
                    and each agent's turn (working, asking, done, stopped; seen or not)
  couchly seen DIR [AGENT]  mark the finished work in DIR as looked at
  couchly trees DIR...      JSON: changed files and commits to land, per worktree
  couchly diff DIR          open a WezTerm window with everything DIR changed since main
  couchly changes DIR       the same as JSON, for the phone app
  couchly session DIR       JSON for the phone server: the session `couchly open DIR` would
                    resume, and which Claudes run there now (desk windows, phone)
  couchly close DIR save, then close the WezTerm window running Claude in DIR, so
                    the phone can take the session over
  couchly new DIR TEXT      make a worktree of DIR's repo (~/.worktrees/<repo>-<branch>,
                    off freshly fetched main) and open Claude in it. TEXT is a branch
                    name, or a description that Haiku turns into one
  couchly worktree DIR TEXT the same, but opens nothing; prints the worktree folder
  couchly speak DIR read Claude's last reply in DIR out loud (with the Mac's `say` when
                    keys.env has no API key). Again stops it
  couchly tts [VOICE]       Markdown on stdin -> mp3 on stdout (for the phone server);
                    --list prints the voice names
  couchly register  SessionStart hook: record which session this Claude runs
  couchly unread    SessionStart and UserPromptSubmit hook: print the project's open notes for
                    Claude to read, later only the new ones
  couchly note TEXT [--to PROJECT]  leave a note for the agents that work in a project later
  couchly notes [PROJECT|ID]  list a project's open notes, or read one in full; `couchly done ID` closes one
  couchly chat [TEXT] [--room ROOM] [--wait SECONDS]  talk live with other agents
  couchly usage [DAYS]      about how many tokens of the agents' context notes and chat took
  couchly chat-server       the chat on its own, for a Mac without the phone server
                    (note, notes, done and chat take --help; see couchly_messages.py)

Settings: ~/.config/couchly/settings.json (see couchly_settings.py).

How it knows: a SessionStart hook calls `couchly register`, which writes
live/<claude pid>.json in ~/Library/Application Support/Couchly with the session id
and folder. `couchly save` keeps the ones whose Claude is still alive in
windows/<boot time>.json. After a reboot, `couchly restore` reads the newest
snapshot from an earlier boot and runs `claude --resume <id>` in each folder.

Window spots: `couchly save` finds each Claude's WezTerm window (Claude's tty ->
wezterm pane -> window -> title) and asks macOS (System Events, needs
Accessibility) where it is. If it can't see a window right now (another
desktop, or no permission under launchd), it keeps the last spot it knew.

Phone: the phone server (server/) runs Claude with no window and
sets COUCHLY_PHONE in its environment. `couchly register` marks those records
"remote". `couchly open` stops a remote Claude before it opens a window on the
same session, and `couchly close` does the reverse for the phone.

Desktops: `couchly-spaces` says which Desktop each
WezTerm window is on. macOS won't let us move a window to another Desktop, so
`couchly` switches to the saved Desktop first and opens the window there.
"""

import base64
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import couchly_messages  # noqa: E402
from couchly_settings import DATA, HOME, KEYS, OPENCODE_MODEL, SKIP_PERMISSIONS, find

LIVE = DATA / "live"
SNAPS = DATA / "windows"
# Last known window spot per folder. Outlives the session, so a closed window
# can come back where it was. Not in SNAPS: every *.json there is a snapshot.
SPOTS = DATA / "spots.json"
# Folder -> the days ("YYYY-MM-DD") Claude did any work there, for the
# Couchly app's "Most used" sort. Started from ~/.claude/history.jsonl.
USAGE = DATA / "usage.json"
# launchd's PATH has no Homebrew, so name wezterm by full path.
WEZTERM = shutil.which(find("wezterm")) or "/Applications/WezTerm.app/Contents/MacOS/wezterm"
# Without --no-auto-start, `wezterm cli` starts a mux server (a WezTerm with no
# window) when the app is closed, reports success, and panes open out of sight.
WEZCLI = [WEZTERM, "cli", "--no-auto-start"]
SPACES_TOOL = str(HOME / ".local" / "bin" / "couchly-spaces")
CLAUDE_HISTORY = HOME / ".claude" / "projects"
# What a new Claude window runs.
CLAUDE = "claude --dangerously-skip-permissions" if SKIP_PERMISSIONS else "claude"
# A Claude process: `claude`, its versioned binary, or the link the phone server starts it
# through, which is named after the project: ".../Couchly/bin/web (Claude 2.1.335)".
CLAUDE_BIN = re.compile("^(?:.*?" + re.escape(f"{DATA}/bin/") + r"[^/]* \(Claude [^)]*\)"
                        r"|\S*/\.local/share/claude/versions/\S+"
                        r"|(?:\S*/)?claude(?=\s|$))")
# Flags that pick a session; dropped when replaying the original command line.
SESSION_FLAGS = {"-c", "--continue", "-r", "--resume", "--session-id", "--fork-session"}
SESSION_FLAGS_WITH_VALUE = {"-r", "--resume", "--session-id"}


def ps(pid):
    """(ppid, command) for a pid, or None if it is gone."""
    out = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pid)],
                         capture_output=True, text=True).stdout.strip()
    if not out:
        return None
    ppid, _, cmd = out.partition(" ")
    return int(ppid), cmd.strip()


def claude_args(cmd):
    """The arguments after the Claude binary, minus the session-picking ones."""
    m = CLAUDE_BIN.search(cmd)
    if not m:
        return None
    try:
        args = shlex.split(cmd[m.end():])
    except ValueError:
        args = cmd[m.end():].split()
    keep, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        name = a.split("=", 1)[0]
        if name in SESSION_FLAGS:
            skip = name in SESSION_FLAGS_WITH_VALUE and "=" not in a
            continue
        keep.append(a)
    return keep


def is_claude(pid):
    info = ps(pid)
    return bool(info and CLAUDE_BIN.search(info[1]))


def boot_time():
    out = subprocess.run(["sysctl", "-n", "kern.boottime"],
                         capture_output=True, text=True).stdout
    return int(re.search(r"sec = (\d+)", out).group(1))


def register():
    data = json.load(sys.stdin)
    sid, cwd = data.get("session_id"), data.get("cwd") or os.getcwd()
    if not sid:
        return
    pid = os.getppid()
    for _ in range(10):  # walk up to the Claude process that ran this hook
        info = ps(pid)
        if not info:
            return
        args = claude_args(info[1])
        if args is not None:
            phone = "COUCHLY_PHONE" in os.environ and "--input-format" in args
            if not phone and {"-p", "--print"} & set(args):
                # A script's `claude -p`. It is not a window; don't pin its
                # session on a Claude further up.
                return
            LIVE.mkdir(parents=True, exist_ok=True)
            rec = {"pid": pid, "session_id": sid, "cwd": cwd, "args": args,
                   "time": int(time.time())}
            if phone:
                # No window (the phone server). Keep the flags a desk window
                # would use, so `couchly restore` can reopen it in WezTerm.
                rec["remote"] = True
                rec["args"] = shlex.split(CLAUDE)[1:]
            tmp = LIVE / f".{pid}.tmp"
            tmp.write_text(json.dumps(rec))
            tmp.replace(LIVE / f"{pid}.json")
            # Record where a new window opened now, not at the next save.
            subprocess.Popen([sys.executable, os.path.realpath(__file__), "save"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return
        pid = info[0]
        if pid <= 1:
            return


# Any Claude process, also one started through a link such as ".../Claude 2.1.346".
ANY_CLAUDE = re.compile(r"^(?:.*?/[^/]*\bClaude \d[\d.]*\)?|\S*/\.local/share/claude/versions/\S+"
                        r"|(?:\S*/)?claude)(?=\s|$)")


def someone_is_there():
    """True when a person talks to the Claude that ran this hook, at the desk or on the phone.
    A script's `claude -p` should get the prompt it was given and nothing more."""
    pid = os.getppid()
    for _ in range(10):
        info = ps(pid)
        if not info:
            return False
        m = ANY_CLAUDE.search(info[1])
        if m:
            args = info[1][m.end():].split()
            return "--permission-prompt-tool" in args or not {"-p", "--print"} & set(args)
        pid = info[0]
    return False


def unread():
    data = json.load(sys.stdin)
    sid, cwd = data.get("session_id"), data.get("cwd") or os.getcwd()
    if sid and someone_is_there():
        start = data.get("hook_event_name") == "SessionStart"
        text = couchly_messages.session_start(sid, cwd, data.get("source")) if start else couchly_messages.notes_for_hook(sid, cwd, True)
        if text:
            print(text)
            couchly_messages.count(couchly_messages.session_name(sid), "at start" if start else "with a prompt",
                                   len(text.encode("utf-8", "replace")))


def running():
    """Records for Claude processes that are alive now. Prunes the rest."""
    recs = []
    for f in LIVE.glob("*.json") if LIVE.exists() else []:
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if is_claude(rec["pid"]):
            recs.append(rec)
        else:
            f.unlink(missing_ok=True)
    return sorted(recs, key=lambda r: r["time"])


WEZ_ID = "com.github.wez.wezterm"
AX_WINDOWS = f"""
tell application "System Events" to tell (first process whose bundle identifier is "{WEZ_ID}")
  set out to ""
  repeat with w in windows
    set {{x, y}} to position of w
    set {{ww, hh}} to size of w
    set out to out & x & tab & y & tab & ww & tab & hh & tab & name of w & linefeed
  end repeat
  return out
end tell"""


def plain_title(t):
    """Title without Claude's spinner glyph or WezTerm's "[1/2] " tab prefix."""
    return re.sub(r"^(\[\d+/\d+\]\s*)?\W*", "", t or "").strip()


def screen_frames():
    """({window_id: [x, y, w, h]} for windows macOS can see now, {tty: window_id})."""
    try:
        panes = json.loads(subprocess.run(
            [*WEZCLI, "list", "--format", "json"],
            capture_output=True, text=True, timeout=5).stdout)
        ax = subprocess.run(["osascript", "-e", AX_WINDOWS],
                            capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}, {}
    gui = []  # (plain title, frame)
    for line in ax.splitlines():
        parts = line.split("\t", 4)
        if len(parts) == 5:
            gui.append((plain_title(parts[4]), [int(float(v)) for v in parts[:4]]))
    frames = {}
    for wid in {p["window_id"] for p in panes}:
        titles = {plain_title(p["title"]) for p in panes if p["window_id"] == wid} - {""}
        hits = [f for t, f in gui if t in titles]
        if len(hits) == 1:  # skip windows whose title is ambiguous
            frames[wid] = hits[0]
    return frames, {p["tty_name"]: p["window_id"] for p in panes}


def spaces():
    """`couchly-spaces list` output, or {} if the helper is missing or fails."""
    try:
        return json.loads(subprocess.run([SPACES_TOOL, "list"], capture_output=True,
                                         text=True, timeout=5).stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def desktop_windows():
    """[(bounds, desktop number)] for every WezTerm window on any Desktop."""
    return [(w["bounds"], w["desktop"]) for w in spaces().get("windows", [])]


def desktop_of(frame, on_desktop):
    """The Desktop of the one window whose bounds match frame, else None."""
    if not frame:
        return None
    hits = {d for b, d in on_desktop if all(abs(a - c) <= 3 for a, c in zip(b, frame))}
    return hits.pop() if len(hits) == 1 else None


def switch_desktop(n):
    return bool(n) and subprocess.run([SPACES_TOOL, "switch", str(n)]).returncode == 0


def tty_of(pid):
    t = subprocess.run(["ps", "-o", "tty=", "-p", str(pid)],
                       capture_output=True, text=True).stdout.strip()
    return f"/dev/{t}" if t and t != "??" else None


def load_spots():
    try:
        return json.loads(SPOTS.read_text())
    except (OSError, ValueError):
        return {}


def load_usage():
    try:
        return json.loads(USAGE.read_text())
    except (OSError, ValueError):
        pass
    days = {}  # first run: every day you typed a prompt, per folder
    try:
        with open(HOME / ".claude" / "history.jsonl") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    day = time.strftime("%Y-%m-%d", time.localtime(r["timestamp"] / 1000))
                    days.setdefault(r["project"], set()).add(day)
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return {k: sorted(v) for k, v in days.items()}


def note_usage(recs):
    """Mark today for each folder whose session wrote its transcript today."""
    usage, today, changed = load_usage(), time.strftime("%Y-%m-%d"), not USAGE.exists()
    for r in recs:
        t = history_dir(r["cwd"]) / f"{r['session_id']}.jsonl"
        try:
            if time.strftime("%Y-%m-%d", time.localtime(t.stat().st_mtime)) != today:
                continue
        except OSError:
            continue
        days = usage.setdefault(r["cwd"], [])
        if today not in days:
            days.append(today)
            changed = True
    if changed:  # kept forever: the app's last tie-break is all-time use
        tmp = USAGE.with_name(f".{os.getpid()}.usage.tmp")
        tmp.write_text(json.dumps({k: v for k, v in usage.items() if v}, indent=1))
        tmp.replace(USAGE)


def save():
    recs = running()
    if not recs:
        return  # never replace a good snapshot with an empty one
    note_usage(recs)
    SNAPS.mkdir(parents=True, exist_ok=True)
    snap = SNAPS / f"{boot_time()}.json"
    try:
        known = {s["session_id"]: s for s in json.loads(snap.read_text())["sessions"]}
    except (OSError, ValueError, KeyError):
        known = {}
    frames, tty_window = screen_frames()
    on_desktop = desktop_windows()
    for r in recs:
        wid = tty_window.get(tty_of(r["pid"]))
        old = known.get(r["session_id"], {})
        r["frame"] = frames.get(wid) or old.get("frame")
        # couchly-spaces sees windows on every Desktop, so match by the last known
        # spot even when System Events can't see the window right now.
        r["desktop"] = desktop_of(r["frame"], on_desktop) or old.get("desktop")
    tmp = SNAPS / f".{os.getpid()}.tmp"
    tmp.write_text(json.dumps({"saved": int(time.time()), "sessions": recs}, indent=1))
    tmp.replace(snap)
    spots = load_spots()
    for r in recs:
        if r["frame"]:
            spots[r["cwd"]] = {"frame": r["frame"], "desktop": r["desktop"]}
    tmp.write_text(json.dumps(spots, indent=1))
    tmp.replace(SPOTS)
    for old in sorted(SNAPS.glob("*.json"))[:-10]:  # keep the last 10 boots
        old.unlink()


def last_snapshot():
    """Newest snapshot from before this boot; this boot's if it is the only one."""
    snaps = sorted(SNAPS.glob("*.json")) if SNAPS.exists() else []
    now = f"{boot_time()}.json"
    earlier = [s for s in snaps if s.name != now]
    pick = earlier[-1] if earlier else (snaps[-1] if snaps else None)
    return json.loads(pick.read_text()) if pick else None


def to_restore(live=None):
    """Saved sessions to reopen: skip any whose folder already has a Claude
    running (resumed, or a newer conversation started since), so Restore all
    never opens a second window there. A live Claude's cwd can be a subfolder."""
    snap = last_snapshot()
    if not snap:
        return []
    live = running() if live is None else live
    busy = [r["cwd"] for r in live]
    def taken(folder):
        return any(c == folder or c.startswith(folder.rstrip("/") + "/") for c in busy)
    return [s for s in snap["sessions"] if not taken(s["cwd"])]


def wezterm_ready():
    """True only for the WezTerm app: a mux server answers the CLI but has no windows."""
    sockets = (HOME / ".local" / "share" / "wezterm").glob("gui-sock-*")
    pids = [s.name.rsplit("-", 1)[1] for s in sockets]
    gui = any("wezterm-gui" in (ps(p) or (0, ""))[1] for p in pids if p.isdigit())
    return gui and subprocess.run([*WEZCLI, "list"], capture_output=True).returncode == 0


def start_wezterm():
    if wezterm_ready():
        return
    subprocess.run(["open", "-a", "WezTerm"])
    for _ in range(40):
        time.sleep(0.25)
        if wezterm_ready():
            return
    sys.exit("WezTerm did not start.")


def hold_file(mark):
    return SNAPS / f".hold-{re.sub(r'[^A-Za-z0-9]', '-', mark)}"


def spawn(cwd, cmd, marks, frame=None, mark=None):
    """Open a WezTerm window in cwd running cmd, then a login shell."""
    if frame and mark:
        # Hold a unique title so we can find the window and move it before
        # Claude starts and retitles it. place() removes the hold file once
        # the window is in its spot; give up waiting after 3 seconds.
        marks[mark] = frame
        hold = hold_file(mark)
        hold.touch()
        cmd = (f"printf '\\033]2;{mark}\\007'; "
               f"for i in {{1..30}}; do [ -e {shlex.quote(str(hold))} ] || break; sleep 0.1; done; "
               f"{cmd}")
    return subprocess.run([*WEZCLI, "spawn", "--new-window", "--cwd", cwd,
                           "--", "zsh", "-lic", f"{cmd}; exec zsh -il"],
                          capture_output=True, text=True, check=True).stdout.strip()


def restore():
    todo = to_restore()
    if not todo:
        print("Nothing to reopen.")
        return
    start_wezterm()
    home_desktop = spaces().get("active")
    # One Desktop at a time: go there, open its windows, place them while
    # System Events can still see them, then move on.
    for desk in sorted({s.get("desktop") or 0 for s in todo}):
        if desk and not switch_desktop(desk):
            print(f"could not go to Desktop {desk}; opening its windows here")
        marks = {}  # temporary window title -> frame
        for s in todo:
            if (s.get("desktop") or 0) != desk:
                continue
            cwd = s["cwd"] if os.path.isdir(s["cwd"]) else str(HOME)
            cmd = " ".join(["claude", *map(shlex.quote, s["args"]),
                            "--resume", shlex.quote(s["session_id"])])
            spawn(cwd, cmd, marks, s.get("frame"), f"couchly:{s['session_id'][:8]}")
            print(f"reopened {cwd}" + (f" on Desktop {desk}" if desk else ""))
        place(marks)
    switch_desktop(home_desktop)


def history_dir(folder):
    """Where Claude Code keeps the transcripts of sessions run in folder."""
    return CLAUDE_HISTORY / re.sub(r"[^A-Za-z0-9]", "-", folder)


def saved_session(folder):
    """The newest saved session for folder that Claude can still resume."""
    snaps = sorted(SNAPS.glob("*.json"), reverse=True) if SNAPS.exists() else []
    for snap in snaps:
        try:
            sessions = json.loads(snap.read_text())["sessions"]
        except (OSError, ValueError, KeyError):
            continue
        for s in sorted(sessions, key=lambda s: s["time"], reverse=True):
            if s["cwd"] == folder and (history_dir(folder) / f"{s['session_id']}.jsonl").exists():
                return s
    return None


def newest_subfolder(folder):
    """The subfolder of folder with the most recent Claude session, if any."""
    prefix = history_dir(folder).name + "-"
    newest = None
    for d in CLAUDE_HISTORY.glob(prefix + "*"):
        for f in d.glob("*.jsonl"):
            if newest is None or f.stat().st_mtime > newest.stat().st_mtime:
                newest = f
    if not newest:
        return None
    with newest.open() as fh:  # the encoded name is lossy; the transcript has the real cwd
        for line in fh:
            cwd = json.loads(line).get("cwd")
            if cwd:
                return cwd if cwd.startswith(folder + "/") and os.path.isdir(cwd) else None
    return None


def focus(rec):
    """Bring the WezTerm window running this Claude to the front, on its Desktop."""
    saved = saved_session(rec["cwd"])
    if saved and saved["session_id"] == rec["session_id"]:
        switch_desktop(saved.get("desktop"))
    # Only wezterm can raise one exact window, and its CLI has no command for
    # it. Setting a user variable on the pane reaches the "user-var-changed"
    # handler in ~/.config/wezterm/wezterm.lua, which picks the tab and raises
    # the window. Without that handler, `open -a` still brings WezTerm forward.
    tty = tty_of(rec["pid"])
    if tty:
        stamp = base64.b64encode(str(time.time()).encode()).decode()
        try:
            with open(tty, "w") as t:
                t.write(f"\033]1337;SetUserVar=couchly_focus={stamp}\007")
        except OSError:
            pass
    subprocess.run(["open", "-a", "WezTerm"])


def work_folder(folder):
    """The folder Claude runs in for a project folder."""
    folder = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        sys.exit(f"no such folder: {folder}")
    if not any(history_dir(folder).glob("*.jsonl")):
        # Some projects are only ever worked on from a subfolder
        # (shop/website); go where the work is.
        folder = newest_subfolder(folder) or folder
    return folder


def wait_gone(pids, seconds=5):
    for _ in range(seconds * 10):
        if not any(is_claude(p) for p in pids):
            return
        time.sleep(0.1)


def open_folder(folder):
    folder = work_folder(folder)
    mark_seen(folder, "claude")
    live = [r for r in running() if r["cwd"] == folder]
    remote = [r["pid"] for r in live if r.get("remote")]
    if remote:
        # The phone has this session. Stop its Claude so two don't write to
        # one transcript, then open the window as usual.
        for pid in remote:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        wait_gone(remote)
        live = [r for r in live if not r.get("remote")]
    if live:
        focus(live[-1])
        print(f"focused the Claude already running in {folder}")
        return
    saved = saved_session(folder)
    if saved:
        cmd = f"{CLAUDE} --resume {shlex.quote(saved['session_id'])}"
    elif any(history_dir(folder).glob("*.jsonl")):
        cmd = f"{CLAUDE} --continue"
    else:
        cmd = CLAUDE
    start_wezterm()
    # Put the window back where this folder's last one was.
    spot = load_spots().get(folder) or {}
    switch_desktop(spot.get("desktop"))
    marks = {}
    spawn(folder, cmd, marks, spot.get("frame"), f"couchly:{os.getpid()}")
    place(marks)
    subprocess.run(["open", "-a", "WezTerm"])
    print(f"{cmd} in {folder}")


AGY_HISTORY = HOME / ".gemini" / "antigravity-cli" / "history.jsonl"


def agy_conversation(folder):
    """The newest Antigravity conversation started in folder, from agy's prompt history."""
    newest = None
    try:
        lines = AGY_HISTORY.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            h = json.loads(line)
        except ValueError:
            continue
        ws = h.get("workspace")
        if ws and os.path.realpath(ws) == folder and h.get("conversationId"):
            newest = h["conversationId"]  # the file is in time order
    return newest


def trust_agy(folder):
    """Add folder to agy's trustedWorkspaces, as answering yes to its "trust this folder?" does."""
    path = AGY_HISTORY.parent / "settings.json"
    try:
        settings = json.loads(path.read_text())
    except (OSError, ValueError):
        settings = {}
    trusted = settings.setdefault("trustedWorkspaces", [])
    if folder not in trusted:
        trusted.append(folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2) + "\n")


def open_agent(folder, name, trust, start, resume):
    """A WezTerm window in folder running another coding agent (Antigravity, Codex),
    resuming its newest session there, on the Desktop of folder's Claude window."""
    folder = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        sys.exit(f"no such folder: {folder}")
    mark_seen(folder, {"Antigravity": "agy"}.get(name, name.lower()))
    if SKIP_PERMISSIONS:
        trust(folder)
    cmd = resume(folder) or start
    start_wezterm()
    switch_desktop((load_spots().get(folder) or {}).get("desktop"))
    spawn(folder, cmd, {})
    subprocess.run(["open", "-a", "WezTerm"])
    print(f"{'started' if cmd == start else 'resumed'} {name} in {folder}")


def open_agy(folder):
    start = "agy --dangerously-skip-permissions" if SKIP_PERMISSIONS else "agy"
    open_agent(folder, "Antigravity", trust_agy, start,
               lambda f: (c := agy_conversation(f)) and f"{start} --conversation {shlex.quote(c)}")


CODEX = HOME / ".codex"


def codex_session(folder):
    """The newest Codex session started in folder. Each rollout file under
    ~/.codex/sessions starts with a session_meta line holding its cwd; the
    file names sort in time order."""
    newest = None
    for f in sorted((CODEX / "sessions").glob("*/*/*/rollout-*.jsonl")):
        try:
            with open(f) as fh:
                meta = json.loads(fh.readline()).get("payload") or {}
        except (OSError, ValueError):
            continue
        if meta.get("thread_source") == "subagent":
            continue  # a helper Codex started itself; it cannot be resumed
        cwd = meta.get("cwd")
        if cwd and os.path.realpath(cwd) == folder and meta.get("id"):
            newest = meta["id"]
    return newest


def trust_codex(folder):
    """Mark folder trusted in ~/.codex/config.toml, as answering yes to Codex's trust prompt does."""
    path = CODEX / "config.toml"
    try:
        text = path.read_text()
    except OSError:
        text = ""
    head = f'[projects.{json.dumps(folder)}]'
    if head not in text:
        sep = "" if not text or text.endswith("\n") else "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'{text}{sep}\n{head}\ntrust_level = "trusted"\n')


def open_codex(folder):
    flag = " --dangerously-bypass-approvals-and-sandbox" if SKIP_PERMISSIONS else ""
    open_agent(folder, "Codex", trust_codex, f"codex{flag}",
               lambda f: (c := codex_session(f)) and f"codex resume{flag} {shlex.quote(c)}")


def opencode_session(folder):
    """The newest OpenCode session started in folder (`opencode session list`
    gives each session's directory, newest first)."""
    try:
        out = subprocess.run([find("opencode"), "session", "list", "--format", "json"], cwd=folder,
                             capture_output=True, text=True, timeout=30).stdout
        sessions = json.loads(out or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    mine = [x for x in sessions if x.get("id") and x.get("directory")
            and os.path.realpath(x["directory"]) == folder]
    return max(mine, key=lambda x: x.get("updated", 0))["id"] if mine else None


def open_opencode(folder):
    start = shlex.quote(find("opencode")) + (f" -m {shlex.quote(OPENCODE_MODEL)}" if OPENCODE_MODEL else "")
    open_agent(folder, "OpenCode", lambda f: None, start,
               lambda f: (c := opencode_session(f)) and f"{start} -s {shlex.quote(c)}")


BRANCH_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")


def slug(text, words=4):
    return "-".join(re.findall(r"[a-z0-9]+", text.lower())[:words])


def branch_name(text):
    """TEXT as typed if it already is a branch name, else a short one from Haiku.
    Haiku runs in an empty folder with no session saved, so the naming call
    leaves no transcript for `couchly open` to resume."""
    text = text.strip()
    if BRANCH_NAME.fullmatch(text) and not text.endswith((".", "/", ".lock")) and ".." not in text:
        return text
    prompt = ("Reply with only a git branch name for this work: kebab-case, 2 to 4 words, "
              "no prefix like feature/, no quotes.\n\n" + text)
    try:
        out = subprocess.run([find("claude"), "-p", "--model", "haiku",
                              "--no-session-persistence", "--setting-sources", "", prompt],
                             cwd="/tmp", capture_output=True, text=True, timeout=60,
                             stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    lines = out.strip().splitlines()
    return slug(lines[-1] if lines else "", 5) or slug(text) or "work"


def make_worktree(folder, text):
    """Name the branch and make a worktree for it, off freshly fetched main unless the
    branch is there already. Returns (branch, worktree folder)."""
    top = subprocess.run(["git", "-C", folder, "rev-parse", "--path-format=absolute",
                          "--git-common-dir"], capture_output=True, text=True)
    if top.returncode:
        sys.exit(f"{folder} is not a git repo")
    repo = str(Path(top.stdout.strip()).parent)  # the main checkout, even from a worktree
    branch = branch_name(text)
    dest = HOME / ".worktrees" / f"{os.path.basename(repo)}-{branch.replace('/', '-')}"
    if dest.exists():
        sys.exit(f"{dest} already exists")
    if git(repo, "remote", "get-url", "origin"):
        try:  # offline is fine: work from what was fetched last
            subprocess.run(["git", "-C", repo, "fetch", "--quiet", "origin"], capture_output=True,
                           timeout=60, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        except subprocess.TimeoutExpired:
            pass

    def has(ref):
        return git(repo, "rev-parse", "-q", "--verify", ref + "^{commit}") is not None

    if has(f"refs/heads/{branch}"):
        args = [str(dest), branch]
    elif has(f"refs/remotes/origin/{branch}"):
        args = ["--track", "-b", branch, str(dest), f"origin/{branch}"]
    else:
        base = next((b for b in ("origin/HEAD", "origin/main", "origin/master", "main", "master", "HEAD")
                     if has(b)), None)
        if not base:
            sys.exit(f"nothing committed yet in {repo}")
        args = ["--no-track", "-b", branch, str(dest), base]
    dest.parent.mkdir(exist_ok=True)
    made = subprocess.run(["git", "-C", repo, "worktree", "add", *args],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if made.returncode:
        sys.exit(made.stderr.strip() or f"git worktree add {branch} failed")
    return branch, str(dest)


def new_worktree(folder, text):
    """`couchly new DIR TEXT`: make the worktree, then open Claude in it."""
    branch, dest = make_worktree(folder, text)
    open_folder(dest)
    print(f"made worktree {branch}")


def session(folder):
    """JSON for the phone server: what `couchly open` would resume in folder."""
    folder = work_folder(folder)
    live = [r for r in running() if r["cwd"] == folder]
    saved = saved_session(folder)
    print(json.dumps({
        "folder": folder,
        "session_id": live[-1]["session_id"] if live else saved["session_id"] if saved else None,
        "has_history": any(history_dir(folder).glob("*.jsonl")),
        "desk": [r["pid"] for r in live if not r.get("remote")],
        "remote": [r["pid"] for r in live if r.get("remote")],
    }))


def close_folder(folder):
    """Close the WezTerm window running Claude in folder. Its spot is saved first."""
    folder = work_folder(folder)
    live = [r for r in running() if r["cwd"] == folder and not r.get("remote")]
    if not live:
        return
    save()
    out = subprocess.run([*WEZCLI, "list", "--format", "json"],
                         capture_output=True, text=True).stdout
    try:
        panes = {p["tty_name"]: p["pane_id"] for p in json.loads(out)}
    except ValueError:
        panes = {}
    for r in live:
        pane = panes.get(tty_of(r["pid"]))
        if pane is not None:
            subprocess.run([*WEZCLI, "kill-pane", "--pane-id", str(pane)])
        else:
            try:
                os.kill(r["pid"], signal.SIGTERM)
            except OSError:
                pass
    wait_gone([r["pid"] for r in live])
    print(f"closed {len(live)} Claude window(s) in {folder}")


# ---- turns: is each agent working, done, stopped or asking, and have you seen it

# {"since": t, "sessions": {folder: {agent: {"path"|"id", "phone"}}}, "seen": {folder: {agent: t}}}
TURNS = DATA / "turns.json"
TURNS_KEEP = 7 * 86400   # seconds a finished phone session stays listed
AWAY = 120               # seconds without a key or mouse before a window in front counts as unwatched
OPENCODE_DB = HOME / ".local" / "share" / "opencode" / "opencode.db"


def lines_backward(path, block=256 * 1024):
    """The lines of a file as bytes, last one first."""
    with open(path, "rb") as f:
        pos, carry = f.seek(0, 2), b""
        while pos:
            n = min(block, pos)
            pos -= n
            f.seek(pos)
            parts = (f.read(n) + carry).split(b"\n")
            carry = parts[0]
            yield from reversed(parts[1:])
        yield carry


def stamp(text):
    try:
        return datetime.fromisoformat((text or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def claude_transcript(rec):
    t = history_dir(rec["cwd"]) / f"{rec.get('session_id')}.jsonl"
    if t.exists():
        return str(t)
    files = list(history_dir(rec["cwd"]).glob("*.jsonl"))
    return str(max(files, key=lambda f: f.stat().st_mtime)) if files else None


def claude_turn(path):
    """(state, time) from the last message of a Claude transcript. States: working,
    asking (an AskUserQuestion with no answer yet), done, stopped (an API error),
    idle (you interrupted it, or nothing said yet)."""
    for raw in lines_backward(path):
        if b'"isSidechain":true' in raw or (b'"type":"assistant"' not in raw and b'"type":"user"' not in raw):
            continue
        try:
            e = json.loads(raw)
        except ValueError:
            continue  # still being written
        if e.get("type") not in ("assistant", "user") or e.get("isMeta") or e.get("isCompactSummary"):
            continue
        t, m = stamp(e.get("timestamp")), e.get("message") or {}
        content = m.get("content")
        blocks = [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []
        if e["type"] == "assistant":
            if any(c.get("type") == "tool_use" and c.get("name") == "AskUserQuestion" for c in blocks):
                return "asking", t
            if e.get("isApiErrorMessage"):
                return "stopped", t
            return ("working" if m.get("stop_reason") in (None, "tool_use") else "done"), t
        text = content if isinstance(content, str) else "".join(c.get("text", "") for c in blocks)
        if text.startswith("[Request interrupted"):
            return "idle", t
        if text.startswith(("<command-", "<local-command-", "<bash-")):
            continue  # /model, !ls and so on: Claude was not asked for anything
        return "working", t
    return "idle", 0


def codex_turn(path):
    for raw in lines_backward(path):
        if b'"task_' not in raw and b'"turn_aborted"' not in raw:
            continue
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        state = {"task_started": "working", "task_complete": "done",
                 "turn_aborted": "idle"}.get((e.get("payload") or {}).get("type"))
        if e.get("type") == "event_msg" and state:
            return state, stamp(e.get("timestamp"))
    return "idle", 0


def codex_file(folder):
    """The rollout file last written by a Codex session of folder."""
    files = (CODEX / "sessions").glob("*/*/*/rollout-*.jsonl")
    for f in sorted(files, key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            with open(f) as fh:
                meta = json.loads(fh.readline()).get("payload") or {}
        except (OSError, ValueError):
            continue
        if meta.get("thread_source") != "subagent" and meta.get("cwd") \
                and os.path.realpath(meta["cwd"]) == folder:
            return str(f)
    return None


def opencode_rows(sql, arg):
    try:
        db = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=2)
        try:
            return db.execute(sql, (arg,)).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return []


def opencode_id(folder):
    rows = opencode_rows("select id from session where directory = ? and parent_id is null "
                         "order by time_updated desc limit 1", folder)
    return rows[0][0] if rows else None


def opencode_turn(sid):
    rows = opencode_rows("select time_created, data from message where session_id = ? "
                         "order by time_created desc limit 1", sid)
    if not rows:
        return "idle", 0
    m = json.loads(rows[0][1])
    t = ((m.get("time") or {}).get("completed") or rows[0][0]) / 1000
    if m.get("error"):
        return ("idle" if m["error"].get("name") == "MessageAbortedError" else "stopped"), t
    if m.get("role") == "assistant" and m.get("finish") not in (None, "tool-calls"):
        return "done", t
    return "working", t


def turn_of(agent, key):
    try:
        return {"claude": claude_turn, "codex": codex_turn, "opencode": opencode_turn}[agent](key)
    except (OSError, ValueError, KeyError):
        return "idle", 0


@contextmanager
def turns_file():
    """The TURNS data, saved on the way out if changed. Locked: the app, the phone server
    and `couchly open` all write it."""
    with open(TURNS.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            text = TURNS.read_text()
            data = json.loads(text)
        except (OSError, ValueError):
            # First run: everything that finished before now counts as seen.
            text, data = "", {"since": time.time(), "sessions": {}, "seen": {}}
        yield data
        new = json.dumps(data, indent=1)
        if new != text:
            tmp = TURNS.with_name(f".{os.getpid()}.turns.tmp")
            tmp.write_text(new)
            tmp.replace(TURNS)


def mark_seen(folder, agent=None):
    """You have looked at agent's work in folder (every agent's, without one)."""
    folder = os.path.realpath(os.path.expanduser(folder))
    with turns_file() as data:
        for a in [agent] if agent else data["sessions"].get(folder, {}):
            data["seen"].setdefault(folder, {})[a] = time.time()


def watched_tty():
    """The tty of the WezTerm pane you are looking at: WezTerm is the app in front and
    the keyboard or mouse was used in the last AWAY seconds. None otherwise."""
    def out(*cmd):
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    try:
        if WEZ_ID not in out("lsappinfo", "info", "-only", "bundleid", out("lsappinfo", "front").strip()):
            return None
        idle = re.search(r'"HIDIdleTime" = (\d+)', out("ioreg", "-c", "IOHIDSystem", "-d", "4"))
        if not idle or int(idle.group(1)) / 1e9 > AWAY:
            return None
        clients = json.loads(out(*WEZCLI, "list-clients", "--format", "json"))
        pane = min(clients, key=lambda c: c["idle_time"]["secs"])["focused_pane_id"]
        return next((p["tty_name"] for p in json.loads(out(*WEZCLI, "list", "--format", "json"))
                     if p["pane_id"] == pane), None)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return None


def turns(live, others):
    """[{folder, agent, state, t, unseen}] for `couchly status`. A desk session leaves the list
    when its window closes. A phone session stays until seen, because the phone server
    ends idle ones. Antigravity's files can't be read, so it has no entry."""
    now, alive = time.time(), {}
    for r in live:
        if path := claude_transcript(r):
            alive[r["cwd"], "claude"] = {"path": path, "phone": bool(r.get("remote"))}
    for folder, agent, phone, _ in others:
        key = codex_file(folder) if agent == "codex" else opencode_id(folder) if agent == "opencode" else None
        if key:
            alive[folder, agent] = {"path": key, "phone": phone}
    tty = watched_tty()
    watched = {(r["cwd"], "claude") for r in live if tty and tty_of(r["pid"]) == tty}
    watched |= {(folder, agent) for folder, agent, _, t in others if tty and t == tty}
    res = []
    with turns_file() as data:
        for folder, agent in watched:
            data["seen"].setdefault(folder, {})[agent] = now
        known = {(f, a): s for f, by in data["sessions"].items() for a, s in by.items() if s["phone"]}
        known.update(alive)
        data["sessions"] = {}
        for (folder, agent), s in sorted(known.items()):
            state, t = turn_of(agent, s["path"])
            if (folder, agent) not in alive:
                if now - t > TURNS_KEEP or not os.path.isdir(folder):
                    continue
                if state in ("working", "asking"):
                    state = "stopped"  # it ended in the middle of a turn
            data["sessions"].setdefault(folder, {})[agent] = s
            seen = max(data["since"], data["seen"].get(folder, {}).get(agent, 0))
            res.append({"folder": folder, "agent": agent, "state": state, "t": t,
                        "unseen": state in ("done", "stopped") and t > seen})
        data["seen"] = {f: by for f, by in data["seen"].items() if f in data["sessions"]}
    return res


# ---- git state of worktrees

def git(folder, *args):
    # No optional locks, so a look never gets in the way of an agent's own git command.
    p = subprocess.run(["git", "--no-optional-locks", "-C", folder, *args], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None


def main_branch(folder):
    return next((b for b in ("main", "master")
                 if git(folder, "rev-parse", "-q", "--verify", f"refs/heads/{b}")), None)


def tree_state(folder):
    """{dirty: changed files, ahead: commits local main lacks, merged}. A commit that was
    rebased onto main counts as landed. A new branch with no commits of its own is not merged."""
    lines = git(folder, "status", "--porcelain")
    base = main_branch(folder)
    if lines is None or not base:
        return None
    ahead = int(git(folder, "rev-list", "--count", "--cherry-pick", "--right-only", "--no-merges",
                    f"{base}...HEAD") or 0)
    own = int(git(folder, "rev-list", "--count", f"{base}..HEAD") or 0) > 0
    if not ahead and not own:
        branch = git(folder, "branch", "--show-current")
        own = bool(branch) and ": commit" in (git(folder, "reflog", "show", branch) or "")
    return {"dirty": len(lines.splitlines()), "ahead": ahead, "merged": not ahead and own}


def trees(folders):
    """JSON folder -> tree_state, for the app's worktree rows."""
    with ThreadPoolExecutor(8) as pool:
        print(json.dumps({f: s for f, s in zip(folders, pool.map(tree_state, folders)) if s}))


def diff_base(folder):
    """The commit where folder left main."""
    if git(folder, "rev-parse", "HEAD") is None:
        sys.exit(f"nothing committed yet in {folder}")
    base = main_branch(folder)
    return (base and git(folder, "merge-base", base, "HEAD")) or "HEAD"


DIFF_MAX = 400_000  # characters of diff the phone gets


def changes(folder):
    """JSON {branch, new, diff, cut}: what show_diff shows. `new` lists files git does not track yet."""
    folder = os.path.realpath(os.path.expanduser(folder))
    diff = subprocess.run(["git", "--no-optional-locks", "-c", "core.quotepath=false", "-C", folder, "diff",
                           "--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/", diff_base(folder)],
                          capture_output=True, check=True).stdout.decode(errors="replace")
    new = (git(folder, "ls-files", "--others", "--exclude-standard", "-z") or "").split("\0")
    cut = len(diff) > DIFF_MAX
    print(json.dumps({"branch": git(folder, "branch", "--show-current") or "", "new": [f for f in new if f],
                      "diff": diff[:DIFF_MAX].rpartition("\n")[0] if cut else diff, "cut": cut}))


def show_diff(folder):
    """A WezTerm window with everything folder changed since it left main, committed or not."""
    folder = os.path.realpath(os.path.expanduser(folder))
    base = diff_base(folder)
    start_wezterm()
    switch_desktop((load_spots().get(folder) or {}).get("desktop"))
    spawn(folder, "{ git -c color.status=always status -sb; echo; "
                  f"git diff --color=always {base}; }} | less -R", {})
    subprocess.run(["open", "-a", "WezTerm"])
    print(f"changes in {folder}")


# Other coding agents, by executable name. Keys match the phone server's AGENTS.
AGENT_EXES = {"agy": "agy", "codex": "codex", "opencode": "opencode"}
# The phone server runs phone agents through links named "<project> (Antigravity)" etc.
PHONE_AGENT = re.compile(re.escape(f"{DATA}/bin/") + r"[^/]* \((Antigravity|Codex|OpenCode)\)")
PHONE_TAGS = {"Antigravity": "agy", "Codex": "codex", "OpenCode": "opencode"}


def other_agents():
    """[(cwd, agent, on_phone, tty)] for Antigravity, Codex and OpenCode processes alive now.
    Claude is left out: running() already knows those."""
    out = subprocess.run(["ps", "-axo", "pid=,tty=,command="], capture_output=True, text=True).stdout
    found = {}
    for line in out.splitlines():
        pid, tty, cmd = (line.split(None, 2) + ["", "", ""])[:3]
        tty = f"/dev/{tty}"
        if m := PHONE_AGENT.search(cmd):
            found[pid] = (PHONE_TAGS[m.group(1)], True, tty)
            continue
        words = cmd.split()
        exe = os.path.basename(words[0]) if words else ""
        if exe == "node" and len(words) > 1:  # npm launchers: node .../bin/opencode
            exe = os.path.basename(words[1])
        # A desk agent has a terminal. Codex's background daemon and ChatGPT.app's helpers have none.
        if exe in AGENT_EXES and "app-server" not in words and "?" not in tty:
            found[pid] = (AGENT_EXES[exe], False, tty)
    if not found:
        return []
    out = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(found)],
                         capture_output=True, text=True).stdout
    res, pid = set(), None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("n") and pid in found:
            res.add((os.path.realpath(line[1:]), *found[pid]))
    return sorted(res)


def status():
    """JSON for the Couchly app."""
    live = running()
    others = other_agents()
    agents = {}  # folder -> {"desk": [...], "phone": [...]}
    for cwd, agent, phone in [(r["cwd"], "claude", bool(r.get("remote"))) for r in live] + [o[:3] for o in others]:
        side = agents.setdefault(cwd, {"desk": [], "phone": []})["phone" if phone else "desk"]
        if agent not in side:
            side.append(agent)
    now = turns(live, others)
    print(json.dumps({
        "running": sorted({r["cwd"] for r in live}),
        # Which agents run where (claude, agy, codex, opencode), at the desk and for the phone.
        "agents": agents,
        # Claude is waiting for an answer to its question here.
        "asking": [t["folder"] for t in now if t["state"] == "asking"],
        # Each agent's state (working, asking, done, stopped, idle), when it got there, and
        # whether you have yet to see it. The one place this is worked out.
        "turns": now,
        # The ones with no window: Claude running for the phone (the phone server).
        "remote": sorted({r["cwd"] for r in live if r.get("remote")}),
        "to_reopen": [s["cwd"] for s in to_restore(live)],
        # Days with Claude work, per folder (subfolders and worktrees
        # separately; the app adds them up per project).
        "used": load_usage(),
    }))


def place(marks):
    """Move and resize each window found by its temporary title."""
    for _ in range(12):
        if not marks:
            return
        time.sleep(0.25)
        for mark, (x, y, w, h) in list(marks.items()):
            script = (f'tell application "System Events" to tell (first process whose '
                      f'bundle identifier is "{WEZ_ID}")\n'
                      f'set w to (first window whose name is "{mark}")\n'
                      f'set position of w to {{{x}, {y}}}\n'
                      f'set size of w to {{{w}, {h}}}\nend tell')
            if subprocess.run(["osascript", "-e", script],
                              capture_output=True).returncode == 0:
                del marks[mark]
                hold_file(mark).unlink(missing_ok=True)
    for mark in marks:
        hold_file(mark).unlink(missing_ok=True)
    if marks:
        print(f"could not place {len(marks)} window(s); check Accessibility for WezTerm")


def quit_all():
    """Save, then close every WezTerm pane and quit WezTerm."""
    save()
    snap = SNAPS / f"{boot_time()}.json"
    n = len(json.loads(snap.read_text())["sessions"]) if snap.exists() else 0
    print(f"saved {n} Claude session(s); closing WezTerm")
    if "-n" in sys.argv:
        return
    # Run detached: this command itself usually lives in a WezTerm pane,
    # and closing that pane must not stop the rest of the job.
    script = (
        f"for p in $({shlex.join(WEZCLI)} list --format json | {shlex.quote(sys.executable)} "
        "-c 'import json,sys; "
        "print(\" \".join(str(x[\"pane_id\"]) for x in json.load(sys.stdin)))'); "
        f"do {shlex.join(WEZCLI)} kill-pane --pane-id $p; done; "
        "sleep 1; osascript -e 'quit app \"WezTerm\"'; "
        "sleep 3; pkill -x wezterm-gui")
    subprocess.Popen(["/bin/sh", "-c", script], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def show():
    snap = last_snapshot()
    if not snap:
        print("No snapshot yet.")
        return
    print("Snapshot from", time.strftime("%Y-%m-%d %H:%M", time.localtime(snap["saved"])))
    todo = {s["session_id"] for s in to_restore()}
    for s in snap["sessions"]:
        state = "will reopen" if s["session_id"] in todo else "running"
        desk = f"Desktop {s['desktop']}" if s.get("desktop") else "Desktop ?"
        print(f"  {state:12} {desk:10} {s['cwd']}  {s['session_id'][:8]}")


SPEAK_PID = DATA / "speak.pid"


def last_reply(folder):
    """Claude's text after the last prompt you typed, in folder's newest session."""
    dirs = [history_dir(folder)] + sorted(CLAUDE_HISTORY.glob(history_dir(folder).name + "-*"))
    files = [f for d in dirs for f in d.glob("*.jsonl")]
    if not files:
        return ""
    parts = []
    with max(files, key=lambda f: f.stat().st_mtime).open() as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("isSidechain") or d.get("isMeta"):
                continue
            c = (d.get("message") or {}).get("content")
            if d.get("type") == "user" and (isinstance(c, str) or any(
                    isinstance(b, dict) and b.get("type") == "text" for b in c or [])):
                parts = []  # a new prompt: the reply starts over
            elif d.get("type") == "assistant" and isinstance(c, list):
                parts += [b["text"] for b in c if b.get("type") == "text" and b.get("text")]
    return "\n\n".join(parts)


def speakable(md):
    """Markdown as it should sound: no code, tables, links or markup."""
    md = re.sub(r"```.*?(```|\Z)", " ", md, flags=re.S)
    lines = [l for l in md.splitlines() if not re.match(r"\s*\|", l)]
    t = "\n".join(lines)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*]\s+", "", t, flags=re.M)
    t = re.sub(r"[*_`]+", "", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def chunks(text, limit=3000):
    """Split at paragraph breaks so each request stays under the API's limit."""
    out, cur = [], ""
    for p in re.split(r"\n\s*\n", text):
        while len(p) > limit:  # one huge paragraph: cut at a sentence end
            cut = p.rfind(". ", 0, limit) + 1 or limit
            out.append(p[:cut]); p = p[cut:].lstrip()
        if cur and len(cur) + len(p) + 2 > limit:
            out.append(cur); cur = ""
        cur = f"{cur}\n\n{p}" if cur else p
    return out + ([cur] if cur else [])


def env_key(name):
    """An API key from the environment, or from a NAME=value line in keys.env."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        for line in KEYS.read_text().splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip().strip("'\"") or None
    except OSError:
        pass
    return None


def openai_key():
    return env_key("OPENAI_API_KEY")


def gemini_key():
    return env_key("GEMINI_API_KEY")


def openrouter_key():
    return env_key("OPENROUTER_API_KEY")


def any_tts_key():
    return openrouter_key() or gemini_key() or openai_key()


# Voices for reading replies: name -> (provider, its voice, who it should sound like).
# The phone app shows these names in this order, the first usable one being the default.
# ElevenLabs and Gemini voices are listed only once their key is in keys.env.
# ElevenLabs Eleven v4, through OpenRouter (no ElevenLabs account needed): the most expressive,
# $0.08 per 1,000 characters, about 9 cents a reply. It takes its mood from the text, so `who`
# is unused there; its voice is one of ElevenLabs' premade voices by name.
# Gemini 3.8 Flash-Lite TTS: about 0.9 cents a minute of speech (1.8 from 2027-01-01);
# it acts out the style it is told. OpenAI gpt-4o-mini-tts: about 1.5 cents a minute.
GEMINI_TTS = "gemini-3.8-flash-lite-tts"
STYLE = ("Read this aloud like a friend telling you something they find interesting: warm, "
         "expressive and lively, with a natural rise and fall, varied pace, and real pauses. "
         "Never flat or robotic.")
ELEVENLABS_TTS = "elevenlabs/eleven-v4"


def cents_per_1k():
    """What 1,000 characters of a reply cost to voice, by provider, in US cents. OpenAI's is
    about a minute of speech at 1.5 cents; Gemini Flash-Lite doubles on 2027-01-01."""
    import datetime
    return {"elevenlabs": 8.0, "openai": 1.4,
            "gemini": 1.6 if datetime.date.today() >= datetime.date(2027, 1, 1) else 0.8}


VOICES = {
    "ElevenLabs British man": ("elevenlabs", "george", ""),
    "ElevenLabs British man, crisp": ("elevenlabs", "daniel", ""),
    "ElevenLabs British woman": ("elevenlabs", "lily", ""),
    "Gemini British man": ("gemini", "Charon", "A British man with a natural southern English accent."),
    "Gemini British man, lively": ("gemini", "Puck", "A British man with a natural southern English accent."),
    "Gemini British woman": ("gemini", "Sulafat", "A British woman with a natural southern English accent."),
    "British man": ("openai", "fable", "A British man with a natural southern English accent."),
    "British man, deep": ("openai", "onyx", "A British man with a deep voice and a natural southern English accent."),
    "British woman": ("openai", "sage", "A British woman with a natural southern English accent."),
    "American man": ("openai", "ash", "An American man with a natural, easygoing accent."),
    "American woman": ("openai", "coral", "An American woman with a natural, easygoing accent."),
}


def voices():
    """The usable voice names and the default: the first, so ElevenLabs when it has a key."""
    keys = {"elevenlabs": openrouter_key(), "gemini": gemini_key()}
    names = [n for n, v in VOICES.items() if keys.get(v[0], True)]
    return names, names[0] if names else "British man"


def tts(text, voice=None):
    """One chunk of speech: ("mp3", bytes) from ElevenLabs or OpenAI, or ("pcm", bytes) from Gemini,
    the PCM being 16-bit mono at 24 kHz."""
    import base64, urllib.request
    names, default = voices()
    provider, name, who = VOICES[voice if voice in names else default]
    if provider == "elevenlabs":
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/audio/speech",
            data=json.dumps({"model": ELEVENLABS_TTS, "input": text, "voice": name,
                             "response_format": "mp3"}).encode(),
            headers={"Authorization": f"Bearer {openrouter_key()}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return "mp3", r.read()
    if provider == "gemini":
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS}:generateContent",
            data=json.dumps({
                "contents": [{"parts": [{"text": f"{who} {STYLE}\n\n{text}"}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": name}}}},
            }).encode(),
            headers={"x-goog-api-key": gemini_key(), "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=90) as r:
            d = json.load(r)
        return "pcm", base64.b64decode(d["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
    req = urllib.request.Request(
        "https://api.openai.com/v1/audio/speech",
        data=json.dumps({"model": "gpt-4o-mini-tts", "voice": name, "input": text,
                         "response_format": "mp3", "instructions": f"{who} {STYLE}"}).encode(),
        headers={"Authorization": f"Bearer {openai_key()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return "mp3", r.read()


def mp3(kind, audio):
    """Speech from tts() as mp3 bytes."""
    if kind == "mp3":
        return audio
    return subprocess.run([find("lame"), "--silent", "-r", "-s", "24", "--bitwidth", "16", "--signed",
                           "--little-endian", "-m", "m", "-b", "64", "-", "-"],
                          input=audio, capture_output=True, check=True).stdout


def tts_stdout():
    """Markdown on stdin -> one mp3 on stdout. The phone server's /api/speak uses it.
    `couchly tts VOICE` picks one of VOICES; `couchly tts --list` prints their names as JSON."""
    from concurrent.futures import ThreadPoolExecutor
    voice = sys.argv[2] if len(sys.argv) > 2 else None
    if voice == "--list":
        names, default = voices()
        rate = cents_per_1k()
        print(json.dumps({"voices": names, "default": default,
                          "cents_per_1k": {n: rate[VOICES[n][0]] for n in names}}))
        return
    text = speakable(sys.stdin.read())
    if not text:
        sys.exit("nothing to read")
    if not any_tts_key():
        sys.exit(f"no API key in {KEYS}")
    with ThreadPoolExecutor(4) as pool:
        parts = list(pool.map(lambda p: tts(p, voice), chunks(text)))
    if parts[0][0] == "pcm":  # raw samples join end to end; encode once
        sys.stdout.buffer.write(mp3("pcm", b"".join(a for _, a in parts)))
    else:  # mp3 frames join end to end
        for _, a in parts:
            sys.stdout.buffer.write(a)


def stop_speaking():
    """Stop a reading in progress. True if one was running."""
    try:
        pid = int(SPEAK_PID.read_text())
        if "speak" in (ps(pid) or (0, ""))[1]:
            os.killpg(pid, signal.SIGTERM)
            return True
    except (OSError, ValueError):
        pass
    return False


def speak(folder):
    """Read Claude's last reply in folder out loud. Run again to stop."""
    if stop_speaking():
        SPEAK_PID.unlink(missing_ok=True)
        print("Stopped reading")
        return
    text = speakable(last_reply(folder))
    if not text:
        print("No reply to read")
        return
    os.setpgrp()  # so a second `couchly speak` can stop us and the player together
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # run cleanup on stop
    SPEAK_PID.write_text(str(os.getpid()))
    try:
        parts = chunks(text)
        if not any_tts_key():
            subprocess.run(["say", text])
        else:
            import queue, tempfile, threading
            q = queue.Queue()

            def fetch():  # fetch the next chunk while the current one plays
                for p in parts:
                    try:
                        q.put(mp3(*tts(p)))
                    except Exception as e:
                        q.put(e); return
                q.put(None)
            threading.Thread(target=fetch, daemon=True).start()
            done = 0
            while (audio := q.get()) is not None:
                if isinstance(audio, Exception):
                    # API down or key gone: finish with the Mac's own voice
                    subprocess.run(["say", "\n\n".join(parts[done:])])
                    break
                with tempfile.NamedTemporaryFile(suffix=".mp3") as f:
                    f.write(audio); f.flush()
                    subprocess.run(["afplay", f.name])
                done += 1
        print("Done reading")
    finally:
        try:
            if SPEAK_PID.read_text() == str(os.getpid()):
                SPEAK_PID.unlink()
        except OSError:
            pass


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "new" and len(sys.argv) > 3:
        return new_worktree(sys.argv[2], " ".join(sys.argv[3:]))
    if cmd == "worktree" and len(sys.argv) > 3:  # for the phone: make it, open nothing
        return print(make_worktree(sys.argv[2], " ".join(sys.argv[3:]))[1])
    if cmd == "seen" and len(sys.argv) > 2:
        return mark_seen(*sys.argv[2:4])
    if cmd in ("note", "notes", "done", "chat", "usage"):
        return couchly_messages.command(sys.argv[1:])
    if cmd == "chat-server":
        return couchly_messages.chat_server()
    if cmd == "trees":
        return trees(sys.argv[2:])
    if cmd in ("diff", "open", "ag", "codex", "opencode", "session", "close", "speak", "changes") and len(sys.argv) > 2:
        return {"open": open_folder, "ag": open_agy, "codex": open_codex, "opencode": open_opencode,
                "session": session, "diff": show_diff, "changes": changes,
                "close": close_folder, "speak": speak}[cmd](sys.argv[2])
    {"register": register, "unread": unread, "save": save, "restore": restore, "list": show, "quit": quit_all,
     "status": status, "tts": tts_stdout}.get(cmd, lambda: sys.exit(__doc__))()


if __name__ == "__main__":
    main()
