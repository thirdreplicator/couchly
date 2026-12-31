#!/usr/bin/env python3
"""Couchly's phone server: work in Claude Code on this Mac from a phone, over Tailscale.

Serves one page (index.html) on this Mac's Tailscale address. The page lists
the Couchly projects. Open one and you get its conversation; send a message
and the server runs Claude Code there with no window, talking JSON over
stdin/stdout (`claude -p --input-format stream-json --output-format
stream-json`), on the same saved session `couchly open` would resume.

One Claude per project stays alive between messages (starting one is slow) and
is stopped after IDLE seconds of quiet. The next message starts it again on
the same session.

Desk and phone take turns on a session; two Claudes must never write to one
transcript. `couchly session DIR` says who has it. Sending from the phone while a
WezTerm window has it asks first, then runs `couchly close DIR`. Opening the
project in Couchly stops the phone's Claude (`couchly open` does that).

Who may connect: only devices signed in to Tailscale as the owner of this Mac
(`tailscale whois`). Tagged servers and shared-in devices are refused.
"""

import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "mac"))
from couchly_settings import (DATA, GROUP_FOLDERS, HOME, OPENCODE_MODEL, PATH, PROJECTS,  # noqa: E402
                              SETTINGS, SKIP_PERMISSIONS, find)
from couchly_messages import CHAT_PORT, DIR as MESSAGES, serve_chat  # noqa: E402
from recent import Recent  # noqa: E402

PORT = int(SETTINGS["port"])
HTTPS_PORT = int(SETTINGS["https_port"])
IDLE = 30 * 60        # stop a quiet Claude after this many seconds
KEEP = 4000           # events remembered per project, for phones that reconnect
TAIL = 4 * 1024 * 1024  # how much of a transcript to read for the history
MAX_BODY = 40 * 1024 * 1024

COUCHLY = str(HERE.parent / "mac/couchly.py")
TAILSCALE = shutil.which("tailscale", path=PATH) or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
HISTORY = HOME / ".claude/projects"
LOGS = HOME / "Library/Logs/Couchly"
DESK_PROMPTS = HOME / ".claude/history.jsonl"  # every prompt typed in a window; phone ones are not in it
TITLE_LINKS = DATA / "title-links.json"  # folder -> web address
PHONE_PROMPTS = DATA / "sends.jsonl"
USAGE_DAYS = 30  # the project list is sorted by messages sent in this many days
PHONE_PROMPT = ("The user is reading this on a phone app that renders Markdown. To show them an "
                "image (one you made, downloaded, or found on disk), put ![short description](path) "
                "in your reply, with an absolute file path on this Mac or an https URL. "
                "The app displays it inline.")
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}
IMAGE_MAX = 30 << 20
TEXT_MAX = 2 << 20
CLAUDE = [find("claude"), "-p", "--input-format", "stream-json",
          "--output-format", "stream-json", "--verbose", "--include-partial-messages",
          *(["--dangerously-skip-permissions"] if SKIP_PERMISSIONS else []),
          "--append-system-prompt", PHONE_PROMPT,
          # Without this, -p hides AskUserQuestion and turns down every tool that needs a yes.
          # With it, both come to us as a control_request and Claude waits for the phone's
          # answer (Session.answer).
          "--permission-prompt-tool", "stdio"]
AGENTS = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity", "opencode": "OpenCode"}
# With checks on, Antigravity may change files in the project folder; AgySession turns down the rest.
AGY = [find("agy"), *(["--dangerously-skip-permissions"] if SKIP_PERMISSIONS else []), "acp"]
AGY_HISTORY = HOME / ".gemini/antigravity-cli/history.jsonl"  # desk conversations only
AGY_LOG = DATA / "agy"  # phone conversations: agy keeps no readable copy
# With checks on, Codex may change files in the project folder and the temp folders, and leave
# notes for other agents (`couchly note`). Its sandbox has no network, so it cannot chat.
CODEX = [find("codex"), "app-server"]
CODEX_THREAD = {"approvalPolicy": "never", "sandbox": "danger-full-access" if SKIP_PERMISSIONS else "workspace-write"}
CODEX_SESSIONS = HOME / ".codex/sessions"
# With checks on, OpenCode turns down whatever its own settings say to ask about.
OPENCODE = [find("opencode"), "run", "--format", "json", *(["--auto"] if SKIP_PERMISSIONS else []),
            *(["-m", OPENCODE_MODEL] if OPENCODE_MODEL else [])]
UPLOADS = Path("/tmp/couchly-images")
FILES = Path("/tmp/couchly-files")  # videos and other files from the phone; macOS clears old ones
NAMES = DATA / "bin"  # see named()
DISMISSED = "The user dismissed these questions without answering. Ask in plain text if you still need to know."
ALLOW, ALLOW_SESSION, DENY = "Allow", "Allow for this session", "Deny"
REFUSED = "The user did not allow this."


def run(cmd, timeout=20):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL).stdout


def log(*a):
    print(time.strftime("%m-%d %H:%M:%S"), *a, flush=True)


def named(args, folder, agent, env):
    """args, run through a hardlink named after the project, like "keylogger (Antigravity)", so
    ps, top and Activity Monitor say whose process it is. They show the executable's file name,
    not argv, and a symlink would show its target's name. Unchanged if the link can't be made."""
    try:
        real = os.path.realpath(shutil.which(args[0], path=env.get("PATH")) or args[0])
        with open(real, "rb") as f:
            if f.read(4) not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                return args  # a script, which would no longer find the files beside it
        tag = AGENTS[agent]
        if agent == "claude":  # couchly.py's CLAUDE_BIN knows "(Claude 2.1.x)"
            version = os.path.basename(real)
            tag += " " + (version if version[:1].isdigit() else "Code")
        link = NAMES / f"{os.path.basename(folder.rstrip('/'))} ({tag})"
        NAMES.mkdir(parents=True, exist_ok=True)
        if not link.exists() or link.stat().st_ino != os.stat(real).st_ino:  # new, or the agent updated
            tmp = NAMES / f".{secrets.token_hex(4)}"
            os.link(real, tmp)
            os.replace(tmp, link)
        if agent == "codex":  # codex runs helpers from its own folder, so they must sit beside the link
            for helper in ("codex-code-mode-host", "codex-exec-server"):
                src = os.path.join(os.path.dirname(real), helper)
                dst = NAMES / helper
                if os.path.exists(src) and (not dst.exists() or dst.stat().st_ino != os.stat(src).st_ino):
                    tmp = NAMES / f".{secrets.token_hex(4)}"
                    os.link(src, tmp)
                    os.replace(tmp, dst)
        return [str(link), *args[1:]]
    except OSError as e:
        log("could not name the process:", e)
        return args


def login_env():
    """The environment a WezTerm window would give Claude."""
    env = dict(os.environ)
    try:
        out = subprocess.run(["zsh", "-lic", "printf '\\0ENV\\0'; env -0"], capture_output=True,
                             stdin=subprocess.DEVNULL, timeout=30).stdout
        pairs = out.split(b"\0ENV\0", 1)[1].decode(errors="replace").split("\0")
        env = dict(p.split("=", 1) for p in pairs if "=" in p)
    except Exception as e:
        log("could not read the login environment:", e)
    env["COUCHLY_PHONE"] = "1"  # `couchly register` marks this Claude as windowless
    return env


# ---- transcripts ----------------------------------------------------------

def history_dir(folder):
    return HISTORY / re.sub(r"[^A-Za-z0-9]", "-", folder)


def tool_detail(block):
    i = block.get("input") or {}
    for key in ("description", "command", "file_path", "pattern", "skill", "query", "url", "prompt"):
        if isinstance(i.get(key), str) and i[key]:
            v = i[key]
            return os.path.basename(v) if key == "file_path" else v[:160]
    q = i.get("questions")
    if isinstance(q, list) and q and isinstance(q[0], dict):
        return str(q[0].get("question", ""))[:160]
    return ""


def permission_question(req):
    """A tool that needs a yes, asked the way AskUserQuestion asks. It shows what would really
    run, not Claude's own description of it."""
    inp = req.get("input") or {}
    if isinstance(inp.get("command"), str):
        what = inp["command"]
    elif isinstance(inp.get("plan"), str):
        what = inp["plan"]
    elif isinstance(inp.get("file_path"), str):
        what = "\n\n".join(str(inp[k]) for k in ("file_path", "new_string", "content") if inp.get(k))
    else:
        what = json.dumps(inp, ensure_ascii=False)
    if len(what) > 3000:
        what = f"{what[:3000]}\n… and {len(what) - 3000} more characters"
    options = [{"label": ALLOW, "description": "Just this once"}]
    more = session_rules(req)
    if more:
        options.append({"label": ALLOW_SESSION, "description": more})
    options.append({"label": DENY, "description": "Or type what Claude should do instead"})
    return {"question": f"Claude wants to use {req.get('tool_name')}:\n{what}", "header": "Permission",
            "options": options, "multiSelect": False}


