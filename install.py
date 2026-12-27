#!/usr/bin/env python3
"""Install Couchly on this Mac, or bring an installed one up to date.

  python3 install.py              the Mac app, the phone server and the Claude Code hooks
  python3 install.py --uninstall  take all of that out again; settings and sessions stay

What it touches: ~/Applications/Couchly.app, ~/.local/bin/couchly and couchly-spaces, two
launchd jobs in ~/Library/LaunchAgents, four hooks in ~/.claude/settings.json, and one
`tailscale serve` address that only your own Tailscale devices can reach.
"""
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "mac"))
from couchly_settings import CONFIG, HOME, PATH, SETTINGS, SKIP_PERMISSIONS  # noqa: E402

PORT, HTTPS_PORT = SETTINGS["port"], SETTINGS["https_port"]
TAILSCALE_APP = "/Applications/Tailscale.app"
TAILSCALE = shutil.which("tailscale", path=PATH) or TAILSCALE_APP + "/Contents/MacOS/Tailscale"
SIGN_IN = 10 * 60  # seconds to wait for someone to sign in to Tailscale
AGENTS = HOME / "Library/LaunchAgents"
LOGS = HOME / "Library/Logs/Couchly"
COMMAND = HOME / ".local/bin/couchly"
CLAUDE_SETTINGS = HOME / ".claude/settings.json"
SERVER, SAVER = "com.davidbeckwith.couchly.server", "com.davidbeckwith.couchly.save"
JOBS = {
    SERVER: {"ProgramArguments": ["/usr/bin/python3", str(HERE / "server/server.py")], "KeepAlive": True,
             "RunAtLoad": True, "ThrottleInterval": 10,
             "StandardOutPath": str(LOGS / "server.log"), "StandardErrorPath": str(LOGS / "server.log")},
    SAVER: {"ProgramArguments": [str(COMMAND), "save"], "StartInterval": 300, "RunAtLoad": True},
}
UNREAD = {"command": "$HOME/.local/bin/couchly unread 2>/dev/null || true", "timeout": 10}
HOOKS = [
    ("SessionStart", {"command": "$HOME/.local/bin/couchly register 2>/dev/null || true", "timeout": 10}),
    ("SessionStart", UNREAD),
    ("UserPromptSubmit", UNREAD),
    ("Stop", {"command": "($HOME/.local/bin/couchly save >/dev/null 2>&1 &); true", "timeout": 5}),
]


def tailscale(*args):
    return subprocess.run([TAILSCALE, *args], capture_output=True, text=True, timeout=30)


def get_tailscale():
    """Offer to install Tailscale with Homebrew; stops when that is not possible or not wanted."""
    print("Couchly needs Tailscale, which is not installed yet. Tailscale creates a private network of\n"
          "trusted computers and phones that you own or control. Your phone uses it to reach this Mac\n"
          "from anywhere, and the Mac stays closed to the rest of the internet.\n", flush=True)
    by_hand = "Install Tailscale (https://tailscale.com/download), sign in, then run this again."
    brew = shutil.which("brew", path=PATH)
    if not brew or not sys.stdin.isatty():
        sys.exit(by_hand)
    try:
        yes = input("Install it now with Homebrew? It may ask for your Mac password. [Y/n] ")
    except EOFError:
        yes = "n"
    if yes.strip().lower() not in ("", "y", "yes"):
        sys.exit(by_hand)
    if subprocess.run([brew, "install", "--cask", "tailscale-app"]).returncode or not os.path.exists(TAILSCALE):
        sys.exit("Homebrew could not install Tailscale. " + by_hand)


def tailscale_state():
    try:
        return json.loads(tailscale("status", "--json").stdout)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return {}  # the app is still starting


def my_name():
    """This Mac's Tailscale name, after helping to install Tailscale and sign in if needed."""
    if not os.path.exists(TAILSCALE):
        get_tailscale()
    state = tailscale_state()
    if state.get("BackendState") != "Running":
        if not os.path.isdir(TAILSCALE_APP) or not sys.stdin.isatty():
            sys.exit("Tailscale is installed but not connected. Connect it, then run this again.")
        subprocess.run(["open", TAILSCALE_APP])
        print("Tailscale is open. Follow its steps, allow what macOS asks about, and sign in.\n"
              "Waiting for it to connect (Ctrl+C stops)...", flush=True)
        end = time.time() + SIGN_IN
        while state.get("BackendState") != "Running":
            if time.time() > end:
                sys.exit("Tailscale is still not connected. Sign in, then run this again.")
            time.sleep(2)
            state = tailscale_state()
        print("Tailscale is connected.")
    return state["Self"]["DNSName"].rstrip(".")


