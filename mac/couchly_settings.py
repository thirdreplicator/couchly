"""Settings and shared paths for couchly.py and the phone server.

~/.config/couchly/settings.json holds any of the keys in DEFAULTS; the rest keep their
default. API keys for reading aloud go in ~/.config/couchly/keys.env, one NAME=value a line.
"""
import glob
import json
import os
import shutil
from pathlib import Path

HOME = Path.home()
CONFIG = Path(os.environ.get("COUCHLY_CONFIG") or HOME / ".config/couchly")
KEYS = CONFIG / "keys.env"
DATA = Path(os.environ.get("COUCHLY_DATA") or HOME / "Library/Application Support/Couchly")

DEFAULTS = {
    "projects_dir": "~/Projects",         # every folder in here is a project
    "group_folders": ["archived", "tmp"],  # folders in projects_dir that hold projects themselves
    "port": 8577,                         # the phone server listens on 127.0.0.1:port
    "chat_port": 8578,                    # agents on this Mac chat on 127.0.0.1:chat_port
    "https_port": 443,                    # where `tailscale serve` offers it on your tailnet
    "skip_permissions": False,            # true: agents act without asking first
    "opencode_model": "",                 # provider/model for OpenCode; empty = its own default
}


def load():
    try:
        saved = json.loads((CONFIG / "settings.json").read_text())
    except FileNotFoundError:
        saved = {}
    except ValueError as e:
        raise SystemExit(f"{CONFIG / 'settings.json'} is not valid JSON: {e}")
    return {**DEFAULTS, **saved}


SETTINGS = load()
PROJECTS = Path(os.path.expanduser(SETTINGS["projects_dir"]))
GROUP_FOLDERS = [str(g) for g in SETTINGS["group_folders"]]
SKIP_PERMISSIONS = SETTINGS["skip_permissions"] is True
OPENCODE_MODEL = SETTINGS["opencode_model"]

# Apps and launchd jobs start with a bare PATH, so look where installers put these tools too.
PATH = os.pathsep.join([os.environ.get("PATH", ""), str(HOME / ".local/bin"), "/opt/homebrew/bin",
                        "/usr/local/bin", "/usr/bin", "/bin",
                        *sorted(glob.glob(str(HOME / ".nvm/versions/node/*/bin")), reverse=True)])


def find(name):
    """Full path of a command, or its bare name when it is not installed."""
    return shutil.which(name, path=PATH) or name