def session_rules(req):
    """What "Allow for this session" would let Claude do without asking, in words; "" for nothing."""
    out = []
    for s in req.get("permission_suggestions") or []:
        if s.get("type") == "addRules" and s.get("behavior") == "allow":
            out += [r.get("toolName", "") + (f"({r['ruleContent']})" if r.get("ruleContent") else "")
                    for r in s.get("rules") or []]
        elif s.get("type") == "setMode":
            out.append({"acceptEdits": "all file edits"}.get(s.get("mode"), f"{s.get('mode')} mode"))
        elif s.get("type") == "addDirectories":
            out += [f"the folder {d}" for d in s.get("directories") or []]
    return "No more asking about: " + ", ".join(out) if out else ""


def answer_text(answers):
    """How an answered question shows in the chat: one line per answer."""
    return "\n".join(str(a) for a in answers.values())


def clean(text):
    """What the person typed, without the wrappers Claude Code adds."""
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S).strip()
    m = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
    if m:
        args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        return (m.group(1) + " " + (args.group(1) if args else "")).strip()
    if re.match(r"<(local-command|task-notification|command-message|bash-)", text):
        return ""
    return text


def blocks(content):
    """Display items for an assistant message's content."""
    for b in content or []:
        if b.get("type") == "text" and b.get("text", "").strip():
            yield {"kind": "text", "text": b["text"]}
        elif b.get("type") == "tool_use":
            yield {"kind": "tool", "name": b.get("name", ""), "detail": tool_detail(b)}


def transcript(folder, sid, limit=80):
    """The last items of the saved conversation Claude would resume in folder."""
    d = history_dir(folder)
    f = d / f"{sid}.jsonl" if sid else None
    if not (f and f.exists()):
        files = sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        if not files:
            return []
        f = files[-1]
    with f.open("rb") as fh:
        size = fh.seek(0, 2)
        fh.seek(max(0, size - TAIL))
        lines = fh.read().split(b"\n")
    if size > TAIL:
        lines = lines[1:]  # the first line is cut off
    items = []
    for line in lines:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if not isinstance(m, dict) or m.get("isSidechain") or m.get("isMeta"):
            continue
        c = (m.get("message") or {}).get("content")
        if m.get("type") == "user":
            r = m.get("toolUseResult")
            if isinstance(r, dict) and isinstance(r.get("answers"), dict) and r["answers"]:
                items.append({"kind": "user", "text": answer_text(r["answers"]), "images": 0})
                continue
            if m.get("isCompactSummary"):
                items.append({"kind": "note", "text": "Earlier conversation was summarized here."})
                continue
            parts = c if isinstance(c, list) else []
            text = c if isinstance(c, str) else "\n".join(
                b.get("text", "") for b in parts if isinstance(b, dict) and b.get("type") == "text")
            images = sum(1 for b in parts if isinstance(b, dict) and b.get("type") == "image")
            text = clean(text)
            if text or images:
                items.append({"kind": "user", "text": text, "images": images})
        elif m.get("type") == "assistant" and isinstance(c, list):
            items.extend(blocks(c))
    return items[-limit:]


# ---- one project's Claude -------------------------------------------------

class Session:
    agent = "claude"  # subclasses set their own
    def __init__(self, folder):
        self.folder = folder
        self.epoch = secrets.token_hex(4)  # changes when the server restarts
        self.lock = threading.Condition()
        self.starting = threading.Lock()
        self.proc = None
        self.events, self.last_id, self.base = [], 0, 0
        self.partial, self.partial_ver = "", 0  # the reply being typed out now
        self.busy = False
        self.stopped = False  # the person pressed Stop during this turn
        self.used = time.time()
        self.history = []
        self.usage = None
        # What Claude waits on, oldest first: {"id", "input", "questions", "request"}. The phone
        # sees the first; "request" is set when it asks for permission to use a tool.
        self.waiting = []

    @property
    def question(self):
        waiting = self.waiting
        return waiting[0] if waiting else None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def emit(self, kind, **data):
        with self.lock:
            self.last_id += 1
            self.events.append({"id": self.last_id, "kind": kind, **data})
            del self.events[:-KEEP]
            self.lock.notify_all()

    def set_partial(self, text):
        with self.lock:
            if text != self.partial:
                self.partial, self.partial_ver = text, self.partial_ver + 1
                self.lock.notify_all()

    def start(self, info, fresh=False):
        args = list(CLAUDE)
        sid = None if fresh else info["session_id"]
        if sid:
            args += ["--resume", sid]
        elif info["has_history"] and not fresh:
            args.append("--continue")
        history = [] if fresh else transcript(self.folder, sid)
        LOGS.mkdir(parents=True, exist_ok=True)
        env = login_env()
        proc = subprocess.Popen(named(args, self.folder, "claude", env), cwd=self.folder, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=open(LOGS / "claude.err", "ab"),
                                text=True, encoding="utf-8", errors="replace", bufsize=1,
                                start_new_session=True)
        with self.lock:
            # History is the transcript as it was when this Claude started;
            # events after `base` are what it has done since.
            self.proc, self.history = proc, history
            self.events, self.base = [], self.last_id
        if fresh:
            self.emit("fresh")
        threading.Thread(target=self.read, args=(proc,), daemon=True).start()
        log("started", self.folder, "pid", proc.pid, "resume", sid or ("newest" if len(args) > len(CLAUDE) else "new"))

    def write(self, obj):
        with self.lock:
            proc = self.proc
        try:
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()
            return True
        except (OSError, ValueError, AttributeError):
            return False

    def send(self, text, images):
        content = [{"type": "image", "source": {"type": "base64", "media_type": i["media_type"],
                                                "data": i["data"]}} for i in images]
        if text:
            content.append({"type": "text", "text": text})
        if not self.write({"type": "user", "message": {"role": "user",
                                                       "content": content if images else text}}):
            return False
        self.busy, self.used = True, time.time()
        self.emit("user", text=text, images=len(images))
        note_phone_prompt(self.folder, self.agent)
        return True

    def reply_control(self, request_id, response):
        self.write({"type": "control_response",
                    "response": {"subtype": "success", "request_id": request_id, "response": response}})

    def answer(self, qid, answers):
        """Answer the question Claude is waiting on; answers None means dismissed.
        False when that question is no longer waiting (answered elsewhere, or gone)."""
        with self.lock:
            q = self.question
            if not q or q["id"] != qid:
                return False
            self.waiting.pop(0)
        if q["request"]:
            self.reply_control(qid, self.permission(q, next(iter(answers.values())) if answers else DENY))
        elif answers:
            self.reply_control(qid, {"behavior": "allow", "updatedInput": {**q["input"], "answers": answers}})
        else:
            self.reply_control(qid, {"behavior": "deny", "message": DISMISSED})
        self.used = time.time()
        self.emit("answered", qid=qid, text=answer_text(answers) if answers else "")
        self.show_question()
        return True

    @staticmethod
    def permission(q, said):
        """Claude Code's reply for a tool that waits for a yes. Anything but Allow is a no."""
        if said == ALLOW:
            return {"behavior": "allow", "updatedInput": q["input"]}
        if said == ALLOW_SESSION and session_rules(q["request"]):
            return {"behavior": "allow", "updatedInput": q["input"], "updatedPermissions": [
                {**s, "destination": "session"} for s in q["request"]["permission_suggestions"]]}
        return {"behavior": "deny", "message": REFUSED if said == DENY else f"{REFUSED} They said: {said}"}

    def show_question(self):
        q = self.question
        if q:
            self.set_partial("")
            self.emit("ask", qid=q["id"], questions=q["questions"])

    def drop_question(self):
        """The questions went away without an answer (turn ended, Claude stopped)."""
        with self.lock:
            gone, self.waiting = self.waiting, []
        if gone:
            self.emit("answered", qid=gone[0]["id"], text="")
        return gone

    def stop(self):
        """Interrupt the reply in progress. Claude stays up."""
        self.stopped = self.busy
        for q in self.drop_question():
            self.reply_control(q["id"], {"behavior": "deny", "message": REFUSED if q["request"] else DISMISSED})
        self.write({"type": "control_request", "request_id": secrets.token_hex(4),
                    "request": {"subtype": "interrupt"}})

    def close(self, idle=False):
        proc = self.proc
        if not proc or proc.poll() is not None:
            return
        proc.idle = idle
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def read(self, proc):
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            try:
                self.handle(msg)
            except Exception:
                log("bad message", line[:300], traceback.format_exc())
        proc.wait()
        log("ended", self.folder, "pid", proc.pid, "code", proc.returncode)
        with self.lock:
            if self.proc is not proc:
                return
            self.proc, self.busy = None, False
        self.set_partial("")
        self.drop_question()
        self.emit("closed", idle=bool(getattr(proc, "idle", False)))

    def control(self, m):
        """Claude asks before a tool runs. AskUserQuestion always waits for the phone. Other
        tools do too, unless the settings say to skip permissions."""
        rid, req = m.get("request_id"), m.get("request") or {}
        if req.get("subtype") != "can_use_tool":
            self.write({"type": "control_response",
                        "response": {"subtype": "error", "request_id": rid, "error": "not supported"}})
            return
        inp = req.get("input") or {}
        asks = req.get("tool_name") == "AskUserQuestion" and isinstance(inp.get("questions"), list)
        if not asks and SKIP_PERMISSIONS:
            self.reply_control(rid, {"behavior": "allow", "updatedInput": inp})
            return
        with self.lock:
            self.waiting.append({"id": rid, "input": inp, "request": None if asks else req,
                                 "questions": inp["questions"] if asks else [permission_question(req)]})
            first = len(self.waiting) == 1
        if first:
            self.show_question()

    def handle(self, m):
        if not isinstance(m, dict):
            return
        t = m.get("type")
        if t == "control_request":
            return self.control(m)  # must always get an answer, or Claude hangs
        if t == "control_cancel_request":
            rid = m.get("request_id")
            with self.lock:
                shown = self.question
                self.waiting = [q for q in self.waiting if q["id"] != rid]
            if shown and shown["id"] == rid:
                self.emit("answered", qid=rid, text="")
                self.show_question()
            return
        if m.get("parent_tool_use_id"):
            return  # a subagent's own chatter
        if t == "stream_event":
            e = m.get("event") or {}
            if e.get("type") == "message_start" and not self.busy:
                self.busy = True  # a turn nobody typed for, e.g. a background task finished
                self.emit("busy")
            elif e.get("type") == "content_block_start":
                self.set_partial("")
            elif e.get("type") == "content_block_delta" and e["delta"].get("type") == "text_delta":
                self.set_partial(self.partial + e["delta"]["text"])
        elif t == "assistant":
            for item in blocks(m["message"].get("content")):
                self.set_partial("")
                self.emit(item.pop("kind"), **item)
        elif t == "result":
            self.busy, self.used = False, time.time()
            self.set_partial("")
            self.drop_question()
            err = m.get("is_error") and not self.stopped
            self.emit("result", ok=not err, error=str(m.get("result") or m.get("subtype"))[:2000] if err else None,
                      stopped=self.stopped, usage=self.usage)
            self.stopped = False
        elif t == "rate_limit_event":
            w = (m.get("rate_limit_info") or {}).get("unifiedWindows") or {}
            self.usage = {k: v.get("utilization") for k, v in w.items() if isinstance(v, dict)}


