# Couchly

Run coding agents on a Mac from a phone. `README.md` is for users; this file is for whoever
changes the code.

## Pieces
- `mac/`: `Sources/Couchly` is the SwiftUI app, `Sources/couchly-spaces` a small command that reads
  and switches Desktops. `couchly.py` is the `couchly` command; the app, the hooks and the server all
  call it. `couchly_messages.py` is the notes and chat between agents: storage, WebSocket server
  and client. `couchly.lua` is the WezTerm part. `couchly_settings.py` holds settings and shared paths.
- `server/`: `server.py` (Python standard library only) runs the agents and serves `index.html` and
  the JSON API. `recent.py` makes the Recent page.
- `android/`: the Kotlin/Compose app. It shows what the server sends.
- `install.py` sets all of it up on the Mac.

## Rules
- The server listens on 127.0.0.1 and trusts the login header `tailscale serve` adds. Whoever passes
  those checks has a shell on the Mac, so keep every check and keep it on the tailnet.
- Permission checks are on by default. `skip_permissions` is the only switch that turns them off.
- The chat server is for programs on this Mac: 127.0.0.1, a token file, and no request with an Origin.
- Python runs on the system `/usr/bin/python3` (3.9), with no packages to install.
- Tests set `COUCHLY_CONFIG` and `COUCHLY_DATA` to scratch folders, so a real install stays as it is.

## Build and check
- `mac/build.sh` builds and installs the Mac app.
- `cd android && ./gradlew testDebugUnitTest assembleRelease`
- `/usr/bin/python3 -m py_compile install.py mac/*.py server/*.py`
- `/usr/bin/python3 -m unittest discover tests` (notes, chat, list rows, Codex and Antigravity)

## Good to know
- macOS has no public way to move a window to another Desktop. `couchly` switches Desktop first
  (Ctrl+N), then opens the window there.
- `Store.env` drops every `WEZTERM_*` variable, and `couchly.py` calls WezTerm with
  `--no-auto-start`. Otherwise a stray hidden WezTerm can take the new windows.
- The lists show one row per session, in the order Claude, Codex, Antigravity, other. A folder's own
  row is Claude's; `agent_states()` in `server.py` and `agents(at:)` in the Mac app add the rest.
- Rows in the Mac list reorder by drag only while they have no tap gestures of their own.
- A phone Codex is one `codex app-server` per turn (`CodexSession`): `turn/steer` takes messages sent during
  the turn, and it exits at the end so a desk window can have the conversation.
- A phone Antigravity is one `agy acp` that stays up (`AgySession`). A `session/prompt` sent during a turn
  steers it: agy answers the earlier prompt at once, so the turn ends when none is unanswered. Its
  `stream-json` mode only queues messages for after the turn.
- Phone agents run through a hard link named after the project, so Activity Monitor shows whose
  process it is.
- Set `COUCHLY_SIGN_IDENTITY` when building often, so macOS keeps the Accessibility permission.
