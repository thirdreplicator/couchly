"""Codex on the phone: a message sent during a turn steers it. Runs against a stand-in for `codex app-server`."""
import importlib.util
import os
import stat
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKE = '''#!/usr/bin/python3
import json, sys
def out(o): print(json.dumps(o), flush=True)
def event(method, thread="T", **p): out({"method": method, "params": {"threadId": thread, **p}})
def says(text, thread="T"): event("item/completed", thread, item={"type": "agentMessage", "text": text})
for line in sys.stdin:
    m = json.loads(line)
    method, p = m.get("method"), m.get("params") or {}
    if method == "initialize": out({"id": m["id"], "result": {}})
    elif method in ("thread/start", "thread/resume"):
        out({"id": m["id"], "result": {"thread": {"id": "T"}, "sandbox": {"type": "workspaceWrite", "writableRoots": ["/x"]}}})
    elif method == "turn/start":
        out({"id": m["id"], "result": {"turn": {"id": "1"}}})
        text = p["input"][-1]["text"]
        if text == "quit": sys.exit(3)
        out({"id": 99, "method": "item/tool/requestUserInput", "params": {}})
        says("from a helper", "OTHER")
        event("turn/completed", "OTHER", turn={"status": "completed"})
        says("roots " + " ".join(p["sandboxPolicy"]["writableRoots"]))
    elif method == "turn/steer":
        text = p["input"][-1]["text"]
        if text == "refuse": out({"id": m["id"], "error": {"message": "cannot steer a review."}}); continue
        if text == "late":
            event("turn/completed", turn={"status": "completed"})
            out({"id": m["id"], "error": {"message": "no active turn to steer"}}); continue
        assert p["expectedTurnId"] == "1"
        out({"id": m["id"], "result": {"turnId": "1"}})
        says("steered: " + text)
        event("turn/completed", turn={"status": "completed"})
'''


class Steer(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        env = unittest.mock.patch.dict(os.environ, COUCHLY_CONFIG=str(tmp), COUCHLY_DATA=str(tmp))
        env.start()
        self.addCleanup(env.stop)
        sys.path[:0] = [str(ROOT / "server"), str(ROOT / "mac")]
        spec = importlib.util.spec_from_file_location("couchly_server", ROOT / "server" / "server.py")
        self.server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.server)
        fake = tmp / "codex"
        fake.write_text(FAKE)
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        self.server.CODEX = [str(fake), "app-server"]
        self.server.CODEX_SESSIONS = tmp / "sessions"
        self.server.LOGS = tmp / "logs"
        self.server.PHONE_PROMPTS = tmp / "prompts"
        self.server.login_env = lambda: dict(os.environ)
        self.server.log = lambda *a: None
        self.s = self.server.CodexSession(str(tmp))
        self.addCleanup(self.s.kill)

    def wait(self, kind, n=1):
        end = time.time() + 10
        while time.time() < end:
            if sum(e["kind"] == kind for e in list(self.s.events)) >= n:
                return
            time.sleep(0.01)
        self.fail(f"no {kind}: {self.s.events}")

    def said(self):
        return [(e["kind"], e.get("text", e.get("ok"))) for e in self.s.events]

    def test_a_message_during_a_turn_steers_it(self):
        self.assertIsNone(self.s.prompt("go", [], False))
        self.wait("text")
        self.assertTrue(self.s.busy)  # the helper's own turn ended; this one did not
        self.assertIsNone(self.s.prompt("left", [], False))
        self.wait("result")
        self.assertEqual(self.said(), [("user", "go"), ("text", f"roots /x {self.server.MESSAGES}"), ("user", "left"),
                                       ("text", "steered: left"), ("result", True)])

    def test_refusal_is_told_and_the_turn_goes_on(self):
        self.s.prompt("go", [], False)
        self.assertIn("cannot steer a review.", self.s.prompt("refuse", [], False))
        self.assertIn("Press Stop first", self.s.prompt("x", [], True))
        self.assertTrue(self.s.busy)

    def test_a_message_just_after_the_end_starts_the_next_turn(self):
        self.s.prompt("go", [], False)
        self.wait("text")
        self.assertIsNone(self.s.prompt("late", [], False))
        self.wait("text", 2)
        self.assertEqual([k for k, _ in self.said()], ["user", "text", "result", "user", "text"])
        self.assertTrue(self.s.busy)

    def test_stop_and_quit(self):
        self.s.prompt("go", [], False)
        self.s.stop()
        self.wait("result")
        self.assertTrue(self.s.events[-1]["stopped"])
        self.s.prompt("quit", [], False)
        self.wait("result", 2)
        self.assertIn("quit", self.s.events[-1]["error"])


if __name__ == "__main__":
    unittest.main()