# ---- Codex and Antigravity -----------------------------------------------
# Same events for the phone as a Claude session; no questions, no desk handoff.

def save_images(images):
    """Phone pictures as files, for agents that take a path rather than the bytes."""
    import base64
    UPLOADS.mkdir(exist_ok=True)
    paths = []
    for i in images:
        f = UPLOADS / f"{secrets.token_hex(6)}.jpg"
        f.write_bytes(base64.b64decode(i["data"]))
        paths.append(str(f))
    return paths


def save_piece(body):
    """One piece of a phone file: {name, offset, data (base64), id (absent on the first)}.
    Sending a piece again after a dropped connection just rewrites it."""
    import base64
    fid, offset = body.get("id") or secrets.token_hex(6), int(body.get("offset") or 0)
    if not re.fullmatch(r"[0-9a-f]{12}", fid):
        raise ValueError("bad upload id")
    name = re.sub(r"[^\w.-]+", "-", os.path.basename(str(body.get("name") or ""))).lstrip(".-")[-120:] or "file"
    f = FILES / fid / name
    if offset:
        if not f.is_file() or not 0 <= offset <= f.stat().st_size:
            raise ValueError("The upload was interrupted. Attach the file again.")
    else:
        f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "r+b" if offset else "wb") as out:
        out.seek(offset)
        out.write(base64.b64decode(body.get("data") or "", validate=True))
        out.truncate()
    return {"id": fid, "path": str(f)}


def short(params):
    """One line about a tool call, from its parameters."""
    if not isinstance(params, dict):
        return ""
    for key in ("CommandLine", "command", "cmd", "AbsolutePath", "Path", "TargetFile", "path", "Query", "query", "Url", "url"):
        v = params.get(key)
        if isinstance(v, str) and v:
            return os.path.basename(v) if "Path" in key or key in ("TargetFile", "path") else v[:160]
    v = next((v for v in params.values() if isinstance(v, str) and v), "")
    return v[:160]


class AgentSession(Session):
    agent = "claude"
    rpc = {}  # what every request to the agent carries

    def __init__(self, folder):
        super().__init__(folder)
        self.conv = None      # the agent's conversation id
        self.new = False      # "New conversation" was pressed; do not fall back to the desk's
        self.asked, self.replies, self.then = 0, {}, {}  # see ask()

    def saved(self):
        return []

    def ask(self, method, params, timeout=60, then=None):
        """The agent's answer to one request. `then` runs when a yes arrives, before any later event."""
        name = AGENTS[self.agent]
        with self.lock:
            proc = self.proc
            self.asked += 1
            rid = self.asked
            if then:
                self.then[rid] = then
        sent = self.write({**self.rpc, "id": rid, "method": method, "params": params})
        with self.lock:
            if sent:
                self.lock.wait_for(lambda: rid in self.replies or self.proc is not proc, timeout)
            self.then.pop(rid, None)
            r = self.replies.pop(rid, None)
        if r is None:
            raise RuntimeError(f"{name} did not answer." if sent and self.proc is proc else f"{name} quit.")
        if "error" in r:
            raise RuntimeError(r["error"].get("message") or f"{name} refused.")
        return r.get("result") or {}

    def turn_started(self, proc, text, images):
        with self.lock:
            self.proc, self.history, self.base = proc, self.saved(), self.last_id
        threading.Thread(target=self.read, args=(proc,), daemon=True).start()
        self.busy, self.used, self.stopped = True, time.time(), False
        self.emit("user", text=text, images=len(images))
        note_phone_prompt(self.folder, self.agent)

    def finish(self, ok=True, error=None):
        if not self.busy:
            return
        self.busy, self.used = False, time.time()
        self.set_partial("")
        stopped = self.stopped
        if ok and not stopped and not SKIP_PERMISSIONS and self.events and self.events[-1]["kind"] == "tool":
            # These agents cannot ask from here: a refused tool just ends the turn.
            self.emit("text", text=f"{AGENTS[self.agent]} stopped here without a reply. Its last step probably needed "
                      "a permission. Allow it in the agent's own settings, or do this step at your Mac.")
        self.emit("result", ok=ok or stopped, error=None if ok or stopped else (error or "stopped with an error")[:2000],
                  stopped=stopped, usage=None)
        self.stopped = False

    def read(self, proc):
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            try:
                self.handle(msg)
            except Exception:
                log("bad message", line[:300], traceback.format_exc())
        proc.wait()
        log("ended", self.agent, self.folder, "pid", proc.pid, "code", proc.returncode)
        with self.lock:
            if self.proc is not proc:
                return
            self.proc = None
        self.finish(False, f"{AGENTS[self.agent]} quit (exit code {proc.returncode}).")
        if self.agent == "agy":
            self.emit("closed", idle=True)

    def stop(self):
        """No interrupt to send: stop the agent. The next message picks the conversation up again."""
        self.stopped = self.busy
        self.kill()

    def close(self, idle=False):
        self.kill()

    def kill(self):
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()


