"""/api/file: what a link to a file on the Mac opens."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load():
    os.environ["COUCHLY_CONFIG"] = os.environ["COUCHLY_DATA"] = tempfile.mkdtemp()
    sys.path[:0] = [str(ROOT / "server"), str(ROOT / "mac")]
    spec = importlib.util.spec_from_file_location("couchly_server", ROOT / "server" / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server


class Files(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = load()
        cls.dir = os.path.realpath(tempfile.mkdtemp())
        for name, data in {"a b.py": b"x = 1\n", "n:12": b"odd", "bin": b"a\0b", "p.png": b"\x89PNG",
                           "big": b"x" * (cls.server.TEXT_MAX + 1)}.items():
            Path(cls.dir, name).write_bytes(data)

    def get(self, path):
        h = object.__new__(self.server.Handler)
        said = []
        h.reply = lambda *a: said.append(a)
        h.file({"path": path, "dir": self.dir})
        return said[0]

    def test_ways_to_write_a_path(self):
        for t in ("a b.py", "a%20b.py", "a b.py:3", "a%20b.py#L3-L9", self.dir + "/a b.py:3:1",
                  "file://" + self.dir + "/a%20b.py", "file://localhost" + self.dir + "/a%20b.py"):
            self.assertEqual(self.get(t), (200, "x = 1\n", "text/plain"), t)
        self.assertEqual(self.get("n:12")[1], "odd")  # a real name wins over a line number

    def test_picture(self):
        self.assertEqual(self.get("p.png"), (200, b"\x89PNG", "image/png"))

    def test_what_cannot_be_shown(self):
        for t, code in (("nope.py", 404), ("", 404), (".", 400), ("bin", 400), ("big", 413), ("/dev/null", 400)):
            self.assertEqual(self.get(t)[0], code, t)

    def test_needs_the_login(self):
        h = object.__new__(self.server.Handler)
        said = []
        h.allowed, h.path = lambda: False, "/api/file?path=/etc/hosts"
        h.reply = lambda *a: said.append(a)
        h.do_GET()
        self.assertEqual(said[0][0], 403)


if __name__ == "__main__":
    unittest.main()
