"""Antigravity on the phone: a message sent during a turn steers it. Runs against a stand-in for `agy acp`."""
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
def out(o): print(json.dumps({"jsonrpc": "2.0", **o}), flush=True)
def update(kind, **u): out({"method": "session/update", "params": {"sessionId": "S", "update": {"sessionUpdate": kind, **u}}})
def says(text, mid): update("agent_message_chunk", content={"type": "text", "text": text}, messageId=mid)
def end(rid, why="end_turn"): out({"id": rid, "result": {"stopReason": why}})
turn = None
for line in sys.stdin:
    m = json.loads(line)
    method, p, rid = m.get("method"), m.get("params") or {}, m.get("id")
    if method == "initialize": out({"id": rid, "result": {}})
    elif method == "session/new": out({"id": rid, "result": {"sessionId": "S"}})
    elif method == "session/resume": says("resumed", "r"); out({"id": rid, "result": {}})
    elif method == "session/cancel": end(turn, "cancelled"); turn = None
    elif method == "session/prompt":
        text = p["prompt"][0]["text"]
        if text == "quit": sys.exit(3)
        if text == "refuse": out({"id": rid, "error": {"message": "no."}}); continue
        if turn: end(turn)
        steered, turn = turn, rid
        if text == "ask":
            out({"id": "1", "method": "session/request_permission", "params": {"options": [
                {"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]}})
        elif steered or text == "quick": says("got ", "2"); says(text, "2"); end(turn); turn = None
        else:
            says("working", "1")
            update("tool_call", toolCallId="c", name="run_command", rawInput={"CommandLine": "ls"})
    elif rid == "1": says(m["result"]["outcome"]["optionId"], "3"); end(turn); turn = None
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
        fake = tmp / "agy"
        fake.write_text(FAKE)
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        self.server.AGY = [str(fake), "acp"]
        self.server.AGY_HISTORY = tmp / "history.jsonl"
        self.server.AGY_LOG = tmp / "agy-log"
        self.server.LOGS = tmp / "logs"
        self.server.PHONE_PROMPTS = tmp / "prompts"
        self.server.login_env = lambda: dict(os.environ)
        self.server.log = lambda *a: None
        self.s = self.server.AgySession(str(tmp))
        self.addCleanup(self.s.kill)

    def wait(self, kind, n=1):
        end = time.time() + 10
        while time.time() < end:
            if sum(e["kind"] == kind for e in list(self.s.events)) >= n:
                return
            time.sleep(0.01)
        self.fail(f"no {kind}: {self.s.events}")

    def said(self):
        return [(e["kind"], e.get("text", e.get("detail", e.get("ok")))) for e in self.s.events]

    def test_a_message_during_a_turn_steers_it(self):
        self.assertIsNone(self.s.prompt("go", [], False))
        self.wait("tool")
        self.assertTrue(self.s.busy)
        self.assertIsNone(self.s.prompt("left", [], False))
        self.wait("result")
        self.assertEqual(self.said(), [("user", "go"), ("text", "working"), ("tool", "ls"), ("user", "left"),
                                       ("text", "got left"), ("result", True)])
        self.assertFalse(self.s.busy)

    def test_refusal_is_told_and_the_turn_goes_on(self):
        self.s.prompt("go", [], False)
        self.wait("tool")
        self.assertIn("Press Stop first", self.s.prompt("x", [], True))
        self.s.prompt("refuse", [], False)
        self.wait("text", 2)
        self.assertIn("no.", self.s.events[-1]["text"])
        self.assertTrue(self.s.busy)

    def test_next_turn_and_resume(self):
        self.s.prompt("quick", [], False)
        self.wait("result")
        pid = self.s.proc.pid
        self.s.prompt("quick", [], False)
        self.wait("result", 2)
        self.assertEqual(self.s.proc.pid, pid)
        again = self.server.AgySession(self.s.folder)
        self.addCleanup(again.kill)
        self.assertEqual(again.conversation(), "S")
        self.assertEqual(len(again.saved()), 4)

    def test_permission_is_refused_unless_checks_are_off(self):
        for skip, answer in ((False, "no"), (True, "yes")):
            self.server.SKIP_PERMISSIONS = skip
            n = sum(e["kind"] == "result" for e in self.s.events)
            self.s.prompt("ask", [], False)
            self.wait("result", n + 1)
            self.assertEqual(self.s.events[-2]["text"], answer)

    def test_stop_keeps_it_running_and_quit_is_told(self):
        self.s.prompt("go", [], False)
        self.wait("tool")
        self.s.stop()
        self.assertIsNone(self.s.prompt("quick", [], False))
        self.wait("result", 2)
        results = [e for e in self.s.events if e["kind"] == "result"]
        self.assertEqual([r["stopped"] for r in results], [True, False])
        self.s.prompt("quit", [], False)
        self.wait("result", 3)
        self.assertIn("quit", [e for e in self.s.events if e["kind"] == "result"][-1]["error"])


if __name__ == "__main__":
    unittest.main()
