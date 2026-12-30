import unittest
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from tool import PROJECT_ROOT
from supervisor import (
    _parse_review_response,
    _select_primary_agent,
    _verify_coding_result,
    run_supervisor,
)


class SupervisorContractTests(unittest.TestCase):
    @staticmethod
    def _agent_result(content):
        return {"messages": [SimpleNamespace(content=content)]}

    def test_informational_requests_use_task_agent(self):
        requests = (
            "Explain how to change a variable",
            "What is a change request?",
            "Tell me about Python",
            "Write a summary of this file",
        )
        for request in requests:
            with self.subTest(request=request):
                self.assertEqual(_select_primary_agent(request), "task_agent")

    def test_explicit_file_requests_use_coding_agent(self):
        requests = (
            "Change app_ui.py",
            "Create a new file called report.md",
            "Update the README documentation",
            "Edit the calculate function in code",
        )
        for request in requests:
            with self.subTest(request=request):
                self.assertEqual(_select_primary_agent(request), "coding_agent")

    def test_review_parser_accepts_and_rejects_contracts(self):
        self.assertEqual(
            _parse_review_response(
                "VERDICT: approve\nSUMMARY: Looks good\nISSUES: none"
            ),
            ("approve", ""),
        )
        verdict, issue = _parse_review_response("VERDICT: approve\nSUMMARY: Looks good")
        self.assertEqual(verdict, "")
        self.assertIn("ISSUES", issue)

    def test_invalid_round_count_is_rejected(self):
        with self.assertRaises(ValueError):
            run_supervisor("Explain Python", max_rounds=0)

    def test_coding_request_is_approved_after_first_review(self):
        coding = self._agent_result(
            "STATUS: done\nFILES: app_ui.py\nSUMMARY: Updated the UI."
        )
        review = self._agent_result(
            "VERDICT: approve\nSUMMARY: The change is correct.\nISSUES: none"
        )
        snapshots = [{"app_ui.py": "before"}, {"app_ui.py": "after"}]
        with patch("supervisor.run_coding_agent", return_value=coding), patch(
            "supervisor.run_review_agent", return_value=review
        ), patch("supervisor._project_snapshot", side_effect=snapshots):
            report = run_supervisor("Update app_ui.py")

        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["verdict"], "approve")
        self.assertEqual(report["rounds"], 1)
        self.assertEqual(len(report["history"]), 1)

    def test_review_changes_are_sent_to_a_second_coding_round(self):
        coding_results = [
            self._agent_result("STATUS: done\nFILES: app_ui.py\nSUMMARY: First attempt."),
            self._agent_result("STATUS: done\nFILES: app_ui.py\nSUMMARY: Fixed the issue."),
        ]
        review_results = [
            self._agent_result(
                "VERDICT: request_changes\nSUMMARY: Add validation.\nISSUES:\n- Missing validation."
            ),
            self._agent_result(
                "VERDICT: approve\nSUMMARY: Validation is present.\nISSUES: none"
            ),
        ]
        snapshots = [
            {"app_ui.py": "before-1"},
            {"app_ui.py": "after-1"},
            {"app_ui.py": "before-2"},
            {"app_ui.py": "after-2"},
        ]
        with patch("supervisor.run_coding_agent", side_effect=coding_results) as coding_mock, patch(
            "supervisor.run_review_agent", side_effect=review_results
        ), patch("supervisor._project_snapshot", side_effect=snapshots):
            report = run_supervisor("Update app_ui.py")

        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["rounds"], 2)
        self.assertEqual([item["verdict"] for item in report["history"]], ["request_changes", "approve"])
        self.assertIn("Missing validation", coding_mock.call_args_list[1].args[0])

    def test_malformed_review_is_retried_then_escalated(self):
        coding = self._agent_result(
            "STATUS: done\nFILES: app_ui.py\nSUMMARY: Updated the UI."
        )
        malformed_review = self._agent_result("The implementation looks fine.")
        snapshots = [{"app_ui.py": "before"}, {"app_ui.py": "after"}]
        with patch("supervisor.run_coding_agent", return_value=coding), patch(
            "supervisor.run_review_agent", return_value=malformed_review
        ) as review_mock, patch("supervisor._project_snapshot", side_effect=snapshots):
            report = run_supervisor("Update app_ui.py", max_rounds=1)

        self.assertEqual(report["status"], "escalated")
        self.assertEqual(report["verdict"], "needs_discussion")
        self.assertEqual(review_mock.call_count, 2)
        self.assertEqual(report["rounds"], 1)
        self.assertIn("could not be parsed", report["review_summary"])

    def test_coding_agent_failure_is_escalated_with_history(self):
        with patch(
            "supervisor.run_coding_agent", side_effect=RuntimeError("model offline")
        ), patch("supervisor._project_snapshot", return_value={}):
            report = run_supervisor("Update app_ui.py")

        self.assertEqual(report["status"], "escalated")
        self.assertEqual(report["verdict"], "needs_discussion")
        self.assertIn("model offline", report["coding_summary"])
        self.assertEqual(report["history"][0]["verdict"], "needs_discussion")

    def test_review_agent_failure_is_escalated_with_error(self):
        coding = self._agent_result(
            "STATUS: done\nFILES: app_ui.py\nSUMMARY: Updated the UI."
        )
        snapshots = [{"app_ui.py": "before"}, {"app_ui.py": "after"}]
        with patch("supervisor.run_coding_agent", return_value=coding), patch(
            "supervisor.run_review_agent", side_effect=RuntimeError("review offline")
        ), patch("supervisor._project_snapshot", side_effect=snapshots):
            report = run_supervisor("Update app_ui.py")

        self.assertEqual(report["status"], "escalated")
        self.assertEqual(report["verdict"], "needs_discussion")
        self.assertIn("review offline", report["review_summary"])

    def test_task_agent_failure_is_escalated(self):
        with patch(
            "supervisor.run_task_agent", side_effect=RuntimeError("task offline")
        ):
            report = run_supervisor("Explain Python")

        self.assertEqual(report["status"], "escalated")
        self.assertEqual(report["agent_used"], "task_agent")
        self.assertIn("task offline", report["coding_summary"])

    def test_verification_rejects_missing_reported_file(self):
        issue = _verify_coding_result("missing.py", {})
        self.assertIn("does not exist", issue)

    def test_verification_rejects_unchanged_reported_file(self):
        path = PROJECT_ROOT / "README.md"
        digest = sha256(path.read_bytes()).hexdigest()
        issue = _verify_coding_result("README.md", {"README.md": digest})
        self.assertIn("was not changed", issue)

    def test_verification_rejects_outside_project_file(self):
        issue = _verify_coding_result("../outside.py", {})
        self.assertIn("outside the project", issue)


if __name__ == "__main__":
    unittest.main()