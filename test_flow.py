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

import coding_agent
import main
import review_agent
import supervisor
import task_agent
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

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        script = self.server.scripts[body["model"]]
        reply = script.pop(0) if len(script) > 1 else script[0]  # The last reply repeats.
        message = {"role": "assistant", "content": reply}
        if isinstance(reply, tuple):
            call = {"name": reply[0], "arguments": json.dumps(reply[1])}
            call_id = f"call-{len(self.server.requests)}"
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": call_id, "type": "function", "function": call}],
            }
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
        self.root = Path(folder.name).resolve()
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
            patch.object(supervisor, "PROJECT_ROOT", self.root),
            patch.object(tool, "PROJECT_ROOT", self.root),
        ]
        patches += [
            patch.object(item, "root_dir", str(self.root))
            for item in tool.tools
            if hasattr(item, "root_dir")
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        for module, name in (
            (coding_agent, "coding_agent"),
            (task_agent, "task_agent"),
            (review_agent, "review_agent"),
        ):
            agent = patch.object(module, name, getattr(module, f"build_{name}")())
            agent.start()
            self.addCleanup(agent.stop)

    def script(self, coding=("unused",), review=(APPROVE,), task=("unused",)):
        self.server.scripts = {"coding": list(coding), "review": list(review), "task": list(task)}
        self.server.requests = []

    def run_flow(self, request, session_context="", **scripts):
        self.script(**scripts)
        return supervisor.run_supervisor(request, session_context=session_context)

    def prompts(self, model):
        """The task text sent with each model call."""
        return [r["messages"][1]["content"] for r in self.server.requests if r["model"] == model]

    def test_create_file_is_reviewed_and_completed(self):
        report = self.run_flow("Create file a.py", coding=[write("a.py"), done("a.py")])
        self.assertEqual((report["status"], report["rounds"]), ("complete", 1))
        self.assertEqual((self.root / "a.py").read_text(), "x = 1\n")

    def test_question_is_answered_by_task_agent(self):
        report = self.run_flow("Explain Python", task=["A language."])
        self.assertEqual((report["status"], report["coding_summary"]), ("complete", "A language."))

    def test_endless_tool_calls_are_stopped_and_files_reported(self):
        report = self.run_flow("Create file a.py", coding=[write("a.py")])
        self.assertEqual(report["status"], "escalated")
        self.assertLessEqual(len(self.server.requests), 50)
        self.assertIn("NOT REVIEWED: a.py", report["coding_summary"])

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

    def test_revision_round_keeps_conversation_context(self):
        self.run_flow(
            "Update that file",
            session_context="Files changed: a.py",
            coding=[write("a.py"), done("a.py"), write("a.py", "x = 2\n"), done("a.py")],
            review=[REJECT, APPROVE],
        )
        self.assertTrue(all("Files changed: a.py" in prompt for prompt in self.prompts("coding")))

    def test_clarifying_question_stops_for_the_user(self):
        for reply in ("Which file?", "STATUS: question\nQUESTION: Which file?"):
            with self.subTest(reply=reply):
                report = self.run_flow("Update the file", coding=[reply])
                self.assertEqual((report["status"], report["rounds"]), ("needs_input", 1))
                self.assertEqual(report["coding_summary"], "Which file?")

    def test_cli_sends_the_answer_back_to_the_coding_agent(self):
        self.script(coding=["Which file?", write("a.py"), done("a.py")])
        with patch.object(main, "run_startup_checks") as health, patch.object(
            main, "launch_app_ui"
        ), patch.object(main, "get_project_setup", return_value=("", "", "")), patch.object(
            builtins, "input", side_effect=["Update the file", "a.py", "exit"]
        ), patch.object(builtins, "print"):
            health.return_value.ok = True
            main.main()
        self.assertIn("User's answer: a.py", self.prompts("coding")[1])
        self.assertTrue((self.root / "a.py").exists())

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


class RoutingAndParsingTests(unittest.TestCase):
    def test_routing(self):
        coding = (
            "Fix the bug in app_ui.py", "Add a login function to main.py", "Refactor supervisor.py",
            "Implement a calculator class", "Build a calculator script", "Make a calculator",
            "Rename tool.py to tools.py", "Can you update README.md?", "How about you update README.md",
            "Please make it blue", "The code in main.py is broken, fix it",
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
