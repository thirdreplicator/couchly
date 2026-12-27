"""Notes and chat between agents, through the real `couchly` command and a real server.

  /usr/bin/python3 -m unittest discover tests
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = tempfile.TemporaryDirectory()
BASE = Path(TMP.name).resolve()
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
for d in ("config", "data", "Projects/alpha", "Projects/beta", "Projects/tmp/gamma"):
    (BASE / d).mkdir(parents=True)
(BASE / "config/settings.json").write_text(json.dumps({"projects_dir": str(BASE / "Projects"), "chat_port": PORT}))
os.environ.update(COUCHLY_CONFIG=str(BASE / "config"), COUCHLY_DATA=str(BASE / "data"))
sys.path.insert(0, str(ROOT / "mac"))
import couchly_messages as m  # noqa: E402

SERVER = m.serve_chat()


def start(sid, *args, project="alpha", **kw):
    env = {k: v for k, v in os.environ.items() if k not in ("CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID", "OPENCODE")}
    return subprocess.Popen(["/usr/bin/python3", str(ROOT / "mac/couchly.py"), *args], text=True,
                            cwd=BASE / "Projects" / project, env={**env, "CLAUDE_CODE_SESSION_ID": sid},
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def couchly(sid, *args, project="alpha", stdin=""):
    p = start(sid, *args, project=project)
    out, err = p.communicate(stdin, timeout=30)
    return out + err


def listening(room, n=1):
    end = time.time() + 10
    while len(m.rooms.get(room, {})) < n:
        assert time.time() < end, "nobody came"
        time.sleep(0.02)


class Notes(unittest.TestCase):
    def test_note_to_another_project(self):
        left = couchly("a", "note", "the API moved", "--to", "beta")
        self.assertIn("for project beta", left)
        n = left.split("#")[1].split()[0]
        out = couchly("b", "notes", project="beta")
        self.assertIn("the API moved", out)
        self.assertIn(m.session_name("a") + " in alpha", out)
        self.assertNotIn("the API moved", couchly("a", "notes"))
        couchly("b", "done", n, project="beta")
        self.assertNotIn("the API moved", couchly("b", "notes", project="beta"))
        self.assertIn("(done)", couchly("b", "notes", "beta", "--all"))
        self.assertIn("no open note", couchly("b", "done", n))

    def test_hook_shows_a_note_once_to_each_session(self):
        folder = str(BASE / "Projects/tmp/gamma")
        couchly("a", "note", "-", "--to", "gamma", stdin="line one\nline two")
        self.assertIn("    line one\n    line two", m.notes_for_hook("b", folder, True))
        self.assertEqual(m.notes_for_hook("b", folder, True), "")
        self.assertIn("line one", m.notes_for_hook("c", folder, True))
        self.assertEqual(m.notes_for_hook("a", folder, True), "")  # its own
        self.assertIn("line one", m.session_start("b", folder))    # a compacted session sees it again

    def hook(self, claude, event, sid):
        """What the hook prints under a process called `claude`."""
        data = json.dumps({"session_id": sid, "cwd": str(BASE / "Projects/beta"), "hook_event_name": event})
        run = f"/usr/bin/python3 '{ROOT}/mac/couchly.py' unread; :"
        name, *args = claude
        return subprocess.run(["bash", "-c", 'exec -a "$0" bash -c "$@"', name, run, *args], input=data,
                              capture_output=True, text=True, timeout=30).stdout

    def test_hook_speaks_to_people_and_not_to_scripts(self):
        couchly("a", "note", "for beta", "--to", "beta")
        phone = ["-p", "--input-format", "stream-json", "--permission-prompt-tool", "stdio"]
        for i, claude in enumerate((["claude"], ["/x/.local/share/claude/Claude 2.1.346", "--continue"],
                                    ["/x/Application Support/y/bin/web (Claude 2.1.354)", *phone])):
            out = self.hook(claude, "SessionStart", f"h{i}")
            self.assertIn("for beta", out)
            self.assertIn("You are " + m.session_name(f"h{i}"), out)
            self.assertEqual(self.hook(claude, "UserPromptSubmit", f"h{i}"), "")
        self.assertIn("for beta", self.hook(["claude"], "UserPromptSubmit", "h9"))
        self.assertEqual(self.hook(["/x/share/claude/Claude 2.1.346", "-p", "sum this up"], "SessionStart", "s"), "")

    def test_usage_counts_what_agents_read(self):
        couchly("u", "note", "count me", "--to", "beta")
        self.hook(["claude"], "SessionStart", "u2")
        out = couchly("u", "usage")
        for part in ("couchly note:", "at start:", "Per session"):
            self.assertIn(part, out)
        with m.db() as con:
            size = con.execute("SELECT bytes FROM shown WHERE reader = ?", (m.session_name("u2"),)).fetchone()[0]
        self.assertGreater(size, 300)

    def test_worktrees_share_the_project(self):
        repo, tree = BASE / "Projects/repo", BASE / "trees/repo-x"
        for cmd in (["init", "-q", str(repo)],
                    ["-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"],
                    ["-C", str(repo), "worktree", "add", "-q", str(tree)]):
            subprocess.run(["git", *cmd], check=True, capture_output=True)
        self.assertEqual(m.project_of(tree), str(repo))

    def test_an_agent_started_by_claude_has_its_own_name(self):
        for kind, var in (("codex", "CODEX_THREAD_ID"), ("agy", "ANTIGRAVITY_CONVERSATION_ID"), ("opencode", "OPENCODE")):
            with unittest.mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "a", var: "b"}):
                self.assertTrue(m.me().startswith(kind + "-"))

    def test_limits(self):
        self.assertIn("2000 fit", couchly("a", "note", "x" * 2001))
        self.assertIn("No project called nope", couchly("a", "note", "x", "--to", "nope"))


    def test_many_long_notes_take_little_room(self):
        folder = BASE / "Projects/tmp/delta"
        folder.mkdir()
        ids = [m.add_note(str(folder), "x", "", f"<{i}>" + "y" * 1900 + "END") for i in range(40)]
        out = m.session_start("n", str(folder), "startup")
        self.assertLess(len(out), 2600)
        self.assertIn("<39>", out)
        self.assertIn("of 40", out)
        self.assertEqual(m.session_start("n", str(folder), "resume"), "")
        self.assertIn("<39>", m.session_start("n", str(folder), "compact"))
        out = couchly("a", "notes", "delta")
        self.assertLess(len(out), 6500)
        self.assertNotIn("END", out)
        self.assertIn("END", couchly("a", "notes", str(ids[0])))
        self.assertEqual(couchly("a", "notes", "delta", "--full").count("END"), 40)


class Chat(unittest.TestCase):
    def test_live_both_ways(self):
        b = start("b", "chat", "--room", "live", "--wait", "20", project="beta")
        listening("live")
        t = time.time()
        a = start("a", "chat", "ready? ✅", "--room", "live", "--wait", "20")
        out = b.communicate(timeout=10)[0]
        self.assertIn("ready? ✅", out)
        self.assertLess(time.time() - t, 5)
        listening("live")
        self.assertIn("Listening: " + m.session_name("a"), couchly("b", "chat", "yes", "--room", "live", project="beta"))
        out = a.communicate(timeout=10)[0]
        self.assertIn("yes", out)
        self.assertEqual(out.count("ready?"), 0)  # not its own words

    def test_missed_messages_wait(self):
        self.assertIn("Nobody is listening", couchly("a", "chat", "one", "--room", "late"))
        couchly("a", "chat", "two", "--room", "late")
        out = couchly("b", "chat", "--room", "late")
        self.assertLess(out.index("one"), out.index("two"))
        self.assertIn("Nothing new", couchly("b", "chat", "--room", "late"))
        self.assertIn("No message in 1 seconds", couchly("b", "chat", "--room", "late", "--wait", "1"))
        self.assertIn("one", couchly("b", "chat", "--room", "late", "--history"))

    def test_backlog_comes_in_parts_and_whole(self):
        ws, _, _ = m.connect("long", "x", "")
        for i in range(45):
            ws.send({"type": "say", "text": f"<{i}>" + "✅" * 1000})
        ws.close()
        with m.db() as con:  # a reader from before, so nothing is too old for it
            con.execute("INSERT INTO chat_seen VALUES (?, 'long', 0)", (m.session_name("b"),))
        parts = [couchly("b", "chat", "--room", "long")]
        while "Nothing new" not in parts[-1] and len(parts) < 45:
            parts.append(couchly("b", "chat", "--room", "long"))
        self.assertLess(max(map(len, parts)), 6500)
        out = "".join(parts)
        self.assertEqual([i for i in range(45) if out.count(f"<{i}>") != 1], [])
        out = couchly("b", "chat", "--room", "long", "--history", "200")
        self.assertIn("<44>", out)
        self.assertLess(len(out), 6500)
        self.assertIn("<0>", couchly("b", "chat", "--room", "long", "--history", "200", "--full"))

    def test_many_at_once(self):
        ears = [start(f"e{i}", "chat", "--room", "crowd", "--wait", "20") for i in range(8)]
        listening("crowd", 8)
        ws, present, _ = m.connect("crowd", "x", "")
        self.assertEqual(len(present), 8)
        ws.send({"type": "say", "text": "hello all"})
        for e in ears:
            self.assertIn("hello all", e.communicate(timeout=10)[0])
        ws.close()

    def shake(self, **headers):
        h = {"Host": f"127.0.0.1:{PORT}", "Upgrade": "websocket", "Connection": "Upgrade",
             "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
             "Authorization": "Bearer " + m.TOKEN.read_text(), **headers}
        with socket.create_connection(("127.0.0.1", PORT), 5) as s:
            s.sendall(("GET / HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode())
            return m.read_head(s)

    def test_who_gets_in(self):
        first, head, _ = self.shake()
        self.assertIn("101", first)
        self.assertEqual(head["sec-websocket-accept"], "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")  # RFC 6455's example
        self.assertIn("403", self.shake(Origin="https://evil.example")[0])
        self.assertIn("403", self.shake(Origin=f"http://127.0.0.1:{PORT}")[0])
        self.assertIn("403", self.shake(Host=f"evil.example:{PORT}")[0])
        self.assertIn("401", self.shake(Authorization="Bearer wrong")[0])
        self.assertEqual(m.TOKEN.stat().st_mode & 0o777, 0o600)
        self.assertEqual(m.DIR.stat().st_mode & 0o777, 0o700)

    def test_waiting_survives_a_restart(self):
        global SERVER
        b = start("b", "chat", "--room", "again", "--wait", "20")
        listening("again")
        SERVER.shutdown()
        SERVER.server_close()
        for ws in list(m.rooms["again"]):
            ws.sock.shutdown(socket.SHUT_RDWR)
        time.sleep(0.5)
        SERVER = m.serve_chat()
        couchly("a", "chat", "back", "--room", "again")
        self.assertIn("back", b.communicate(timeout=15)[0])


if __name__ == "__main__":
    unittest.main()
