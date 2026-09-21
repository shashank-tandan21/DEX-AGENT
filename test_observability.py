import logging
import unittest
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from observability import log_event, new_task_id
from supervisor import run_supervisor


class ObservabilityTests(unittest.TestCase):
    def test_task_ids_are_short_and_unique(self):
        first = new_task_id()
        second = new_task_id()
        self.assertEqual(len(first), 12)
        self.assertNotEqual(first, second)

    def test_log_event_filters_sensitive_fields(self):
        stream = StringIO()
        logger = logging.getLogger("observability-test")
        logger.handlers.clear()
        logger.propagate = False
        logger.setLevel(logging.INFO)
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)

        log_event(
            logger,
            "test_event",
            task_id="abc123",
            round=1,
            user_input="private prompt",
            api_key="secret-key",
        )

        output = stream.getvalue()
        self.assertIn("event=test_event", output)
        self.assertIn("task_id='abc123'", output)
        self.assertNotIn("private prompt", output)
        self.assertNotIn("secret-key", output)

    def test_supervisor_emits_completion_event_without_prompt_content(self):
        stream = StringIO()
        logger = logging.getLogger("supervisor")
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            coding = {"messages": [SimpleNamespace(content="STATUS: done\nFILES: app_ui.py\nSUMMARY: Updated.")]}
            review = {"messages": [SimpleNamespace(content="VERDICT: approve\nSUMMARY: Good.\nISSUES: none")]}
            snapshots = [{"app_ui.py": "before"}, {"app_ui.py": "after"}]
            with patch("supervisor.run_coding_agent", return_value=coding), patch(
                "supervisor.run_review_agent", return_value=review
            ), patch("supervisor._project_snapshot", side_effect=snapshots):
                run_supervisor("Update app_ui.py with secret prompt text")
        finally:
            logger.removeHandler(handler)

        output = stream.getvalue()
        self.assertIn("event=supervisor_started", output)
        self.assertIn("event=review_completed", output)
        self.assertIn("event=supervisor_completed", output)
        self.assertNotIn("secret prompt text", output)


if __name__ == "__main__":
    unittest.main()
