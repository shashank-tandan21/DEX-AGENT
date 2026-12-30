"""Tests for reading and storing the user's skills."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config
import skills


class SkillTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        item = patch.object(config, "CONFIG_FILE", self.base / "home" / "config.json")
        item.start()
        self.addCleanup(item.stop)

    def test_common_ways_to_write_a_skill(self):
        for head, description in (
            ("description: Simple", "Simple"), ('description: "With: colon"', "With: colon"),
            ("description: >-\n  Two\n  lines\nlicense: MIT", "Two lines"), ("license: MIT", "Do it. --- More."),
        ):
            with self.subTest(head=head):
                skill = skills.read(f"---\r\nname: My Skill\n{head}\n---\nDo it.\n---\nMore.")
                self.assertEqual((skill.name, skill.description, skill.text), ("my-skill", description, "Do it.\n---\nMore."))

    def test_unusable_skills_are_refused(self):
        for text, name in (("", "a"), ("---\nname: a\n---\n", ""), ("x", ""), ("x", "../a"), ("x", "a" * 41), ("x" * 20_001, "a")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                skills.read(text, name)
        (self.base / "x.png").write_bytes(b"\x89\xff")
        with self.assertRaises(ValueError):
            skills.load(self.base / "x.png")

    def test_hidden_characters_become_visible(self):
        self.assertEqual(skills.read("a\033[2J\u202eb क्\u200dष", "a").text, "a?[2J?b क्\u200dष")

    def test_saved_skill_is_read_back_the_same(self):
        skill = skills.read("Line 1\n\n  Line 2", "a")
        skills.save(skill)
        self.assertEqual(skills.installed(), [skill])
        self.assertEqual(skills.load(skills.folder() / "a"), skill)
        (skills.folder() / "a" / "mine.txt").write_text("keep")
        skills.remove("a")
        self.assertEqual(skills.installed(), [])
        self.assertTrue((skills.folder() / "a" / "mine.txt").exists())

    def test_nothing_is_added_without_skills(self):
        self.assertEqual(skills.brief("x", "x"), "x")


if __name__ == "__main__":
    unittest.main()
