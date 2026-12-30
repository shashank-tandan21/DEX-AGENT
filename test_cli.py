"""Runs the terminal app: real menus fed with key presses, against a fake model server."""
import builtins
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from prompt_toolkit.application import create_app_session
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

import agent_utils
import app_ui
import config
import hardware
import llm
import main
import memory
import model_setup
import preview
import skills
import tool
from test_flow import APPROVE, FakeModel, done, write

ENTER, DOWN = "\r", "\x1b[B"
ask_line = app_ui.ask_line  # The real one; the tests answer with input().
USE_TOOL = ("get_current_time", {})


class CliTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        self.server.models = ["text-embedding-small", "model-a", "model-b"]
        self.server.key = ""
        self.server.requests = []
        self.server.scripts = {"model-a": [USE_TOOL], "model-b": [USE_TOOL]}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"

        self.output = []
        clean = {name: value for name, value in os.environ.items() if not name.startswith("DEX_")}
        patches = [
            patch.dict(os.environ, clean, clear=True),
            patch.object(config, "CONFIG_FILE", self.base / "home" / "config.json"),
            patch.object(model_setup, "LOCAL_SERVERS", {"Fake": self.url}),
            patch.object(main, "launch_app_ui"),
            patch.object(app_ui, "ask_line", lambda prompt, _: input(prompt)),
            patch.object(llm, "_picker", None),
            patch.object(hardware, "find_card", lambda: hardware.Card("Test card", 24)),
            patch.object(agent_utils, "show_progress", agent_utils.show_progress),
            patch.object(agent_utils, "ask_permission", agent_utils.ask_permission),
            patch.object(agent_utils, "approve_changes", agent_utils.approve_changes),
            patch.object(preview, "_stop_asking", False),
            patch.object(preview.questionary, "print", lambda text, style="": self.output.append(text)),
            patch.object(tool, "PROJECT_ROOT", tool.PROJECT_ROOT),
            patch.object(builtins, "print", lambda *text, **_: self.output.append(" ".join(map(str, text)))),
        ]
        patches += [
            patch.object(item, "root_dir", item.root_dir) for item in tool.tools if hasattr(item, "root_dir")
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def keys(self, *presses):
        """Type into the real questionary menus."""
        pipe = create_pipe_input()
        stream = pipe.__enter__()
        self.addCleanup(pipe.__exit__, None, None, None)
        session = create_app_session(input=stream, output=DummyOutput())
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        stream.send_text("".join(presses))

    def run_app(self, *lines, team={}):
        if team is not None:
            config.save_project_team(self.project, team)
        with patch.object(builtins, "input", side_effect=lines):
            main.main(str(self.project))
        return "\n".join(self.output)

    def use_saved_model(self):
        config.save_model(self.url, "", "model-a")

    def test_first_run_finds_the_server_and_saves_the_model(self):
        self.keys(ENTER, DOWN, DOWN, ENTER)
        self.assertTrue(model_setup.run_setup())
        os.environ.clear()
        settings = config.load_settings()
        self.assertEqual(
            (settings.base_url, settings.coding_model, settings.review_model, settings.request_timeout),
            (self.url, "model-b", "model-b", 300.0),
        )

    def test_key_is_asked_again_when_wrong_and_not_saved_without_consent(self):
        self.server.key = "right"
        self.keys(ENTER, "wrong", ENTER, "right", ENTER, DOWN, ENTER, "n")
        self.assertTrue(model_setup.run_setup())
        self.assertEqual(config.load_settings().api_key, "right")
        self.assertNotIn("right", config.CONFIG_FILE.read_text())
        self.assertIn("did not accept", "\n".join(self.output))
        self.assertNotIn("wrong", "\n".join(self.output))

    def test_saved_model_with_unsaved_key_asks_only_for_the_key(self):
        self.use_saved_model()
        self.server.key = "right"
        self.keys("right", ENTER)
        self.assertTrue(main.prepare_model())
        self.assertEqual(config.load_settings().api_key, "right")

    def test_key_is_saved_with_consent(self):
        self.server.key = "right"
        self.keys(ENTER, "right", ENTER, DOWN, ENTER, "y")
        self.assertTrue(model_setup.run_setup())
        os.environ.clear()
        self.assertEqual(config.load_settings().api_key, "right")

    def test_model_without_tools_is_reported_and_cancel_keeps_the_old_one(self):
        self.use_saved_model()
        self.server.scripts["model-b"] = ["It is noon."]
        # Pick model-b, refuse it, then cancel the server menu.
        self.keys(ENTER, DOWN, DOWN, ENTER, "n", DOWN, DOWN, DOWN, ENTER)
        self.assertFalse(model_setup.run_setup())
        self.assertIn("did not use a tool", "\n".join(self.output))
        self.assertEqual(config.load_settings().coding_model, "model-a")

    def test_online_service_asks_for_the_key_first(self):
        self.server.key = "right"
        self.server.models = ["paid", "model-a:free", "whisper-large"]
        self.server.scripts["model-a:free"] = [USE_TOOL]
        # Online service, first service, wrong key, right key, first model, do not save the key.
        self.keys(DOWN, ENTER, ENTER, "wrong", ENTER, "right", ENTER, DOWN, ENTER, "n")
        with patch.object(model_setup, "ONLINE_SERVICES", {"Service": self.url}), patch.object(
            model_setup, "LOCAL_SERVERS", {"None": "http://127.0.0.1:9/v1"}
        ):
            self.assertTrue(model_setup.run_setup())
        self.assertEqual(config.load_settings().coding_model, "model-a:free")
        self.assertIn("are sent to this service", "\n".join(self.output))
        self.assertNotIn("right", config.CONFIG_FILE.read_text())

    def test_unsaved_key_is_asked_even_if_the_service_does_not_check_it(self):
        config.save_model(self.url, "", "model-a", ask_key=True)
        self.keys("my-key", ENTER)
        self.assertTrue(main.prepare_model())
        self.assertEqual(config.load_settings().api_key, "my-key")

    def test_addresses_are_completed(self):
        for typed, expected in (
            ("localhost:1234", "http://localhost:1234/v1"),
            ("http://host:1/v1/", "http://host:1/v1"),
            ("https://host/v1/chat/completions", "https://host/v1"),
            ("", ""),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(model_setup.clean_address(typed), expected)

    def test_first_start_to_finished_task(self):
        self.keys(ENTER, DOWN, ENTER, ENTER)
        self.server.scripts["model-a"] = [USE_TOOL, write("a.py"), done("a.py"), APPROVE, "It sets x."]
        text = self.run_app("A small demo, only the readme is done", "Create file a.py", "What does it do?", "exit")
        self.assertTrue((self.project / "a.py").exists())
        for expected in ("Welcome", "Ready. Using model-a", "Writing a.py", "Reviewing the changes", "Done: Did it.",
                         "Files: a.py", "It sets x.", "Goodbye."):
            self.assertIn(expected, text)
        coding, question = (self.server.requests[i]["messages"][1]["content"] for i in (1, 4))
        self.assertIn("only the readme is done", coding)
        self.assertIn("Create file a.py", question)  # The chat remembers earlier requests.

    def test_project_is_described_only_once(self):
        self.use_saved_model()
        self.run_app("My shop", "exit")
        self.assertIn("About:   My shop", self.run_app("exit"))

    def test_commands(self):
        self.use_saved_model()
        other = self.base / "other"
        other.mkdir()
        with patch.object(main, "get_project_setup", side_effect=[("A", "B", "C"), ("A", None, None)]):
            text = self.run_app(
                "", "/help", "/about Uses Flask", "/stack", "/stack", "/nope", f'/project "{other}"', "Other notes", "",
                "/clear", "y", "/exit",
            )
        for expected in ("Tell me what to build", "About:   Uses Flask", "framework: B", "Nothing changed",
                         "Unknown command /nope", str(other), "Other notes", "0 tasks deleted"):
            self.assertIn(expected, text)
        self.assertEqual(self.server.requests, [])

    def test_failed_model_can_be_replaced_by_auto_on_the_spot(self):
        self.use_saved_model()
        os.environ["DEX_MODEL_MAX_RETRIES"] = "0"
        self.server.scripts = {"model-a": [503], "model-b": [USE_TOOL, "Hello there."]}
        self.keys(ENTER)  # The first choice is auto.
        text = self.run_app("", "What is this?", "/status", "exit")
        for expected in ("model-a is busy", "Using model-b", "Hello there.", "auto, now using model-b"):
            self.assertIn(expected, text)
        self.assertNotIn("503", text)
        os.environ.clear()
        self.assertEqual(config.load_settings().coding_model, llm.AUTO)

    def test_failed_model_can_be_tried_again_or_replaced_or_dropped(self):
        self.use_saved_model()
        os.environ["DEX_MODEL_MAX_RETRIES"] = "0"
        self.server.scripts = {"model-a": [503], "model-b": [USE_TOOL, "Hello there."]}
        # Try again; choose another model: model-b.
        self.keys(DOWN, ENTER, DOWN, DOWN, ENTER, DOWN, DOWN, ENTER)
        self.assertIn("Hello there.", self.run_app("", "What is this?", "exit"))
        self.assertEqual(config.load_settings().coding_model, "model-b")

        self.server.scripts["model-b"] = [503]
        self.keys(DOWN, DOWN, DOWN, ENTER)
        self.assertIn("Goodbye.", self.run_app("What is this?", "exit"))

    def test_auto_can_be_chosen_at_setup(self):
        self.server.scripts = {"model-a": [429], "model-b": [USE_TOOL, "Hi."]}
        self.keys(ENTER, ENTER)
        self.assertTrue(model_setup.run_setup())
        os.environ.clear()
        self.assertEqual(config.load_settings().coding_model, llm.AUTO)
        self.assertEqual(config.auto_model(self.url), "model-b")

    def test_team_is_asked_once_and_can_be_changed_in_plain_words(self):
        self.use_saved_model()
        text = self.run_app("", "5 subAgent 1 supervisor agent and 2 evaluators , 1 testor", "/status", "exit", team=None)
        self.assertIn("1 supervisor, 5 workers, 2 evaluators, 1 tester", text)
        self.assertIn("worker5, evaluator1, evaluator2, tester1", text)
        self.output.clear()
        text = self.run_app("i want 3 workers and 30 reviewers", "y", "exit", team=None)
        self.assertIn("evaluators must be between 1 and 20", text)
        self.assertEqual({**config.project_team(self.project), "supervisors": 1}, {"supervisors": 1, "workers": 3, "evaluators": 20, "testers": 0})
        self.run_app("i need 1 worker and 1 tester", "n", "exit", team=None)  # It may also be work.
        self.assertEqual(config.project_team(self.project)["workers"], 3)
        self.run_app("/team off", "exit", team=None)
        self.assertEqual(config.project_team(self.project), {})

    def test_small_card_gives_advice_and_warnings_but_blocks_nothing(self):
        self.server.models = ["big:30b", "small:4b"]
        self.server.scripts = {"small:4b": [USE_TOOL, write("a.py"), done("a.py"), APPROVE]}
        self.keys(ENTER, DOWN, DOWN, ENTER, ENTER)  # The server, the small model, and later: apply.
        with patch.object(hardware, "find_card", lambda: hardware.Card("Tiny card", 4)):
            self.assertTrue(model_setup.run_setup())
            text = self.run_app("", "/team 3 workers", "/team off", "/status", "Create a whole website", "exit")
            self.assertEqual(llm.AutoPicker(config.load_settings()).models, ["small:4b", "big:30b"])
        self.assertIn("up to about 5B", text)
        self.assertIn("Several weak agents", text)
        self.assertIn("Card:    Tiny card, 4 GB", text)
        self.assertIn("big task for a small model", text)
        self.assertTrue((self.project / "a.py").exists())
        self.assertNotIn("Tiny card", str(self.server.requests))  # The model's server never hears about the card.

    def test_work_for_an_unknown_member_is_refused(self):
        self.use_saved_model()
        self.assertIn("no team yet", self.run_app("", "@worker1 make a.py", "exit"))
        text = self.run_app("@worker7 make a.py", "exit", team={"workers": 2, "evaluators": 1, "testers": 0})
        self.assertIn("There is no worker7", text)

    def test_skill_is_written_used_and_deleted(self):
        self.use_saved_model()
        self.server.scripts["model-a"] = [write("a.py"), done("a.py"), APPROVE]
        self.keys(ENTER)  # Apply the changes.
        text = self.run_app(
            "", "/skills new", "Code Style", "when writing Python", "Always use tabs.", "Never use print.", "", "y",
            "/code-style", "/code-style Create a.py", "exit",
        )
        self.assertIn("Add what you want", text)
        for request in self.server.requests:
            self.assertIn("SKILL code-style, chosen by the user", request["messages"][1]["content"])
            self.assertIn("Always use tabs.\nNever use print.", request["messages"][1]["content"])
        self.assertNotIn("Remembered as a project rule", text)  # The skill is not part of the user's own words.
        self.assertTrue((self.project / "a.py").exists())
        self.keys(ENTER, DOWN, ENTER)
        self.assertIn("Deleted.", self.run_app("/skills", "/code-style Create b.py", "exit"))
        self.assertEqual(skills.installed(), [])
        self.assertIn("Unknown command /code-style", "\n".join(self.output))

    def test_skill_is_added_only_after_a_yes(self):
        self.use_saved_model()
        source = self.base / "review-tips"
        source.mkdir()
        (source / "SKILL.md").write_text("---\nname: review-tips\ndescription: for reviews\n---\nLook twice.")
        (self.base / "team.txt").write_text("x")
        text = self.run_app("", f'/skills add "{source}"', "n", "/skills add nothing.md", f"/skills add {self.base / 'team.txt'}", "exit")
        self.assertIn("Look twice.", text)
        self.assertIn("I cannot open", text)
        self.assertIn("already a command", text)
        self.assertEqual(skills.installed(), [])
        self.run_app(f"/skills add {source}", "y", "exit")
        self.assertEqual(skills.find("review-tips").description, "for reviews")

    def test_slash_opens_a_short_menu(self):
        self.use_saved_model()
        self.assertEqual(len(main.MENU), 4)
        self.keys(DOWN, DOWN, DOWN, ENTER, *[DOWN] * 6, ENTER)  # Settings, then status.
        self.assertIn("Memory:", self.run_app("", "/", "exit").split("What do you want")[1])
        self.keys(*[DOWN] * 3, ENTER)  # Settings, then "about", which asks for the text.
        self.run_app("/settings", "A shop", "exit")
        self.assertEqual(config.project_notes(self.project), "A shop")
        self.keys(*[DOWN] * 4, ENTER)  # Back.
        self.run_app("/", "exit")

    def test_typing_a_request_completes_commands_and_keeps_pasted_lines_together(self):
        def suggested(text):
            found = app_ui.completer(main.MENU).get_completions(Document(text), CompleteEvent())
            return [item.text for item in found]

        self.assertEqual(suggested("/"), list(main.MENU))
        self.assertEqual((suggested("/te"), suggested("add a / page")), (["/team"], []))
        with patch.object(app_ui.sys, "stdin") as stdin, patch.object(app_ui.sys, "stdout") as stdout:
            stdin.isatty.return_value = stdout.isatty.return_value = True
            self.keys("\x1b[200~Create a page\nwith a form\x1b[201~", ENTER)
            self.assertEqual(ask_line("dex> ", main.MENU), "Create a page\nwith a form")

    def test_memory_survives_a_restart_and_can_be_searched_and_deleted(self):
        self.use_saved_model()
        self.server.scripts["model-a"] = ["It is a shop. The password is hunter2!"]
        self.run_app("", "What is this?", "exit")
        text = self.run_app("/status", "/memory", "/memory find shop", "exit")
        self.assertIn("1 earlier tasks", text)
        self.assertGreaterEqual(text.count("What is this?"), 2)
        saved = next((config.CONFIG_FILE.parent / "memory").iterdir())
        self.assertNotIn("hunter2", saved.read_text())
        record_id = json.loads(saved.read_text())["id"]
        self.assertIn("no such task", self.run_app("/memory forget 1", "exit"))
        self.assertIn("Deleted.", self.run_app(f"/memory forget #{record_id}", "exit"))
        self.assertFalse(saved.exists())

    def test_memory_can_be_off_but_the_chat_is_still_remembered(self):
        self.use_saved_model()
        self.server.scripts["model-a"] = ["It is a shop.", "Yes."]
        self.run_app("", "/memory off", "What is this?", "Is it done?", "exit")
        self.assertIn("It is a shop.", self.server.requests[-1]["messages"][1]["content"])
        self.assertFalse((config.CONFIG_FILE.parent / "memory").exists())

    def test_shared_memory_is_offered_and_joined_by_choice(self):
        self.use_saved_model()
        (self.project / memory.SHARED_FOLDER).mkdir()
        record = {"id": "aaaaaaaa", "when": "2026-01-01 10:00:00", "status": "complete", "request": "Add the cart",
                  "result": "Added.", "files": {}}
        (self.project / memory.SHARED_FOLDER / "asha.jsonl").write_text(json.dumps(record))
        self.server.scripts["model-a"] = ["It is a shop."]
        text = self.run_app("", "What is this?", "/memory share asha", "/memory share ben", "What is it?", "exit")
        self.assertIn("Agents of asha left shared memory", text)
        self.assertIn("Someone else in this project uses that name", text)
        before, after = (r["messages"][1]["content"] for r in self.server.requests[-2:])
        self.assertNotIn("Add the cart", before)
        self.assertIn("by asha: Add the cart", after)
        self.assertIn("What is it?", (self.project / memory.SHARED_FOLDER / "ben.jsonl").read_text())

    def test_privacy_says_where_the_code_goes(self):
        self.use_saved_model()
        self.assertIn("your code stays on your computer", self.run_app("", "/privacy", "exit"))

    def test_permission_is_no_unless_the_user_says_yes(self):
        for answer, expected in (("y", True), ("", False), ("n", False), (EOFError, False)):
            with self.subTest(answer=answer), patch.object(builtins, "input", side_effect=[answer]):
                self.assertEqual(main.ask_permission("Run?"), expected)

    def change_file(self, *lines, reply=write("a.py")):
        self.use_saved_model()
        during = []

        def finish(body):
            during.append((self.project / "a.py").exists())
            return done("a.py")

        self.server.scripts["model-a"] = [reply, finish, APPROVE]
        text = self.run_app("", *lines, "exit")
        self.assertEqual(during, [False])  # The project is untouched while the agents work.
        return text

    def test_changes_are_applied_only_after_a_yes(self):
        self.keys(ENTER)
        text = self.change_file("Create a.py")
        self.assertIn("a.py  (new, +1 -0 lines)", text)
        self.assertIn("+x = 1", text)
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")

    def test_discard_and_ctrl_c_leave_the_project_alone(self):
        for press in (DOWN + ENTER, "\x03"):
            with self.subTest(press=press):
                self.keys(press)
                self.assertIn("Not applied", self.change_file("Create a.py"))
                self.assertEqual(list(self.project.iterdir()), [])

    def test_long_changes_can_be_shown_in_full(self):
        long = "".join(f"v{n} = {n}\n" for n in range(60))
        self.keys(DOWN, ENTER, ENTER)
        text = self.change_file("Create a.py", reply=write("a.py", long))
        self.assertLess(text.index("more lines"), text.index("+v59 = 59"))
        self.assertTrue((self.project / "a.py").exists())

    def test_user_can_stop_being_asked(self):
        self.use_saved_model()
        self.server.scripts["model-a"] = [write("a.py"), done("a.py"), APPROVE, write("b.py"), done("b.py"), APPROVE]
        self.keys(DOWN, DOWN, ENTER)
        self.run_app("", "Create a.py", "Create b.py", "exit")
        self.assertTrue((self.project / "b.py").exists())

    def test_hidden_characters_are_shown(self):
        preview.show_changes({"a.py": ("new", ["+ok\x1b[2K\r\u202e"])}, None)
        self.assertIn("ok<U+001B>[2K<U+000D><U+202E>", self.output[-1])

    def test_offline_model_and_ctrl_c_end_politely(self):
        config.save_model("http://127.0.0.1:9/v1", "", "model-a")
        with patch.object(model_setup, "run_setup", return_value=False) as setup:
            text = self.run_app()
        setup.assert_called_once()
        self.assertIn("unavailable", text)
        self.use_saved_model()
        with patch.object(builtins, "input", side_effect=KeyboardInterrupt):
            main.main(str(self.project))
        self.assertEqual(self.output[-1], "Goodbye.")


if __name__ == "__main__":
    unittest.main()
