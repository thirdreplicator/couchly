"""The project list's sessions: one per agent, in the order the apps show them."""
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load():
    tmp = tempfile.mkdtemp()
    os.environ["COUCHLY_CONFIG"] = os.environ["COUCHLY_DATA"] = tmp
    sys.path[:0] = [str(ROOT / "server"), str(ROOT / "mac")]
    spec = importlib.util.spec_from_file_location("couchly_server", ROOT / "server" / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server


def phone(agent, busy=False, question=None):
    return types.SimpleNamespace(agent=agent, busy=busy, question=question)


class Sessions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.states = staticmethod(load().agent_states)

    def test_order_and_states(self):
        got = self.states([phone("agy", busy=True)], {"codex"}, {"opencode", "codex", "claude"}, True, [])
        self.assertEqual([(s["agent"], s["state"], s["needs"]) for s in got],
                         [("claude", "asking", True), ("codex", "busy", False), ("agy", "busy", False),
                          ("opencode", "desk", False)])

    def test_finished_work_stays_until_seen(self):
        ended = [{"agent": "codex", "state": "done"}, {"agent": "codex", "state": "stopped"}]
        self.assertEqual(self.states([phone("claude")], set(), set(), False, ended),
                         [{"agent": "claude", "state": "phone", "news": "", "needs": False},
                          {"agent": "codex", "state": "", "news": "stopped", "needs": True}])

    def test_nothing_here(self):
        self.assertEqual(self.states([], set(), set(), False, []), [])


if __name__ == "__main__":
    unittest.main()
