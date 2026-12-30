import unittest
from unittest.mock import patch

import hardware

LOCAL, NETWORK, ONLINE = "http://127.0.0.1:11434/v1", "http://192.168.1.5:11434/v1", "https://example.com/v1"


def card(gb):
    return patch.object(hardware, "find_card", lambda: hardware.Card("Test card", gb) if gb else None)


class HardwareTests(unittest.TestCase):
    def test_model_size_is_read_from_the_name(self):
        for name, size in {
            "qwen3:8b": 8, "qwen/qwen3-coder-30b": 30, "qwen3-coder-30b-a3b": 30, "mixtral:8x7b": 56, "llama3.2:1b": 1,
            "qwen2.5-0.5b-instruct": 0.5, "phi-3.5": 0, "gemini-3-flash": 0, "": 0,
        }.items():
            with self.subTest(name=name):
                self.assertEqual(hardware.model_size(name), size)

    def test_advice_and_warning_agree(self):
        for gb in (4, 6, 8, 12, 16, 24, 48):
            with self.subTest(gb=gb), card(gb):
                largest = hardware.largest_model(hardware.find_card())
                self.assertIn(f"about {largest}B", hardware.advice())
                self.assertEqual(hardware.model_warning(f"model:{largest}b", LOCAL), "")
                self.assertIn("slow", hardware.model_warning(f"model:{largest + 2}b", LOCAL))

    def test_only_a_server_on_this_computer_is_compared_with_the_card(self):
        with card(4):
            self.assertTrue(hardware.model_warning("model:70b", "http://localhost:1234/v1"))
            for url in (NETWORK, ONLINE):
                self.assertEqual(hardware.model_warning("model:70b", url), "")
                self.assertEqual(hardware.task_warning("Build a website", "unnamed", url), "")

    def test_no_card_is_explained(self):
        with card(0):
            self.assertIn("none found", hardware.advice())
            self.assertEqual(hardware.model_warning("model:70b", LOCAL), "")
            self.assertEqual(hardware.team_warning(5, "unnamed", LOCAL), "")

    def test_unreadable_hardware_never_stops_the_app(self):
        self.addCleanup(hardware.find_card.cache_clear)
        for system, reader in {"Windows": "_windows_cards", "Linux": "_linux_cards", "Darwin": "_mac_cards"}.items():
            hardware.find_card.cache_clear()
            with self.subTest(system=system), patch.object(hardware.platform, "system", return_value=system), patch.object(
                hardware, reader, side_effect=OSError("no access")
            ):
                self.assertIsNone(hardware.find_card())
        hardware.find_card.cache_clear()
        with patch.object(hardware.platform, "system", return_value="Other"):
            self.assertIsNone(hardware.find_card())

    def test_nvidia_on_linux(self):
        class Result:
            stdout = "NVIDIA GeForce RTX 4090, 24564\nbroken line\n"

        with patch.object(hardware.Path, "glob", return_value=[]), patch.object(
            hardware.Path, "is_file", return_value=True
        ), patch.object(hardware.subprocess, "run", return_value=Result):
            found = hardware._linux_cards()
        self.assertEqual([(item.name, round(item.gb)) for item in found], [("NVIDIA GeForce RTX 4090", 24)])

    def test_big_tasks_are_noticed(self):
        big = ("build me a shopping website", "Create a whole website", "write a game from scratch", "make a todo app",
               "Build an online book store with a cart.", "fix every bug in the whole project", "word " * 200)
        small = ("add a button to the app", "create a function for the store", "build a store.py with add()",
                 "make the app title red", "create a test for the website", "write an app.py", "Create a.py", "")
        for request in (*big, *small):
            with self.subTest(request=request[:40]):
                self.assertEqual(bool(hardware.task_warning(request, "model:4b", LOCAL)), request in big)
                self.assertEqual(hardware.task_warning(request, "model:30b", LOCAL), "")

    def test_small_team_or_strong_model_gets_no_warning(self):
        self.assertTrue(hardware.team_warning(3, "model:4b", ONLINE))
        self.assertEqual(hardware.team_warning(1, "model:4b", LOCAL), "")
        self.assertEqual(hardware.team_warning(3, "model:30b", LOCAL), "")


if __name__ == "__main__":
    unittest.main()
