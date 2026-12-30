"""Tests for the live panel, on a small imitation of a terminal."""
import io
import re
import unittest
from unittest.mock import patch

import dashboard


class Screen(io.StringIO):
    """Understands only the codes that the panel uses. Text outside the panel is not placed."""

    def isatty(self):
        return True

    def lines(self):
        """What the last drawing shows, line by line."""
        frame = self.getvalue().split("\0337\033[1;1H")[-1].split("\0338")[0]
        text = re.sub(r"\033\[(?:\d+m|2K)", "", "\033[1;1H" + frame)
        rows = {}
        for row, column, part in re.findall(r"\033\[(\d+);(\d+)H([^\033]*)", text):
            rows[int(row)] = rows.get(int(row), "").ljust(int(column) - 1) + part
        return [rows[number] for number in sorted(rows)]


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.screen = Screen()
        self.size = (100, 30)
        for item in (
            patch.object(dashboard.sys, "stdout", self.screen),
            patch.object(dashboard.shutil, "get_terminal_size", lambda: self.size),
            patch.dict(dashboard.os.environ),
        ):
            item.start()
            self.addCleanup(item.stop)
        dashboard.os.environ.pop("NO_COLOR", None)

    def test_panel_shows_progress_and_approval_in_the_top_right(self):
        with dashboard.live("Create a shop", "model-a"):
            dashboard.set_state("waiting", "worker1", "worker2", "evaluator1", "evaluator2", "evaluator3", "evaluator4")
            dashboard.set_state("done", "worker1")
            dashboard.set_state("working", "worker2")
            dashboard.set_state("approve", "evaluator1", "evaluator2", "evaluator3")
            dashboard.set_state("request_changes", "evaluator4")
            dashboard.set_state("working", "tester1")
            self.assertIn(" 60%  3/5 votes", "\n".join(self.screen.lines()))
            dashboard.set_state("approve", "tester1")
            dashboard.add_tokens(1234)
            dashboard.message("Reviewing the changes...")
            lines = self.screen.lines()
        self.assertEqual(len(lines), dashboard.HEIGHT)
        self.assertTrue(all(len(line) == 100 for line in lines), lines)
        text = "\n".join(lines)
        for part in (" 50%  1 working", "100%  4/4 done", " 80%  4/5 votes", "Tokens 1,234", "Create a shop", "Now: worker2", "Reviewing"):
            self.assertIn(part, text)
        self.assertTrue(self.screen.getvalue().endswith("\033[r\0338"))  # The whole window scrolls again.

    def test_questions_get_the_whole_window(self):
        with dashboard.live("x", "m") as panel:
            with dashboard.paused():
                before = self.screen.getvalue()
                dashboard.set_state("working", "worker1")
                self.assertEqual(self.screen.getvalue(), before)
            self.assertTrue(panel.visible)

    def test_window_can_become_too_small_and_large_again(self):
        with dashboard.live("x", "m"):
            self.size = (50, 30)
            dashboard.set_state("working", "worker1")
            self.assertTrue(self.screen.getvalue().endswith("\033[1;30r\0338"))
            self.size = (120, 40)
            dashboard.set_state("done", "worker1")
            self.assertEqual({len(line) for line in self.screen.lines()}, {120})

    def test_no_panel_without_a_terminal_or_colours(self):
        for change in ({"isatty": lambda: False}, {}):
            with self.subTest(change=change), patch.multiple(self.screen, **change) if change else patch.dict(
                dashboard.os.environ, NO_COLOR="1"
            ):
                with dashboard.live("x", "m"):
                    dashboard.message("Working")
        self.assertEqual(self.screen.getvalue(), "Working\nWorking\n")

    def test_control_characters_from_a_model_are_not_run(self):
        with dashboard.live("x\033[2J", "m"):
            dashboard.message("  Reading \033]0;evil\a.py")
        self.assertNotIn("\033]0;", self.screen.getvalue())
        self.assertNotIn("\033[2J", self.screen.getvalue())


if __name__ == "__main__":
    unittest.main()
