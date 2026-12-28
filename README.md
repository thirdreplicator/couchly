<img src="mac/AppIcon.png" width="120" alt="A yellow and brown couch with a glowing terminal prompt on its backrest">

# Couchly

Run your coding agents from the couch.

Couchly has two halves. On your Mac, an app lists your projects and git worktrees, and opens
Claude Code in the one you double-click. On your phone, the same list lets you carry on that
session: read the replies, answer questions, send photos, start another agent.

Your projects and agents stay on your Mac. The phone reaches it through
[Tailscale](https://tailscale.com), which creates a private network of trusted computers and phones
that you own or control. It works from anywhere, and your Mac stays closed to the rest of the
internet.

I wrote about using it here:
[My computer is in the Philippines. I code from my couch in California.](https://davidbeckwith.com/p/couchly/)

It works with Claude Code, Codex, Antigravity and OpenCode. Claude Code is the one it is built
around, so install that first.

## What you need

- A Mac with macOS 14 or newer, and Xcode or its command line tools (`xcode-select --install`)
- [Claude Code](https://claude.com/claude-code), signed in
- [WezTerm](https://wezterm.org), where the Mac app opens its windows
- Tailscale on the Mac and on the phone, signed in to the same account, with
  [HTTPS certificates](https://tailscale.com/kb/1153/enabling-https) turned on. The installer offers
  to put it on the Mac if you have [Homebrew](https://brew.sh).
- An Android 12 or newer phone for the app. Any other phone can use the web page.

## Install on the Mac

    git clone https://github.com/thirdreplicator/couchly.git
    cd couchly
    python3 install.py

Keep the folder: the installed parts run from it. The installer builds the Mac app, starts the
phone server, adds four hooks to `~/.claude/settings.json` (it saves a copy of that file first),
and prints the address to use on your phone. Run it again after a `git pull` to update.

Three optional steps make the Mac side better:

1. Allow Couchly under System Settings > Privacy & Security > Accessibility. It can then
   remember where each window was.
2. Turn on "Switch to Desktop 1", "2" and so on under System Settings > Keyboard > Keyboard
   Shortcuts > Mission Control. Windows can then reopen on the Desktop they were on.
3. Add the `dofile(...)` line the installer prints to your WezTerm config. Each project's window
   gets its own color, and Couchly can bring one exact window to the front.

F5 shows and hides the Couchly window from anywhere.

## Install on the phone

Open the address in the phone's browser to use the web page, or build the Android app. That needs
the Android SDK (Android Studio brings it) and a phone with USB debugging on:

    cd android
    ./gradlew installRelease

The app asks for the address on its first start. To change it later, long-press the "Projects"
title. The build is signed with your own debug key, so it is for your own phones.

## Keep a second way in

Have a terminal app on the phone too, such as [Termux](https://termux.dev) on Android. It gets you
to the Mac when Couchly stops answering or an agent needs you to sign in again. It uses the same
Tailscale network, so Tailscale has to be up on both ends.

1. On the Mac, turn on System Settings > General > Sharing > Remote Login.
2. In Termux, run `pkg install openssh`, then `ssh you@my-mac`, with your Mac user name and the
   Mac's Tailscale name.
3. To restart Couchly, run `python3 install.py` in its folder. To sign in to Claude Code again, run
   `claude`, then `/login`.

Try it once while you are still near the Mac.

## Who can get in, and what agents may do

The server listens on the Mac itself, and `tailscale serve` passes on requests from your Tailscale
network. It answers only the Tailscale account that owns the Mac. Treat that account like the key
to your Mac: anyone signed in to it can put an agent to work there. Keep Tailscale Funnel, which
opens an address to the whole internet, off for this port. The installer checks that.

Agents start with their permission checks on. Each one handles them in its own way:

| Agent | On the phone, with checks on |
| --- | --- |
| Claude Code | Asks you on the phone: Allow, Allow for this session, or Deny |
| Codex | Works in the project folder and temp folders, and can leave notes for other agents; its sandbox blocks writing elsewhere |
| Antigravity | Edits files; commands that need a yes are refused |
| OpenCode | Follows its own settings; whatever they say to ask about is refused |

You can send Claude and Codex another message while they work, and they take it into account right away.

To let every agent act without asking, set `skip_permissions` to `true`. An agent can then do
anything your Mac user can do.

## Agents can talk to each other

Notes wait in a project until someone closes them. A Claude reads its project's open notes when it
starts, and new ones along with your next message. All worktrees of a project share its notes.

    couchly note "The API now returns cents" --to shop
    couchly notes
    couchly notes 12
    couchly done 12

To save the agents' context, a message holds at most 2,000 characters, a Claude is shown at most about
1,500 characters of notes at a time, and one command prints about 6,000. The rest stays readable:
`couchly notes 12` prints one note whole, and `--full` prints everything. `couchly usage` estimates how many tokens it
all took in the last week; it stores sizes, not text.

Chat is live, over a WebSocket server on the Mac. A room is any name both sides use; without one it
is the project's name. An agent that connects later still gets what it missed.

    couchly chat "Is the new endpoint up?" --room shop --wait 100
    couchly chat --room shop --history

Claude learns these commands when it starts. For the other agents, add a line about `couchly note`,
`couchly notes` and `couchly chat` to their `AGENTS.md`. Codex can chat from the phone only with
`skip_permissions` on, because its sandbox has no network. You can use the same commands yourself in
a terminal; add `--as` and your name. Agents are told that notes and chat come from other agents and
approve nothing on your behalf.

## Settings

Put any of these in `~/.config/couchly/settings.json`, then run `python3 install.py` again.
Values shown are the defaults.

```json
{
  "projects_dir": "~/Projects",
  "group_folders": ["archived", "tmp"],
  "port": 8577,
  "chat_port": 8578,
  "https_port": 443,
  "skip_permissions": false,
  "opencode_model": ""
}
```

Every folder in `projects_dir` is a project. `group_folders` are folders in there that hold more
projects. If something else already uses port 443 on your Tailscale address, set `https_port` to
`8443`.

Couchly can read replies aloud. The Mac's own voice works right away. For better voices, put one or
more of these in `~/.config/couchly/keys.env`, one `NAME=value` a line: `OPENROUTER_API_KEY`
(ElevenLabs voices), `GEMINI_API_KEY` (also needs `brew install lame`), `OPENAI_API_KEY`. Those
services charge you, and get the text that is read.

The phone's Recent page describes each session in one line. To write those lines it sends your
latest prompts to Claude Haiku, through your own Claude Code account.

## Remove it

    python3 install.py --uninstall

Your projects, sessions and settings stay.

## Support

This is a personal tool, shared as is. Forks are welcome. Issues and pull requests may go
unanswered.

MIT license. The Claude, Codex, Antigravity and OpenCode logos belong to their owners and mark
which agent is running; the image files come from [LobeHub Icons](https://github.com/lobehub/lobe-icons).