def check_ports(name):
    """Stop when something else already uses the ports, so nothing of yours gets replaced."""
    target = f"http://127.0.0.1:{PORT}"
    try:
        web = json.loads(tailscale("serve", "status", "--json").stdout or "{}")
    except ValueError:
        web = {}
    now = (web.get("Web") or {}).get(f"{name}:{HTTPS_PORT}", {}).get("Handlers", {})
    if (now and now != {"/": {"Proxy": target}}) or (not now and str(HTTPS_PORT) in (web.get("TCP") or {})):
        sys.exit(f"`tailscale serve` already uses port {HTTPS_PORT} for something else. "
                 f"Put \"https_port\": 8443 in {CONFIG / 'settings.json'} and run this again.")
    if (web.get("AllowFunnel") or {}).get(f"{name}:{HTTPS_PORT}"):
        sys.exit(f"Port {HTTPS_PORT} is open to the whole internet (Tailscale Funnel). "
                 f"Turn that off first: tailscale funnel --https={HTTPS_PORT} off")
    if not (AGENTS / f"{SERVER}.plist").exists():
        for key in ("port", "chat_port"):
            if listening(SETTINGS[key]):
                sys.exit(f"Port {SETTINGS[key]} is taken. Put another \"{key}\" in {CONFIG / 'settings.json'} "
                         "and run this again.")


def listening(port=PORT):
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


def link_command():
    COMMAND.parent.mkdir(parents=True, exist_ok=True)
    if COMMAND.exists() and not COMMAND.is_symlink():
        sys.exit(f"{COMMAND} is some other program. Move it away and run this again.")
    if COMMAND.is_symlink():
        COMMAND.unlink()
    COMMAND.symlink_to(HERE / "mac/couchly.py")


def set_hooks(on):
    """Put Couchly's hooks into Claude Code's settings (or take them out); the rest stays."""
    text = CLAUDE_SETTINGS.read_text() if CLAUDE_SETTINGS.exists() else "{}"
    try:
        s = json.loads(text)
    except ValueError:
        sys.exit(f"{CLAUDE_SETTINGS} is not valid JSON, so it was left alone. Fix it and run this again.")
    hooks = s.setdefault("hooks", {})
    for event, hook in HOOKS:
        groups = []
        for g in hooks.get(event, []):
            kept = [h for h in g.get("hooks", []) if h.get("command") != hook["command"]]
            if kept or not g.get("hooks"):
                groups.append({**g, "hooks": kept})
        if on:
            groups.append({"hooks": [{"type": "command", **hook}]})
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if not hooks:
        del s["hooks"]
    if s == json.loads(text):
        return
    CLAUDE_SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    if CLAUDE_SETTINGS.exists():
        shutil.copy2(CLAUDE_SETTINGS, CLAUDE_SETTINGS.with_name("settings.json.before-couchly"))
    # Write through a symlink, so a settings file kept in a dotfiles repo stays there.
    real = CLAUDE_SETTINGS.resolve()
    new = real.with_name(real.name + ".couchly-new")
    new.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n")
    if real.exists():
        shutil.copymode(real, new)
    new.replace(real)


def write_jobs():
    AGENTS.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    for label, job in JOBS.items():
        (AGENTS / f"{label}.plist").write_bytes(plistlib.dumps({"Label": label, **job}))


def stop_job(label):
    if subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True).returncode == 0:
        time.sleep(2)  # launchd refuses to start a job it is still stopping


def install():
    if sys.platform != "darwin":
        sys.exit("Couchly runs on macOS.")
    name = my_name()
    check_ports(name)
    if not shutil.which("claude", path=PATH):
        print("Claude Code was not found. Couchly needs it: https://claude.com/claude-code")
    if not os.path.isdir("/Applications/WezTerm.app") and not shutil.which("wezterm", path=PATH):
        print("WezTerm was not found. The Mac app opens its windows in it: https://wezterm.org")
    subprocess.run([str(HERE / "mac/build.sh")], check=True)
    link_command()
    write_jobs()
    set_hooks(True)
    for label in JOBS:
        stop_job(label)
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(AGENTS / f"{label}.plist")], check=True)
    for _ in range(20):
        if listening():
            break
        time.sleep(1)
    else:
        sys.exit(f"The phone server did not start. See {LOGS / 'server.log'}")
    # Not captured: on a new Tailscale account this prints a link to turn HTTPS on, and waits for it.
    if subprocess.run([TAILSCALE, "serve", "--bg", f"--https={HTTPS_PORT}", f"http://127.0.0.1:{PORT}"]).returncode:
        sys.exit("Tailscale did not accept the address. Follow what it says above, then run this again.")
    print(f"""
Couchly is installed. Open it from ~/Applications.

On your phone, install Tailscale and sign in to the same account. Then use this address (in the Android app, or in any browser):
  https://{name}{"" if HTTPS_PORT == 443 else f":{HTTPS_PORT}"}

For window colors, add this line to your WezTerm config above `return config`:
  dofile("{HERE / 'mac/couchly.lua'}")

Agents {"act without asking first (skip_permissions is on)." if SKIP_PERMISSIONS else "ask before they run commands."}""")


def uninstall():
    for label in JOBS:
        stop_job(label)
        (AGENTS / f"{label}.plist").unlink(missing_ok=True)
    set_hooks(False)
    if COMMAND.is_symlink():
        COMMAND.unlink()
    (HOME / ".local/bin/couchly-spaces").unlink(missing_ok=True)
    shutil.rmtree(HOME / "Applications/Couchly.app", ignore_errors=True)
    print(f"Removed. To close the phone's address too: tailscale serve --https={HTTPS_PORT} off")


if __name__ == "__main__":
    if sys.argv[1:] == ["--uninstall"]:
        uninstall()
    elif sys.argv[1:]:
        sys.exit(__doc__)
    else:
        install()
