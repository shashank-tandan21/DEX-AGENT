"""Runs the real agents, tools and supervisor against a scripted fake model server."""
import builtins
import json
import logging
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage

import agent_utils
import config
import main
import supervisor
import tool

APPROVE = "VERDICT: approve\nSUMMARY: Good.\nISSUES: none"
REJECT = "VERDICT: request_changes\nSUMMARY: Not yet.\nISSUES:\n- Needs work."


def write(path, text="x = 1\n"):
    return "write_file", {"file_path": path, "text": text}


def done(files):
    return f"STATUS: done\nFILES: {files}\nSUMMARY: Did it."


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        key = getattr(self.server, "key", "")
        allowed = not key or self.headers.get("Authorization") == f"Bearer {key}"
        data = json.dumps({"data": [{"id": name} for name in getattr(self.server, "models", [])]}).encode()
        self.send_response(200 if allowed else 401)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        script = self.server.scripts[body["model"]]
        reply = script.pop(0) if len(script) > 1 else script[0]  # The last reply repeats.
        if callable(reply):
            reply = reply(body)
        if isinstance(reply, int):  # An HTTP error status.
            self.send_response(reply)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        message = {"role": "assistant", "content": reply}
        if isinstance(reply, tuple):
            call = {"name": reply[0], "arguments": json.dumps(reply[1])}
            call_id = f"call-{len(self.server.requests)}"
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": call_id, "type": "function", "function": call}],
            }
            if len(reply) == 3:
                message["tool_calls"][0]["extra_content"] = reply[2]
        data = json.dumps(
            {
                "id": "fake",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class FlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.disable(logging.CRITICAL)
        cls.addClassCleanup(logging.disable, logging.NOTSET)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "project"
        self.temp = self.root.parent / "temp"
        self.root.mkdir()
        self.temp.mkdir()
        settings = {
            "DEX_MODEL_BASE_URL": f"http://127.0.0.1:{self.server.server_port}/v1",
            "DEX_MODEL_API_KEY": "fake",
            "DEX_CODING_MODEL": "coding",
            "DEX_TASK_MODEL": "task",
            "DEX_REVIEW_MODEL": "review",
            "DEX_MODEL_TIMEOUT": "10",
            "DEX_MODEL_MAX_RETRIES": "0",
        }
        patches = [
            patch.dict(os.environ, settings),
            patch.object(tempfile, "tempdir", str(self.temp)),
            patch.object(config, "CONFIG_FILE", self.root.parent / "config.json"),
            patch.object(tool, "PROJECT_ROOT", tool.PROJECT_ROOT),
        ]
        patches += [
            patch.object(item, "root_dir", item.root_dir)
            for item in tool.tools
            if hasattr(item, "root_dir")
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        tool.set_project_root(self.root)

    def script(self, coding=("unused",), review=(APPROVE,), task=("unused",)):
        self.server.scripts = {"coding": list(coding), "review": list(review), "task": list(task)}
        self.server.requests = []

    def run_flow(self, request, about="", **scripts):
        self.script(**scripts)
        return supervisor.run_supervisor(request, about)

    def prompts(self, model):
        """The task text sent with each model call."""
        return [r["messages"][1]["content"] for r in self.server.requests if r["model"] == model]

    def test_create_file_is_reviewed_and_completed(self):
        report = self.run_flow("Create file a.py", coding=[write("a.py"), done("a.py")])
        self.assertEqual((report["status"], report["rounds"]), ("complete", 1))
        self.assertEqual((self.root / "a.py").read_text(), "x = 1\n")

    def test_request_that_needs_no_change_is_complete(self):
        (self.root / "a.py").write_text("x = 1\n")
        report = self.run_flow("Fix a.py", coding=["STATUS: done\nSUMMARY: ok", "STATUS: unchanged\nSUMMARY: It is correct."])
        self.assertEqual((report["status"], self.prompts("review")), ("complete", []))
        self.assertEqual(supervisor.format_supervisor_report(report), "Nothing needed to change: It is correct.")

    def test_question_is_answered_by_task_agent(self):
        report = self.run_flow("Explain Python", task=["A language."])
        self.assertEqual((report["status"], report["coding_summary"]), ("complete", "A language."))

    def test_endless_tool_calls_are_stopped_and_files_reported(self):
        report = self.run_flow("Create file a.py", coding=[write("a.py")])
        self.assertEqual(report["status"], "escalated")
        self.assertLessEqual(len(self.server.requests), 50)
        self.assertIn("BEFORE THE FAILURE: a.py", report["coding_summary"])
        self.assertFalse((self.root / "a.py").exists())

    def test_reviewer_is_told_about_unreported_files(self):
        self.run_flow("Create file a.py", coding=[write("a.py"), write("extra.py"), done("a.py")])
        self.assertIn("Touched files: a.py, extra.py", self.prompts("review")[0])

    def test_reviewer_sees_files_from_every_round(self):
        report = self.run_flow(
            "Create two files",
            coding=[write("a.py"), done("a.py"), write("b.py"), done("a.py, b.py")],
            review=[REJECT, APPROVE],
        )
        self.assertEqual((report["status"], report["rounds"]), ("complete", 2))
        self.assertIn("Touched files: a.py, b.py", self.prompts("review")[1])

    def test_deleting_a_file_can_be_approved(self):
        (self.root / "old.txt").write_text("x")
        report = self.run_flow(
            "Delete old.txt", coding=[("file_delete", {"file_path": "old.txt"}), done("old.txt")]
        )
        self.assertEqual(report["status"], "complete")
        self.assertIn("old.txt (deleted)", self.prompts("review")[0])

    def test_unreadable_review_is_retried_with_the_reviewer(self):
        report = self.run_flow(
            "Create file a.py", coding=[write("a.py"), done("a.py")], review=["Looks fine", APPROVE]
        )
        self.assertEqual((report["status"], report["rounds"]), ("complete", 1))
        self.assertEqual(len(self.prompts("coding")), 2)

    def test_approval_that_lists_issues_is_sent_back(self):
        contradictory = "VERDICT: approve\nSUMMARY: Ok.\nISSUES:\n- SQL injection"
        report = self.run_flow(
            "Create file a.py",
            coding=[write("a.py"), done("a.py"), write("a.py", "x = 2\n"), done("a.py")],
            review=[contradictory, APPROVE],
        )
        self.assertEqual((report["status"], report["rounds"]), ("complete", 2))
        self.assertIn("SQL injection", self.prompts("coding")[2])

    def test_revision_round_keeps_project_notes(self):
        self.run_flow(
            "Update that file",
            about="Uses Flask",
            coding=[write("a.py"), done("a.py"), write("a.py", "x = 2\n"), done("a.py")],
            review=[REJECT, APPROVE],
        )
        self.assertTrue(all("Uses Flask" in prompt for prompt in self.prompts("coding")))

    def test_clarifying_question_stops_for_the_user(self):
        for reply in ("Which file?", "STATUS: question\nQUESTION: Which file?"):
            with self.subTest(reply=reply):
                report = self.run_flow("Update the file", coding=[reply])
                self.assertEqual((report["status"], report["rounds"]), ("needs_input", 1))
                self.assertEqual(report["coding_summary"], "Which file?")

    def test_cli_sends_the_answer_back_to_the_coding_agent(self):
        self.script(coding=["Which file?", write("a.py"), done("a.py")])
        with patch.object(main, "launch_app_ui"), patch.object(main.app_ui, "ask_line", lambda prompt, _: input(prompt)), patch.object(
            builtins, "input", side_effect=["", "", "Update the file", "a.py", "exit"]
        ), patch.object(builtins, "print"), patch.object(agent_utils, "show_progress"), patch.object(
            agent_utils, "ask_permission"
        ), patch.object(agent_utils, "approve_changes"), patch.object(main.preview, "approve_changes", return_value=True):
            main.main(str(self.root))
        self.assertIn("User's answer: a.py", self.prompts("coding")[1])
        self.assertTrue((self.root / "a.py").exists())

    def test_agents_stay_inside_the_chosen_folder(self):
        outside = self.root.parent / f"{self.root.name}-outside.txt"
        self.addCleanup(outside.unlink, missing_ok=True)
        report = self.run_flow(
            "Create file a.py",
            coding=[
                write(f"../{outside.name}"),
                ("safe_shell_cmd", {"command": "python -m py_compile a.py"}),
                write("a.py"),
                ("safe_shell_cmd", {"command": "python -m py_compile a.py"}),
                done("a.py"),
            ],
        )
        results = [m["content"] for m in self.server.requests[4]["messages"] if m["role"] == "tool"]
        self.assertFalse(outside.exists())
        self.assertTrue((self.root / "a.py").exists())
        self.assertFalse((tool.APP_DIR / "a.py").exists())
        self.assertIn("Exit code: 1", results[1])
        self.assertIn("Exit code: 0", results[3])
        self.assertEqual(report["status"], "complete")

    def test_large_files_are_still_checked_for_changes(self):
        (self.root / "data.txt").write_text("12345678")
        with patch.object(supervisor, "HASH_SIZE_LIMIT", 4):
            report = self.run_flow(
                "Update data.txt", coding=[write("data.txt", "123456789"), done("data.txt")]
            )
        self.assertEqual(report["status"], "complete")

    def test_secret_file_contents_never_reach_the_model(self):
        (self.root / ".env").write_text("API_KEY=TOPSECRET123")
        report = self.run_flow(
            "Create file a.py",
            coding=[
                ("read_file", {"file_path": ".env"}),
                ("copy_file", {"source_path": ".env", "destination_path": "b.txt"}),
                ("safe_shell_cmd", {"command": "cat .env"}),
                write("a.py"),
                done("a.py"),
            ],
            review=[("read_file", {"file_path": ".env"}), APPROVE],
        )
        self.assertEqual(report["status"], "complete")
        self.assertIn("may hold secrets", json.dumps(self.server.requests))
        self.assertNotIn("TOPSECRET123", json.dumps(self.server.requests))

    def tree(self):
        return {
            str(path.relative_to(self.root)): path.read_text() if path.is_file() else None
            for path in self.root.rglob("*")
        }

    def fill_project(self):
        for name in ("edit.txt", "delete.txt", "move.txt", "folder/inner.txt"):
            (self.root / name).parent.mkdir(exist_ok=True)
            (self.root / name).write_text(f"original {name}")
        (self.root / "folder" / "empty").mkdir()
        (self.root / "target").mkdir()

    CHANGES = [
        write("edit.txt", "first"),
        write("edit.txt", "second"),
        write("new/deep/file.txt"),
        ("file_delete", {"file_path": "delete.txt"}),
        ("move_file", {"source_path": "move.txt", "destination_path": "target"}),
        ("copy_file", {"source_path": "edit.txt", "destination_path": "copy.txt"}),
        ("move_file", {"source_path": "folder", "destination_path": "renamed"}),
        write("renamed/inner.txt", "changed after the move"),
    ]

    def test_rejected_task_puts_everything_back(self):
        self.fill_project()
        before = self.tree()
        report = self.run_flow("Change files", coding=[*self.CHANGES, done("edit.txt")], review=[REJECT])
        self.assertEqual(report["status"], "escalated")
        self.assertEqual(self.tree(), before)
        attempt = Path(report["undo"]["attempt"])
        self.assertEqual((attempt / "edit.txt").read_text(), "second")
        self.assertEqual(report["undo"]["skipped"] + report["undo"]["untracked"], [])
        self.assertIn(str(attempt), supervisor.format_supervisor_report(report))

    def test_approved_task_keeps_changes_and_cleans_up(self):
        self.fill_project()
        report = self.run_flow("Change files", coding=[*self.CHANGES, done("edit.txt")])
        self.assertEqual(report["status"], "complete")
        self.assertEqual((self.root / "edit.txt").read_text(), "second")
        self.assertEqual((self.root / "renamed" / "inner.txt").read_text(), "changed after the move")
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_ctrl_c_and_crashes_put_files_back(self):
        self.fill_project()
        before = self.tree()
        for error in (KeyboardInterrupt, SystemExit):
            with self.subTest(error=error), patch.object(supervisor, "run_review_agent", side_effect=error):
                if error is KeyboardInterrupt:
                    self.assertEqual(self.run_flow("Change files", coding=[*self.CHANGES, done("edit.txt")])["status"], "stopped")
                else:
                    with self.assertRaises(SystemExit):
                        self.run_flow("Change files", coding=[*self.CHANGES, done("edit.txt")])
                self.assertEqual(self.tree(), before)
        self.assertIsNone(tool.journal)

    def test_undo_keeps_edits_made_by_the_user_meanwhile(self):
        self.fill_project()

        def user_edits_then_review_fails(*_):
            (self.root / "edit.txt").write_text("typed by the user")
            raise RuntimeError("review offline")

        with patch.object(supervisor, "run_review_agent", side_effect=user_edits_then_review_fails):
            report = self.run_flow("Change files", coding=[*self.CHANGES[:4], done("edit.txt")])
        self.assertEqual((self.root / "edit.txt").read_text(), "typed by the user")
        self.assertTrue((self.root / "delete.txt").exists())
        self.assertEqual(report["undo"]["skipped"], ["edit.txt"])
        self.assertEqual((Path(report["undo"]["originals"]) / "edit.txt").read_text(), "original edit.txt")

    def test_folder_with_secret_file_cannot_be_moved(self):
        (self.root / "config").mkdir()
        (self.root / "config" / ".env").write_text("KEY=1")
        self.run_flow(
            "Move config",
            coding=[("move_file", {"source_path": "config", "destination_path": "c2"}), write("a.py"), done("a.py")],
        )
        self.assertTrue((self.root / "config" / ".env").exists())

    def test_failing_tools_do_not_end_the_task(self):
        for call in (
            ("safe_shell_cmd", {"command": "dir"}),
            ("validator_tool", {"path": "../outside"}),
        ):
            with self.subTest(call=call), patch.object(
                tool.subprocess, "run", side_effect=FileNotFoundError("missing")
            ):
                (self.root / "a.py").unlink(missing_ok=True)
                report = self.run_flow("Create file a.py", coding=[call, write("a.py"), done("a.py")])
                self.assertEqual(report["status"], "complete")


class ProjectFolderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for item in [patch.object(tool, "PROJECT_ROOT", tool.PROJECT_ROOT)] + [
            patch.object(item, "root_dir", item.root_dir) for item in tool.tools if hasattr(item, "root_dir")
        ]:
            item.start()
            self.addCleanup(item.stop)

    def test_unsafe_folders_are_refused(self):
        before = tool.PROJECT_ROOT
        for folder in (self.root / "missing", self.root.anchor, Path.home(), tool.APP_DIR, tool.APP_DIR.parent):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                tool.set_project_root(folder)
        self.assertEqual(tool.PROJECT_ROOT, before)

    def choose(self, folder="", env="", answers=()):
        with patch.dict(os.environ, {"DEX_PROJECT_ROOT": env}), patch.object(
            builtins, "input", side_effect=answers
        ), patch.object(builtins, "print"):
            return main.choose_project_root(folder)

    def test_folder_comes_from_argument_setting_or_question(self):
        root = str(self.root)
        for options in ({"folder": root}, {"env": root}, {"env": root + "/missing", "answers": ["", f'"{root}"']}):
            with self.subTest(options=options):
                tool.PROJECT_ROOT = tool.APP_DIR
                self.assertTrue(self.choose(**options))
                self.assertEqual(tool.PROJECT_ROOT, self.root)

    def test_exit_at_the_folder_question_stops(self):
        self.assertFalse(self.choose(answers=["exit"]))


class RoutingAndParsingTests(unittest.TestCase):
    def test_unclear_requests_are_left_to_the_model(self):
        for request in ("crea un archivo hola.py", "app.py me login page banao", "I want a login page", "The login button is broken", "Thanks"):
            with self.subTest(request=request):
                self.assertEqual(supervisor._select_primary_agent(request), "")
        for reply, expected in (("ANSWER", "task_agent"), ("WORK", "coding_agent"), ("Hmm", "coding_agent")):
            with self.subTest(reply=reply), patch.object(supervisor, "run_agent", return_value={"messages": [AIMessage(reply)]}):
                self.assertEqual(supervisor.choose_agent("Thanks"), expected)

    def test_reported_files_can_be_written_in_many_ways(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(tool, "PROJECT_ROOT", Path(folder).resolve()):
            (tool.PROJECT_ROOT / "a.py").write_text("x = 1\n")
            for text in ("a.py (created)", "`a.py` - new file", "[a.py]", "./a.py", "a.py and the docs", "none", ""):
                with self.subTest(text=text):
                    self.assertEqual(supervisor._verify_coding_result(text, {}, ["a.py"]), "")
            self.assertIn("missing.py", supervisor._verify_coding_result("a.py, missing.py (new)", {}, ["a.py"]))

    def test_routing(self):
        coding = (
            "Fix the bug in app_ui.py", "Add a login function to main.py", "Refactor supervisor.py",
            "Implement a calculator class", "Build a calculator script", "Make a calculator",
            "Rename tool.py to tools.py", "Can you update README.md?", "How about you update README.md",
            "Please make it blue", "The code in main.py is broken, fix it", "Try again", "Do it", "No, make it red", "Run the tests", "Is app.py broken? Fix it",
        )
        task = (
            "What does the update function in main.py do?", "Does main.py change any file?",
            "Can you explain how to add a function?", "Should I add a test file?", "Make a summary",
        )
        for expected, requests in (("coding_agent", coding), ("task_agent", task)):
            for request in requests:
                with self.subTest(request=request):
                    self.assertEqual(supervisor._select_primary_agent(request), expected)

    def test_review_formats(self):
        cases = (
            ("**VERDICT:** approve\n**SUMMARY:** ok\n**ISSUES:** none", "approve"),
            ("VERDICT: approve\nSUMMARY: ok\nISSUES:\n- none", "approve"),
            ("VERDICT: approve\nSUMMARY: ok\nISSUES: No blocking issues found.", "approve"),
            ("VERDICT: approve\nSUMMARY: ok\nISSUES:\n- None of the inputs are checked", "request_changes"),
            ("## VERDICT: request_changes\nSUMMARY: no\nISSUES:\n1. Broken", "request_changes"),
            ("VERDICT: approve\nSUMMARY: ok\nISSUES:", ""),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                normalized = supervisor._normalize_labels(text)
                self.assertEqual(supervisor._parse_review_response(normalized)[0], expected)


if __name__ == "__main__":
    unittest.main()