class CodexSession(AgentSession):
    """One `codex app-server` per turn; it exits when the turn ends, so the desk can have the
    thread. A message sent during a turn steers it. The protocol is JSON lines both ways
    (`codex app-server generate-ts --out DIR` writes its types)."""
    agent = "codex"

    def __init__(self, folder):
        super().__init__(folder)
        self.turn = None      # the running turn's id

    def thread(self):
        if self.conv or self.new:
            return self.conv
        newest = None
        for f in sorted(CODEX_SESSIONS.glob("*/*/*/rollout-*.jsonl")):  # names sort in time order
            try:
                with open(f) as fh:
                    meta = json.loads(fh.readline()).get("payload") or {}
            except (OSError, ValueError):
                continue
            if meta.get("thread_source") == "subagent":
                continue  # a helper Codex started itself; it cannot be resumed
            if meta.get("cwd") and os.path.realpath(meta["cwd"]) == self.folder and meta.get("id"):
                newest = meta["id"]
        return newest

    def saved(self, limit=80):
        tid = self.thread()
        files = sorted(CODEX_SESSIONS.glob(f"*/*/*/rollout-*{tid}.jsonl")) if tid else []
        items = []
        if not files:
            return items
        with files[-1].open(errors="replace") as fh:
            for line in fh:
                try:
                    p = json.loads(line).get("payload") or {}
                except ValueError:
                    continue
                t = p.get("type")
                if t == "message" and p.get("role") in ("user", "assistant"):
                    text = "\n".join(c.get("text", "") for c in p.get("content") or []
                                     if isinstance(c, dict) and c.get("type") in ("input_text", "output_text")).strip()
                    images = sum(1 for c in p.get("content") or [] if isinstance(c, dict) and c.get("type") == "input_image")
                    if p["role"] == "user":
                        if text.startswith(("<", "# AGENTS.md instructions")):
                            continue  # context Codex adds, not something typed
                        items.append({"kind": "user", "text": text, "images": images})
                    elif text:
                        items.append({"kind": "text", "text": text})
                elif t in ("function_call", "custom_tool_call", "local_shell_call"):
                    raw = p.get("arguments") or p.get("input") or ""
                    try:
                        detail = short(json.loads(raw))
                    except (ValueError, TypeError):
                        cmd = re.search(r'cmd:\s*"((?:[^"\\]|\\.)*)"', str(raw))  # exec's JavaScript
                        detail = cmd.group(1)[:160] if cmd else str(raw).strip().splitlines()[0][:160] if raw else ""
                    items.append({"kind": "tool", "name": p.get("name") or "shell", "detail": detail})
        return items[-limit:]

    def prompt(self, text, images, fresh):
        if fresh and self.busy:
            return "Codex is still working. Press Stop first, then start a new conversation."
        said = [{"type": "localImage", "path": p} for p in save_images(images)]
        said.append({"type": "text", "text": text or "Look at the attached image.", "text_elements": []})
        if self.busy:
            try:
                self.ask("turn/steer", {"threadId": self.conv, "expectedTurnId": self.turn, "input": said},
                         then=lambda: self.emit("user", text=text, images=len(images)))
                note_phone_prompt(self.folder, self.agent)
                return None
            except RuntimeError as e:
                if self.busy:
                    return f"Codex could not take a message right now: {e} Wait for it, or press Stop."
                # The turn ended just before the message got there, so it starts the next one.
        proc = self.proc
        if proc:
            try:
                proc.wait(10)  # the reply is in; Codex is still saving and exiting
            except subprocess.TimeoutExpired:
                self.kill()
        if fresh:
            self.conv, self.new = None, True
            self.emit("fresh")
        tid = self.thread()
        LOGS.mkdir(parents=True, exist_ok=True)
        env = login_env()
        proc = subprocess.Popen(named(list(CODEX), self.folder, "codex", env), cwd=self.folder, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=open(LOGS / "codex.err", "ab"),
                                text=True, encoding="utf-8", errors="replace", bufsize=1,
                                start_new_session=True)
        log("started codex", self.folder, "pid", proc.pid, "resume", tid or "new")
        self.turn = None
        self.turn_started(proc, text, images)
        try:
            self.ask("initialize", {"clientInfo": {"name": "couchly", "title": "Couchly", "version": "1"}})
            self.write({"method": "initialized"})
            where = {"cwd": self.folder, **CODEX_THREAD}
            opened = self.ask("thread/resume", {"threadId": tid, "excludeTurns": True, **where}) if tid \
                else self.ask("thread/start", where)
            self.conv = opened["thread"]["id"]
            turn = {"threadId": self.conv, "input": said}
            box = opened.get("sandbox") or {}
            if box.get("type") == "workspaceWrite":
                turn["sandboxPolicy"] = {**box, "writableRoots": [*box.get("writableRoots", []), str(MESSAGES)]}
            self.turn = self.ask("turn/start", turn)["turn"]["id"]
        except RuntimeError as e:
            self.finish(False, str(e))
            self.kill()

    def handle(self, m):
        method, rid = m.get("method"), m.get("id")
        if rid is not None and method:  # it asks us something; there is nobody here to ask
            self.write({"id": rid, "error": {"code": -32601, "message": "not supported"}})
            return
        if rid is not None:
            with self.lock:
                then = self.then.pop(rid, None)
                if then and "error" not in m:
                    then()
                self.replies[rid] = m
                self.lock.notify_all()
            return
        p = m.get("params") or {}
        if p.get("threadId") != self.conv:
            return  # a helper Codex started has a thread of its own
        item = p.get("item") or {}
        k = item.get("type")
        if method == "item/started" and k == "commandExecution":
            self.emit("tool", name="shell", detail=str(item.get("command", ""))[:160])
        elif method == "item/completed":
            if k == "agentMessage" and item.get("text", "").strip():
                self.emit("text", text=item["text"])
            elif k == "fileChange":
                files = [os.path.basename(c.get("path", "")) for c in item.get("changes") or []]
                self.emit("tool", name="edit", detail=", ".join(files)[:160])
            elif k in ("mcpToolCall", "webSearch"):
                self.emit("tool", name=item.get("tool") or "web_search", detail=str(item.get("query") or item.get("server") or "")[:160])
        elif method == "turn/completed":
            turn = p.get("turn") or {}
            self.finish(turn.get("status") == "completed", (turn.get("error") or {}).get("message") or "Codex stopped before it was done.")
            try:
                self.proc.stdin.close()  # Codex saves and exits
            except (OSError, AttributeError):
                pass


