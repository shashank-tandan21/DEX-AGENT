"""Tests for the file actions behind the agents' tools."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import files
import privacy
import tool


class FileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for item in [
            patch.object(tool, "PROJECT_ROOT", self.root),
            *(patch.object(item, "root_dir", str(self.root)) for item in tool.file_tools),
        ]:
            item.start()
            self.addCleanup(item.stop)

    def use(self, name, **arguments):
        return tool.tools_by_name[name].invoke(arguments)

    def test_edit_changes_one_place_and_keeps_the_line_endings(self):
        path = self.root / "a.py"
        path.write_bytes(b"a = 1\r\nb = 2\r\nc = 1\r\n")
        self.assertIn("edited", self.use("edit_file", file_path="a.py", old_text="b = 2\nc", new_text="b = 3\nd"))
        self.assertEqual(path.read_bytes(), b"a = 1\r\nb = 3\r\nd = 1\r\n")

    def test_edit_refuses_text_that_is_missing_or_not_unique(self):
        path = self.root / "a.py"
        path.write_text("x = 1\nx = 1\n")
        for old, problem in (("x = 1", "found 2 times"), ("y", "was not found"), ("", "was not found")):
            with self.subTest(old=old):
                self.assertIn(problem, self.use("edit_file", file_path="a.py", old_text=old, new_text="z"))
        self.assertEqual(path.read_text(), "x = 1\nx = 1\n")
        self.assertIn("no such file", self.use("edit_file", file_path="b.py", old_text="x", new_text="z"))

    def test_hidden_secret_can_be_edited_around(self):
        path = self.root / "a.py"
        path.write_text('KEY = "sk-abcdefghijklmnopqrstuvwx"\n')
        shown = privacy.hide_secrets(self.use("read_file", file_path="a.py"))
        self.assertNotIn("sk-abc", shown)
        self.use("edit_file", file_path="a.py", old_text=shown, new_text=f"{shown}DEBUG = False\n")
        self.assertEqual(path.read_text(), 'KEY = "sk-abcdefghijklmnopqrstuvwx"\nDEBUG = False\n')

    def test_large_file_is_read_in_parts_without_losing_a_line(self):
        lines = [f"line {number}\n" for number in range(9000)]
        (self.root / "big.txt").write_text("".join(lines))
        seen, start = "", 1
        while start:
            text, _, note = self.use("read_file", file_path="big.txt", start_line=start).rpartition("\n[Lines ")
            seen += text
            start = int(note.split("start_line=")[1].split(" ")[0]) if "start_line=" in note else 0
        self.assertEqual(seen, "".join(lines))
        self.assertIn("too large", self.use("write_file", file_path="big.txt", text="x"))
        self.assertIn("edited", self.use("edit_file", file_path="big.txt", old_text="line 8999", new_text="end"))

    def test_other_encodings_are_never_overwritten(self):
        path = self.root / "old.txt"
        path.write_bytes("café".encode("latin-1"))
        self.assertIn("not UTF-8", self.use("read_file", file_path="old.txt"))
        self.assertIn("not UTF-8", self.use("write_file", file_path="old.txt", text="x"))
        self.assertEqual(path.read_bytes(), "café".encode("latin-1"))

    def test_nothing_outside_the_project_or_secret_is_touched(self):
        (self.root / ".env").write_text("A=1")
        for name, more in (("read_file", {}), ("write_file", {"text": "x"}), ("edit_file", {"old_text": "A", "new_text": "B"})):
            with self.subTest(name=name):
                self.assertIn("outside the project", self.use(name, file_path="../x.txt", **more))
                with self.assertRaises(PermissionError):
                    self.use(name, file_path=".env", **more)
        self.assertEqual((self.root / ".env").read_text(), "A=1")

    def test_search_skips_installed_packages(self):
        for name in ("a.py", "node_modules/b.py"):
            (self.root / name).parent.mkdir(exist_ok=True)
            (self.root / name).write_text("")
        self.assertEqual(self.use("file_search", pattern="*.py"), "a.py")


if __name__ == "__main__":
    unittest.main()
