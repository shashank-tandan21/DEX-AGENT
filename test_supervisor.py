import unittest

from supervisor import _parse_review_response, _select_primary_agent, run_supervisor


class SupervisorContractTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()