class AgySession(AgentSession):
    """One `agy acp` stays up between messages. It speaks the Agent Client Protocol, JSON-RPC lines
    both ways. A message sent during a turn steers it: agy answers the earlier `session/prompt` at
    once and carries on under the new one, so the turn is over when none is left unanswered."""
    agent = "agy"
    rpc = {"jsonrpc": "2.0"}

    def __init__(self, folder):
        super().__init__(folder)
        self.log_file = AGY_LOG / (re.sub(r"[^A-Za-z0-9]", "-", folder) + ".jsonl")
        self.unsaved = []     # items said before agy told us the conversation id
        self.tools = set()    # tool calls already shown
        self.prompts = set()  # requests of the running turn agy has not answered yet
        self.said = None      # id of the reply being typed out

    def logged(self):
        try:
            return [json.loads(l) for l in self.log_file.read_text().splitlines() if l.strip()]
        except (OSError, ValueError):
            return []

    def conversation(self):
        if self.conv or self.new:
            return self.conv
        lines = self.logged()
        if lines:
            return lines[-1].get("conv")
        newest = None  # never used from the phone: the desk's newest conversation here
        try:
            for line in AGY_HISTORY.read_text().splitlines():
                h = json.loads(line)
                ws = h.get("workspace")
                if ws and os.path.realpath(ws) == self.folder and h.get("conversationId"):
                    newest = h["conversationId"]
        except (OSError, ValueError):
            pass
        return newest

    def saved(self, limit=80):
        cid = self.conversation()
        return [l["item"] for l in self.logged() if cid and l.get("conv") == cid][-limit:]

    def remember(self, item=None):
        if item:
            self.unsaved.append(item)
        if not self.conv or not self.unsaved:
            return
        AGY_LOG.mkdir(parents=True, exist_ok=True)
        with self.log_file.open("a") as f:
            for i in self.unsaved:
                f.write(json.dumps({"conv": self.conv, "item": i}) + "\n")
        self.unsaved = []

    def emit(self, kind, **data):
        super().emit(kind, **data)
        if kind in ("user", "text", "tool"):
            self.remember({"kind": kind, **data})

    def prompt(self, text, images, fresh):
        with self.lock:
            if self.busy and self.stopped:  # Stop was pressed; let that turn end first
                self.lock.wait_for(lambda: not self.busy, 10)
        if fresh and self.busy:
            return "Antigravity is still working. Press Stop first, then start a new conversation."
        if fresh:
            self.kill()
            self.conv, self.new, self.unsaved = None, True, []
            self.emit("fresh")
        message = "\n".join([text] + [f"Attached image: {p}" for p in save_images(images)]).strip()
        with self.lock:
            running = self.alive()
            if running:
                if self.busy and not self.prompts:
                    return "Antigravity is still starting. Send that again in a moment."
                self.flush()
                self.busy, self.used, self.stopped = True, time.time(), False
                self.emit("user", text=text, images=len(images))
                sent = self.say(message)
        if running:
            note_phone_prompt(self.folder, self.agent)
            if not sent:
                self.finish(False, "Antigravity quit before it got the message.")
            return None
        cid = self.conversation()
        LOGS.mkdir(parents=True, exist_ok=True)
        env = login_env()
        proc = subprocess.Popen(named(list(AGY), self.folder, "agy", env), cwd=self.folder, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=open(LOGS / "agy.err", "ab"),
                                text=True, encoding="utf-8", errors="replace", bufsize=1,
                                start_new_session=True)
        self.conv = cid
        self.prompts.clear()
        self.tools.clear()
        log("started agy", self.folder, "pid", proc.pid, "resume", cid or "new")
        self.turn_started(proc, text, images)
        try:
            self.ask("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            where = {"cwd": self.folder, "mcpServers": []}
            if cid:
                self.ask("session/resume", {"sessionId": cid, **where})
            else:
                self.conv = self.ask("session/new", where)["sessionId"]
            self.remember()
            if not self.say(message):
                raise RuntimeError("Antigravity quit before it got the message.")
        except RuntimeError as e:
            self.finish(False, str(e))
            self.kill()

    def say(self, message):
        with self.lock:
            self.asked += 1
            self.prompts.add(self.asked)
            return self.write({**self.rpc, "id": self.asked, "method": "session/prompt",
                               "params": {"sessionId": self.conv, "prompt": [{"type": "text", "text": message}]}})

    def stop(self):
        with self.lock:
            self.stopped = self.busy
            proc, asked = self.proc, bool(self.prompts)
        if not (self.stopped and asked and self.write({**self.rpc, "method": "session/cancel", "params": {"sessionId": self.conv}})):
            self.kill()
            return
        def check():  # it did not listen
            if self.stopped and self.busy and self.proc is proc:
                self.kill()
        threading.Timer(5, check).start()

    def flush(self):
        """What was typed out so far becomes a message of its own."""
        text = self.partial
        self.set_partial("")
        if text.strip():
            self.emit("text", text=text.strip())

    def handle(self, m):
        method, rid = m.get("method"), m.get("id")
        if method == "session/request_permission":
            kind = "allow" if SKIP_PERMISSIONS else "reject"
            option = next((o.get("optionId") for o in (m.get("params") or {}).get("options") or []
                           if str(o.get("kind", "")).startswith(kind)), None)
            self.write({**self.rpc, "id": rid, "result": {"outcome": {"outcome": "selected", "optionId": option}
                                                          if option else {"outcome": "cancelled"}}})
        elif method and rid is not None:
            self.write({**self.rpc, "id": rid, "error": {"code": -32601, "message": "not supported"}})
        elif rid is not None:
            with self.lock:
                if rid not in self.prompts:  # an answer ask() waits for
                    self.replies[rid] = m
                    self.lock.notify_all()
                    return
                self.prompts.discard(rid)
                error = (m.get("error") or {}).get("message") or ("Antigravity refused." if "error" in m else None)
                if self.prompts:
                    if error:
                        self.emit("text", text=f"Antigravity could not take that message: {error}")
                    return
                self.flush()
                self.tools.clear()
                why = (m.get("result") or {}).get("stopReason")
                self.finish(not error and why == "end_turn", error or f"Antigravity stopped early ({why}).")
        elif method == "session/update":
            p = m.get("params") or {}
            u = p.get("update") or {}
            if p.get("sessionId") != self.conv:
                return
            kind = u.get("sessionUpdate")
            if kind == "agent_message_chunk":
                if u.get("messageId") != self.said:
                    self.flush()
                    self.said = u.get("messageId")
                self.set_partial(self.partial + ((u.get("content") or {}).get("text") or ""))
            elif kind == "tool_call" and u.get("toolCallId") not in self.tools:
                self.flush()
                self.tools.add(u.get("toolCallId"))
                self.emit("tool", name=u.get("name") or u.get("title") or "tool", detail=short(u.get("rawInput")))


class OpenCodeSession(AgentSession):
    """`opencode run` runs one turn and exits; each message resumes the session.
    It shares OpenCode's own session store with Couchly's desk windows, so desk and phone share it."""
    agent = "opencode"

    def env(self):
        # opencode takes its folder from $PWD, not the real working directory. A stale PWD
        # makes it hang silently after the turn.
        return {**login_env(), "PWD": self.folder}

    def opencode(self, *args):
        try:
            out = subprocess.run([OPENCODE[0], *args], cwd=self.folder, env=self.env(),
                                 capture_output=True, text=True, timeout=30).stdout
            return json.loads(out[out.find("{") if args[0] == "export" else out.find("["):] or "null")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    def thread(self):
        if self.conv or self.new:
            return self.conv
        mine = [x for x in self.opencode("session", "list", "--format", "json") or []
                if x.get("id") and x.get("directory") and os.path.realpath(x["directory"]) == self.folder]
        return max(mine, key=lambda x: x.get("updated", 0))["id"] if mine else None

    def saved(self, limit=80):
        sid = self.thread()
        data = self.opencode("export", sid) if sid else None
        items = []
        for m in (data or {}).get("messages") or []:
            role = (m.get("info") or {}).get("role")
            for p in m.get("parts") or []:
                t = p.get("type")
                if t == "text" and (p.get("text") or "").strip() and not p.get("synthetic"):
                    text = p["text"].strip()
                    if role == "user" and len(text) > 1 and text[0] == text[-1] == '"':
                        text = text[1:-1]  # opencode stores the prompt quoted
                    items.append({"kind": "user" if role == "user" else "text",
                                  "text": text, **({"images": 0} if role == "user" else {})})
                elif t == "file" and role == "user" and items and items[-1]["kind"] == "user":
                    items[-1]["images"] += 1
                elif t == "tool":
                    items.append({"kind": "tool", "name": p.get("tool") or "tool",
                                  "detail": short((p.get("state") or {}).get("input") or {})})
        return items[-limit:]

    def prompt(self, text, images, fresh):
        if self.busy:
            return "OpenCode is still working on the last message. Wait for it, or press Stop."
        if fresh:
            self.conv, self.new = None, True
            self.emit("fresh")
        args = list(OPENCODE)
        sid = self.thread()
        if sid:
            args += ["-s", sid]
        for p in save_images(images):
            args += ["-f", p]
        args += ["--", text or "Look at the attached image."]
        LOGS.mkdir(parents=True, exist_ok=True)
        env = self.env()
        proc = subprocess.Popen(named(args, self.folder, "opencode", env), cwd=self.folder, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=open(LOGS / "opencode.err", "ab"),
                                text=True, encoding="utf-8", errors="replace", bufsize=1,
                                start_new_session=True)
        log("started opencode", self.folder, "pid", proc.pid, "resume", sid or "new")
        self.turn_started(proc, text, images)

    def read(self, proc):
        # The turn is over when opencode exits (handle() ends it after the final step).
        for line in proc.stdout:
            try:
                self.handle(json.loads(line))
            except ValueError:
                continue
            except Exception:
                log("bad message", line[:300], traceback.format_exc())
        proc.wait()
        log("ended opencode", self.folder, "pid", proc.pid, "code", proc.returncode)
        with self.lock:
            if self.proc is not proc:
                return
            self.proc = None
        if proc.returncode == 0 or self.done:
            self.finish()
        else:
            self.finish(False, self.error or f"OpenCode quit (exit code {proc.returncode}).")
        self.error, self.done = None, False

    error, done = None, False

    def handle(self, m):
        t, p = m.get("type"), m.get("part") or {}
        if m.get("sessionID"):
            self.conv = m["sessionID"]
        if t == "text" and (p.get("text") or "").strip():
            self.emit("text", text=p["text"])
        elif t == "tool_use":
            self.emit("tool", name=p.get("tool") or "tool", detail=short((p.get("state") or {}).get("input") or {}))
        elif t == "error":
            err = m.get("error") or {}
            self.error = str((err.get("data") or {}).get("message") or err.get("name") or err)[:2000]
        elif t == "step_finish" and p.get("reason") not in ("tool-calls", None):
            # The last step is done. opencode sometimes lingers after a tool call; end it.
            self.done = True
            proc = self.proc
            threading.Timer(3, lambda: proc and proc.poll() is None and self.kill()).start()


KINDS = {"claude": Session, "codex": CodexSession, "agy": AgySession, "opencode": OpenCodeSession}


sessions, sessions_lock = {}, threading.Lock()  # (folder, agent) -> session
recent = Recent(clean, log)


def session_for(folder, agent="claude"):
    if agent not in KINDS:
        raise LookupError(f"no such agent: {agent}")
    with sessions_lock:
        if (folder, agent) not in sessions:
            sessions[folder, agent] = KINDS[agent](folder)
        return sessions[folder, agent]


def work_session(path):
    """Ask `couchly` which session and which Claudes belong to a project folder."""
    out = run([COUCHLY, "session", path], 30)
    try:
        return json.loads(out)
    except ValueError:
        raise LookupError(f"no such project folder: {path}")


def reaper():
    while True:
        time.sleep(60)
        with sessions_lock:
            quiet = [s for s in sessions.values()
                     if s.alive() and not s.busy and time.time() - s.used > IDLE]
        for s in quiet:
            log("idle, stopping", s.folder, getattr(s, "agent", "claude"))
            s.close(idle=True)


# ---- the project list -----------------------------------------------------

_worktrees = {}


def worktrees(path):
    hit = _worktrees.get(path)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    out = []
    if os.path.exists(os.path.join(path, ".git")):
        try:
            found = [l[9:] for l in run(["git", "-C", path, "worktree", "list", "--porcelain"], 5).splitlines()
                     if l.startswith("worktree ")]
        except subprocess.TimeoutExpired:
            found = []
        if found and os.path.realpath(found[0]) == os.path.realpath(path):
            out = [w for w in found[1:] if os.path.isdir(w)]
    _worktrees[path] = (time.time(), out)
    return out


_links_lock = threading.Lock()


def title_links():
    try:
        d = json.loads(TITLE_LINKS.read_text())
    except FileNotFoundError:
        return {}
    return d if isinstance(d, dict) else {}


def main_project(path):
    """The project a worktree belongs to, or None when path is not a worktree."""
    try:
        with open(os.path.join(path, ".git")) as f:  # a worktree's .git is a file, not a folder
            line = f.read().strip()
    except OSError:
        return None
    main, sep, _ = line.removeprefix("gitdir: ").partition("/.git/worktrees/")
    return main if sep else None


def title_link(path):
    """The page a chat's title opens: the folder's own, or for a worktree its project's."""
    path = path.rstrip("/")
    try:
        links = title_links()
    except (OSError, ValueError) as e:  # a chat still opens when this file is unreadable
        log("title links:", e)
        return ""
    return links.get(path) or links.get(main_project(path) or "") or ""


def save_title_link(path, link):
    """Sets path's link; an empty one takes it off. Returns the link the title now has."""
    path = path.rstrip("/")
    with _links_lock:
        links = title_links()
        links.pop(path, None)
        # A worktree given its project's own link keeps following the project.
        if link and link != links.get(main_project(path) or ""):
            links[path] = link
        TITLE_LINKS.parent.mkdir(parents=True, exist_ok=True)
        tmp = TITLE_LINKS.with_suffix(".tmp")
        tmp.write_text(json.dumps(links, indent=1, sort_keys=True))
        os.replace(tmp, TITLE_LINKS)
    return title_link(path)


def new_folders():
    """Folders in the projects folder that Couchly would list as projects."""
    try:
        return {e.path for e in os.scandir(PROJECTS)
                if e.is_dir() and e.name[0] not in "._" and e.name not in GROUP_FOLDERS}
    except OSError:
        return set()


def new_project(name):
    name = name.strip() if isinstance(name, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name) or name in GROUP_FOLDERS:
        raise ValueError("Use letters, numbers, dots, dashes and underscores, starting with a letter or number.")
    path = PROJECTS / name
    try:
        path.mkdir()
    except FileExistsError:
        raise ValueError(f"{name} already exists.")
    log("new project", path)
    return str(path)


def note_phone_prompt(folder, agent):
    try:
        PHONE_PROMPTS.parent.mkdir(parents=True, exist_ok=True)
        with PHONE_PROMPTS.open("a") as f:
            f.write(json.dumps({"t": int(time.time() * 1000), "folder": folder, "agent": agent}) + "\n")
    except OSError as e:
        log("could not note the send:", e)


_prompts = {}


def prompt_times(path, key):
    """(timestamp ms, folder) for each line of a prompt log; reread only when it changes."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []
    hit = _prompts.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    out = []
    with path.open(errors="replace") as f:
        for line in f:
            try:
                m = json.loads(line)
                out.append((int(m["timestamp" if key == "project" else "t"]), m[key]))
            except (ValueError, KeyError, TypeError):
                continue
    _prompts[path] = (mtime, out)
    return out


def usage(paths):
    """Messages sent, desk and phone, in the last USAGE_DAYS, for each path. A message from a
    subfolder (shop/api) counts for the deepest listed path holding it."""
    since = (time.time() - USAGE_DAYS * 86400) * 1000
    by_len = sorted(paths, key=len, reverse=True)
    counts, owner = dict.fromkeys(paths, 0), {}
    for t, folder in prompt_times(DESK_PROMPTS, "project") + prompt_times(PHONE_PROMPTS, "folder"):
        if t < since or not isinstance(folder, str):
            continue
        if folder not in owner:
            owner[folder] = next((p for p in by_len if folder == p or folder.startswith(p + "/")), None)
        if owner[folder]:
            counts[owner[folder]] += 1
    return counts


def desk_status():
    """(folders with a desk window, those waiting on a question, folder -> agents, turns) from
    `couchly status`. A turn is one agent's {folder, agent, state, unseen}."""
    try:
        st = json.loads(run([COUCHLY, "status"]))
        # Desk windows of any agent (claude, agy, codex, opencode), per folder.
        agents = {f: a["desk"] for f, a in (st.get("agents") or {}).items() if a.get("desk")}
        return set(st["running"]) | set(agents), set(st.get("asking", [])), agents, st.get("turns") or []
    except (ValueError, KeyError, subprocess.TimeoutExpired):
        return set(), set(), {}, []


_trees, _trees_lock = {"t": 0, "git": {}}, threading.Lock()


def trees(paths):
    """folder -> {dirty, ahead, merged} for the worktrees (`couchly trees`), at most a minute old.
    It takes a second or two, so after the first time the list goes out with the last answer."""
    def load():
        try:
            _trees["git"] = json.loads(run([COUCHLY, "trees", *paths], 30))
        except (ValueError, subprocess.TimeoutExpired):
            log("couchly trees failed")
        finally:
            _trees_lock.release()
    if paths and time.time() - _trees["t"] > 60 and _trees_lock.acquire(blocking=False):
        first, _trees["t"] = not _trees["t"], time.time()
        t = threading.Thread(target=load, daemon=True)
        t.start()
        if first:
            t.join(4)
    return _trees["git"]


def recent_work():
    """The app's Recent page: see recent.py."""
    listed = projects()
    paths = sorted((r["path"] for r in listed), key=len, reverse=True)
    _, desk_asking, desk_agents, _ = desk_status()

    def owner(folder):
        p = next((p for p in paths if folder == p or folder.startswith(p + "/")), None)
        real = p and os.path.realpath(p)
        return real if real in paths else p  # a link under an old name counts as the real folder
    live = {}
    for f, agents in desk_agents.items():
        for a in agents:
            live[owner(f), a] = ("", "desk")
    for f in desk_asking:
        live[owner(f), "claude"] = ("asking", "desk")
    with sessions_lock:
        mine = [s for s in sessions.values() if s.alive() or s.busy]
    for s in mine:
        live[owner(s.folder), s.agent] = ("asking" if s.question else "busy" if s.busy else "", "phone")
    return recent.rows(listed, lambda path, agent: live.get((path, agent), ("", "")))


def agent_states(phone, working, at_desk, desk_asks, unseen):
    """One folder's sessions, one per agent in AGENTS order: [{agent, state, news, needs}]. The apps
    give each its own row. phone: the phone's sessions here; working, at_desk: agents at the desk;
    desk_asks: Claude waits for an answer there; unseen: ended turns nobody has looked at."""
    out = []
    for a in AGENTS:
        mine = [s for s in phone if s.agent == a]
        ended = {t["state"] for t in unseen if t["agent"] == a}
        asks = any(getattr(s, "question", None) for s in mine) or (a == "claude" and not mine and desk_asks)
        state = "asking" if asks else "busy" if a in working or any(s.busy for s in mine) \
            else "phone" if mine else "desk" if a in at_desk else ""
        news = "stopped" if "stopped" in ended else "done" if ended else ""
        if state or news:
            out.append({"agent": a, "state": state, "news": news, "needs": bool(news) or asks})
    return out


def projects():
    try:
        data = json.loads((DATA / "projects.json").read_text())
    except FileNotFoundError:  # the Mac app writes it when it first opens
        data = {}
    at_desk, desk_asking, desk_agents, turns = desk_status()
    with sessions_lock:
        on_phone = [(s.folder, s) for s in sessions.values() if s.alive()]
    rows = []

    def row(path, color, tags, parent):
        def inside(f):
            return f == path or f.startswith(path + "/")
        mine = [s for f, s in on_phone if inside(f)]
        here = [t for t in turns if inside(t["folder"])]
        # The phone's own sessions are known first hand; `couchly status` tells about the desk's.
        own = {(s.folder, s.agent) for s in mine}
        working = {t["agent"] for t in here if t["state"] == "working" and (t["folder"], t["agent"]) not in own}
        live = {(s.folder, s.agent) for s in mine if s.busy}
        unseen = [t for t in here if t["unseen"] and (t["folder"], t["agent"]) not in live]
        # Finished or broke off, and nobody has looked yet.
        news = "stopped" if any(t["state"] == "stopped" for t in unseen) else "done" if unseen else ""
        news_agents = {t["agent"] for t in unseen if t["state"] == news}
        state = ("asking" if any(getattr(s, "question", None) for s in mine)
                 else "busy" if any(s.busy for s in mine) else "phone") if mine \
            else "asking" if any(inside(f) for f in desk_asking) \
            else "busy" if working \
            else "desk" if any(inside(f) for f in at_desk) else ""
        # Which agents the state is about, for their logos: the phone's own sessions,
        # Claude for a desk question (only Claude asks), else the desk windows.
        found = {s.agent for s in mine} if mine else {"claude"} if state == "asking" \
            else working if state == "busy" \
            else {a for f, ags in desk_agents.items() if inside(f) for a in ags} or {"claude"}
        agents = [a for a in AGENTS if a in found]
        name = os.path.basename(path)
        at = {a for f, ags in desk_agents.items() if inside(f) for a in ags} \
            or ({"claude"} if any(inside(f) for f in at_desk) else set())
        each = agent_states(mine, working, at, any(inside(f) for f in desk_asking), unseen)
        if parent and name.startswith(os.path.basename(parent) + "-"):
            name = name[len(os.path.basename(parent)) + 1:]
        rows.append({"path": path, "name": name, "color": color, "tags": tags,
                     "worktree": bool(parent), "state": state, "agents": agents,
                     "news": news, "newsAgents": [a for a in AGENTS if a in news_agents],
                     "needs": bool(unseen) or state == "asking", "sessions": each,
                     "git": os.path.exists(os.path.join(path, ".git"))})

    # Couchly only rescans the projects folder when it comes to the front, so a folder
    # made from the phone is not in its file yet. Show those first.
    known = {p["path"] for p in data.get("projects", [])}
    for path in sorted(new_folders() - known):
        row(path, None, [], None)
    colors = data.get("worktreeColors") or {}
    groups = [(p, worktrees(p["path"])) for p in data.get("projects", []) if os.path.isdir(p["path"])]
    # Most used first: a project counts its worktrees' messages too, so they stay together.
    # Ties (and projects not used lately) keep Couchly's order.
    n = usage([p["path"] for p, _ in groups] + [w for _, ws in groups for w in ws])
    groups.sort(key=lambda g: -(n[g[0]["path"]] + sum(n[w] for w in g[1])))
    for p, ws in groups:
        row(p["path"], p.get("color"), p.get("tags") or [], None)
        for w in sorted(ws, key=lambda w: -n[w]):
            row(w, colors.get(w) or p.get("color"), [], p["path"])
    found = trees([r["path"] for r in rows if r["worktree"]])
    for r in rows:
        if r["worktree"] and r["path"] in found:
            r["tree"] = found[r["path"]]
    return rows


# ---- who is asking --------------------------------------------------------

_who = {}


def whois(ip):
    """(login, dns name) Tailscale has for an address."""
    hit = _who.get(ip)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        d = json.loads(run([TAILSCALE, "whois", "--json", ip], 10))
        who = (d["UserProfile"]["LoginName"], d["Node"]["Name"].rstrip("."))
    except (ValueError, KeyError, subprocess.TimeoutExpired, OSError):
        who = (None, None)
    _who[ip] = (time.time(), who)
    return who


OWNER, HOSTS = None, set()
MANIFEST = {
    "name": "Couchly", "short_name": "Couchly", "start_url": "/", "display": "standalone",
    "background_color": "#15171b", "theme_color": "#15171b",
    "icons": [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": p}
              for n in (192, 512) for p in ("any", "maskable")],
}


def linked_file(target, folder):
    """The path a link's target names, or None when nothing is there. Agents write file:// addresses,
    %20 for spaces, and a line number at the end (a.py:12, a.py#L12-L20)."""
    if target.startswith("file://"):
        target = "/" + target[7:].partition("/")[2]
    bare = re.sub(r"(#L\d+\S*|:\d+([:-]\d+)?)$", "", target)
    for t in (target, bare, unquote(target), unquote(bare)):
        path = os.path.realpath(os.path.join(folder, os.path.expanduser(t)))
        if t and "\0" not in t and os.path.exists(path):
            return path
    return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def allowed(self):
        host = self.headers.get("Host", "")
        if host.rsplit(":", 1)[0] not in HOSTS:
            return False  # a page on another site pointing its name at us
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != host:
            return False  # a page on another site posting to us
        if self.client_address[0] == "127.0.0.1":
            # Through `tailscale serve` (https), which says who is asking.
            return self.headers.get("Tailscale-User-Login") == OWNER
        return whois(self.client_address[0])[0] == OWNER

    def reply(self, code, body, kind="application/json"):
        if kind == "application/json":
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + ("" if kind.startswith(("image/", "audio/")) else "; charset=utf-8"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {"error": "not allowed"})
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/":
                return self.reply(200, (HERE / "index.html").read_text(), "text/html")
            if url.path == "/manifest.json":
                return self.reply(200, MANIFEST)
            if url.path in ("/icon-192.png", "/icon-512.png"):
                return self.reply(200, (HERE / url.path[1:]).read_bytes(), "image/png")
            if url.path in {f"/agent-{a}.png" for a in AGENTS}:  # logos on the project list
                return self.reply(200, (HERE / "logos" / url.path[1:]).read_bytes(), "image/png")
            if url.path == "/api/projects":
                return self.reply(200, projects())
            if url.path == "/api/recent":
                return self.reply(200, recent_work())
            if url.path == "/api/events":
                return self.events(q)
            if url.path == "/api/image":
                return self.image(q)
            if url.path == "/api/file":
                return self.file(q)
            if url.path == "/api/voices":  # the names /api/speak takes as `voice`
                return self.reply(200, json.loads(run([COUCHLY, "tts", "--list"], 30)))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            log("GET", url.path, traceback.format_exc())
            return self.reply(500, {"error": str(e)})
        self.reply(404, {"error": "not found"})

    def file(self, q):
        """What a link like [name](path) in a reply points at: a text file as plain text, or a
        picture. Relative paths are taken from the project folder (`dir`)."""
        path = linked_file(q.get("path", ""), q.get("dir") or str(PROJECTS))
        if not path:
            return self.reply(404, {"error": "This file is not on the Mac: " + q.get("path", "")})
        if os.path.isdir(path):
            return self.reply(400, {"error": "This is a folder: " + path})
        if not os.path.isfile(path):
            return self.reply(400, {"error": "This is not a regular file: " + path})
        if os.path.splitext(path)[1].lower() in IMAGE_TYPES:
            return self.image({"path": path})
        try:
            if os.path.getsize(path) > TEXT_MAX:
                return self.reply(413, {"error": f"This file is over {TEXT_MAX >> 20} MB, too big to show here: {path}"})
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            return self.reply(403, {"error": f"The Mac could not read {path}: {e.strerror}"})
        if b"\0" in data:
            return self.reply(400, {"error": "This is not a text file or a picture: " + path})
        self.reply(200, data.decode("utf-8", "replace"), "text/plain")

    def image(self, q):
        """An image file Claude pointed at with ![..](path). Pictures only; relative paths
        are taken from the project folder (`dir`)."""
        path = os.path.expanduser(q.get("path", ""))
        if not os.path.isabs(path):
            path = os.path.join(q.get("dir") or str(PROJECTS), path)
        path = os.path.realpath(path)
        kind = IMAGE_TYPES.get(os.path.splitext(path)[1].lower())
        if not kind:
            return self.reply(400, {"error": "not an image"})
        try:
            if os.path.getsize(path) > IMAGE_MAX:
                return self.reply(413, {"error": "image too big"})
            with open(path, "rb") as f:
                return self.reply(200, f.read(), kind)
        except OSError:
            return self.reply(404, {"error": "no such image"})

    def do_POST(self):
        if not self.allowed():
            return self.reply(403, {"error": "not allowed"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.reply(415, {"error": "send JSON"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self.reply(413, {"error": "too big"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/speak":
                return self.speak(body)
            fn = {"/api/open": self.open, "/api/send": self.send, "/api/stop": self.stop,
                  "/api/new": self.new, "/api/worktree": self.worktree, "/api/link": self.link,
                  "/api/answer": self.answer, "/api/upload": self.upload,
                  "/api/seen": self.seen, "/api/changes": self.changes}.get(self.path)
            if not fn:
                return self.reply(404, {"error": "not found"})
            self.reply(200, fn(body))
        except LookupError as e:
            self.reply(404, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log("POST", self.path, traceback.format_exc())
            self.reply(500, {"error": str(e)})

    def speak(self, body):
        """A reply read out loud, as one mp3. `couchly tts` drops code and tables and calls
        OpenAI's voice."""
        p = subprocess.run([COUCHLY, "tts", str(body.get("voice") or "")], input=(body.get("text") or "").encode(),
                           capture_output=True, timeout=180)
        if p.returncode or not p.stdout:
            return self.reply(502, {"error": p.stderr.decode().strip() or "no audio"})
        self.reply(200, p.stdout, "audio/mpeg")

    def open(self, body):
        info = work_session(body["path"])
        agent = body.get("agent") or "claude"
        s = session_for(info["folder"], agent)
        with s.lock:
            alive, history, after = s.alive(), s.history, s.base
        if not alive:
            saved = transcript(info["folder"], info["session_id"]) if agent == "claude" else s.saved()
            history, after = saved, s.last_id
        return {"folder": info["folder"], "name": os.path.basename(body["path"].rstrip("/")),
                "epoch": s.epoch, "history": history, "after": after, "agent": agent,
                "desk": bool(info["desk"]) and agent == "claude", "usage": s.usage,
                "link": title_link(body["path"])}

    def link(self, body):
        """{path, link}: the page the chat's title opens on the phone; an empty link takes it off."""
        path, link = body.get("path") or "", (body.get("link") or "").strip()
        if not os.path.isdir(path):
            return {"error": "No such project."}
        if link and not re.fullmatch(r"https?://[^\s/]\S*", link, re.I):
            return {"error": "That is not a web address."}
        return {"link": save_title_link(path, link)}

    def send(self, body):
        text, images = (body.get("text") or "").strip(), body.get("images") or []
        fresh = bool(body.get("fresh"))
        if not text and not images:
            return {"error": "nothing to send"}
        info = work_session(body["path"])
        agent = body.get("agent") or "claude"
        s = session_for(info["folder"], agent)
        if agent != "claude":
            with s.starting:
                err = s.prompt(text, images, fresh)
            return {"error": err} if err else {"ok": True}
        with s.starting:
            if fresh or not s.alive():
                if info["desk"]:
                    if not body.get("takeover"):
                        return {"needs_takeover": True}
                    log("taking over from the desk:", run([COUCHLY, "close", info["folder"]], 60).strip())
                    info = work_session(body["path"])
                    if info["desk"]:
                        return {"error": "Could not close the window at your desk."}
                s.close()
                for pid in info["remote"]:  # left behind by an earlier run of this server
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass
                s.start(info, fresh)
            if not s.send(text, images):
                return {"error": "Claude stopped. Try again."}
        return {"ok": True}

    def upload(self, body):
        try:
            return save_piece(body)
        except ValueError as e:
            return {"error": str(e)}

    def new(self, body):
        try:
            return {"path": new_project(body.get("name"))}
        except ValueError as e:
            return {"error": str(e)}

    def worktree(self, body):
        """{path, text}: a new worktree of path's repo (`couchly worktree`, the same as
        Couchly's +). TEXT is a branch name or a description Haiku names."""
        path, text = body.get("path") or "", (body.get("text") or "").strip()
        if not text:
            return {"error": "Say what the worktree is for."}
        if not os.path.isdir(path):
            return {"error": "No such project."}
        p = subprocess.run([COUCHLY, "worktree", path, text], capture_output=True, text=True,
                           timeout=110, stdin=subprocess.DEVNULL)
        dest = p.stdout.strip().splitlines()[-1:] if not p.returncode else []
        if not dest or not os.path.isdir(dest[0]):
            return {"error": p.stderr.strip() or "Could not make the worktree."}
        _worktrees.clear()  # so the list shows it now, not in a minute
        log("new worktree", dest[0])
        return {"path": dest[0]}

    def seen(self, body):
        """{path, agent}: the person has looked at what agent (every agent, without one) finished in path (Couchly's Mark as Seen)."""
        path, agent = body.get("path") or "", body.get("agent")
        for f, a in {(t["folder"], t["agent"]) for t in desk_status()[3]
                     if t["unseen"] and agent in (None, t["agent"])
                     and (t["folder"] == path or t["folder"].startswith(path + "/"))}:
            run([COUCHLY, "seen", f, a])
        return {}

    def changes(self, body):
        """{path}: what path changed since main (`couchly changes`): {branch, new, diff, cut}."""
        path = body.get("path") or ""
        if not os.path.isdir(path):
            return {"error": "No such project."}
        p = subprocess.run([COUCHLY, "changes", path], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        return json.loads(p.stdout) if not p.returncode else {
            "error": (p.stderr.strip().splitlines() or ["Could not read the changes."])[-1]}

    def answer(self, body):
        """{path, qid, answers: {question text: answer}}; answers null dismisses the questions."""
        answers = body.get("answers")
        if answers is not None and not (isinstance(answers, dict) and answers and all(
                isinstance(k, str) and isinstance(v, str) for k, v in answers.items())):
            return {"error": "answers must map each question to a string"}
        info = work_session(body["path"])
        if not session_for(info["folder"], body.get("agent") or "claude").answer(body.get("qid"), answers):
            return {"error": "That question is no longer waiting for an answer."}
        return {"ok": True}

    def stop(self, body):
        info = work_session(body["path"])
        session_for(info["folder"], body.get("agent") or "claude").stop()
        return {"ok": True}

    def events(self, q):
        """Server-sent events for one project. Picks up where the phone left off."""
        with sessions_lock:
            s = sessions.get((q.get("folder"), q.get("agent") or "claude"))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not s or q.get("epoch") != s.epoch:
            self.wfile.write(b'data: {"kind": "reset"}\n\n')  # the server restarted; load again
            return
        after = int(self.headers.get("Last-Event-ID") or q.get("after") or 0)
        seen, first, told = -1, True, None
        while True:
            with s.lock:
                s.lock.wait_for(lambda: first or s.last_id > after or s.partial_ver != seen, timeout=15)
                new = [e for e in s.events if e["id"] > after]
                ver, partial, busy = s.partial_ver, s.partial, s.busy
            out = ""
            for e in new:
                out += f"id: {e['id']}\ndata: {json.dumps(e)}\n\n"
                after = e["id"]
            if ver != seen:
                out += f"data: {json.dumps({'kind': 'partial', 'text': partial})}\n\n"
                seen = ver
            if first:
                out += f"data: {json.dumps({'kind': 'sync', 'busy': busy})}\n\n"
                first = False
            self.wfile.write((out or ": ping\n\n").encode())
            self.wfile.flush()
            if not busy and told != after:
                # The chat is on screen and Claude is done: Couchly need not call it new.
                told = after
                subprocess.Popen([COUCHLY, "seen", s.folder, s.agent], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.06)  # let typed-out text pile up a little between sends


def main():
    global OWNER
    if not (shutil.which(TAILSCALE) and os.path.exists(TAILSCALE)):
        sys.exit("Couchly needs Tailscale: it is how the phone reaches this Mac, and how the "
                 "server knows the phone is yours. Install it from https://tailscale.com/download")
    shutil.rmtree(NAMES, ignore_errors=True)  # links to old agent versions hold their disk space
    try:
        serve_chat()  # between agents on this Mac, so it does not wait for Tailscale
        log(f"agents chat on 127.0.0.1:{CHAT_PORT}")
    except OSError as e:
        log(f"no chat between agents: port {CHAT_PORT}: {e}")
    while True:  # Tailscale may not be up yet right after login
        try:
            ip = run([TAILSCALE, "ip", "-4"], 10).strip().splitlines()[0]
            OWNER, name = whois(ip)
            if OWNER == "tagged-devices":  # every tagged machine would then count as the owner
                sys.exit("This Mac is a tagged Tailscale device. Sign in to Tailscale with your own account.")
            if OWNER:
                break
        except (IndexError, subprocess.TimeoutExpired, OSError):
            pass
        _who.clear()
        log("waiting for Tailscale")
        time.sleep(5)
    HOSTS.update({ip, name, name.split(".")[0]})
    server = ThreadingHTTPServer((ip, PORT), Handler)
    server.daemon_threads = True
    # `tailscale serve` (set up by install.py) puts https in front of this one.
    local = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    local.daemon_threads = True
    threading.Thread(target=local.serve_forever, daemon=True).start()

    def quit(*_):
        for s in list(sessions.values()):
            if s.alive():
                s.proc.terminate()
        os._exit(0)

    signal.signal(signal.SIGTERM, quit)
    signal.signal(signal.SIGINT, quit)
    threading.Thread(target=reaper, daemon=True).start()
    threading.Thread(target=recent_work, daemon=True).start()  # the first read of all transcripts is slow
    https = f"https://{name}" + ("" if HTTPS_PORT == 443 else f":{HTTPS_PORT}")
    log(f"serving {https} and http://{ip}:{PORT} for {OWNER}, permission checks "
        + ("off" if SKIP_PERMISSIONS else "on"))
    server.serve_forever()


if __name__ == "__main__":
    main()
