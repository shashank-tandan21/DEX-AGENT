import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import agent_utils
import privacy
import tool
from test_flow import FlowTests, done, write

KEY = "sk-DUMMY1234567890abcdefghijkl"


class PrivacyTests(FlowTests):
    """Uses the fake model server of the flow tests."""

    def test_keys_in_code_never_reach_the_model_and_survive_a_rewrite(self):
        source = f'API_KEY = "{KEY}"\nDEBUG = True\n'
        (self.root / "settings.py").write_bytes(source.encode())

        def rewrite(body):
            seen = body["messages"][-1]["content"]
            return write("settings.py", seen.replace("True", "False"))

        report = self.run_flow(
            "Fix settings.py",
            coding=[("read_file", {"file_path": "settings.py"}), rewrite, done("settings.py")],
        )
        self.assertEqual(report["status"], "complete", report)
        self.assertNotIn(KEY, json.dumps(self.server.requests))
        self.assertEqual((self.root / "settings.py").read_bytes(), source.replace("True", "False").encode())

    def test_common_secrets_are_hidden_and_normal_code_is_not(self):
        for text, secret in (
            (f"use {KEY} now", KEY),
            ('password: "hunter2-long"', "hunter2-long"),
            ('{"client_secret": "abcdefgh1234"}', "abcdefgh1234"),
            ("db_password: str = 'correct-horse'", "correct-horse"),
            ("postgres://bob:s3cretpw@db/app", "s3cretpw"),
            ("-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----", "abc"),
            ("AKIAABCDEFGHIJKLMNOP", "AKIAABCDEFGHIJKLMNOP"),
        ):
            with self.subTest(text=text):
                hidden = privacy.hide_secrets(text)
                self.assertNotIn(secret, hidden)
                self.assertEqual(privacy.hide_secrets(hidden), hidden)
                self.assertEqual(privacy.restore_secrets(hidden), text)
        for text in ('API_KEY = os.getenv("API_KEY")', 'token = "short"', 'password = f"{value_here}"', "http://a.b/c"):
            with self.subTest(text=text):
                self.assertEqual(privacy.hide_secrets(text), text)

    def test_invented_placeholder_is_not_written(self):
        report = self.run_flow("Create a.py", coding=[write("a.py", 'K = "HIDDEN_SECRET_999"\n'), done("a.py")])
        self.assertEqual(report["status"], "escalated")
        self.assertFalse((self.root / "a.py").exists())

    def test_web_search_and_tests_need_permission(self):
        with patch.object(tool, "_web_search") as search:
            self.assertIn("did not allow", tool.duckduckgo_search.invoke("python"))
            search.assert_not_called()
            with patch.object(agent_utils, "ask_permission", lambda question: True):
                tool.duckduckgo_search.invoke(f"why does {KEY} fail")
            self.assertNotIn(KEY, search.call_args.args[0])

    def test_searches_go_to_duckduckgo_only(self):
        with patch("ddgs.DDGS") as search, patch.object(agent_utils, "ask_permission", lambda question: True):
            search.return_value.text.return_value = [{"title": "T", "href": "https://x.example", "body": "B"}]
            self.assertIn("https://x.example", tool.duckduckgo_search.invoke("python"))
            self.assertEqual(search.return_value.text.call_args.kwargs["backend"], "duckduckgo")
            search.return_value.text.side_effect = RuntimeError("no results")
            self.assertIn("often refuses", tool.duckduckgo_search.invoke("python"))

    def test_conversation_uploads_are_off(self):
        code = (
            "import main; from langsmith import utils; from langchain_core.tracers.context import _tracing_v2_is_enabled;"
            "print(utils.tracing_is_enabled(), _tracing_v2_is_enabled())"
        )
        env = {**os.environ, "LANGSMITH_TRACING": "true", "LANGCHAIN_TRACING_V2": "true", "LANGSMITH_API_KEY": "x"}
        result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, cwd=tool.APP_DIR)
        self.assertEqual(result.stdout.split(), ["False", "False"], result.stderr)

    def test_shortened_file_is_sent_back_and_reviewer_sees_the_diff(self):
        long = "".join(f"v{n} = {n}\n" for n in range(50))
        (self.root / "big.py").write_bytes(long.encode())
        report = self.run_flow(
            "Fix big.py",
            coding=[
                write("big.py", "v0 = 1\n# rest unchanged\n"), done("big.py"),
                write("big.py", long.replace("v0 = 0", "v0 = 1")), done("big.py"),
            ],
        )
        self.assertEqual((report["status"], report["rounds"]), ("complete", 2))
        self.assertIn("was shortened", self.prompts("coding")[2])
        self.assertIn("big.py: 1 lines added, 1 lines removed", self.prompts("review")[0])
        self.assertEqual(report["changes"], {"big.py": (1, 1)})


# Only the new tests run here, not the inherited ones.
for _name in [name for name in dir(FlowTests) if name.startswith("test_")]:
    setattr(PrivacyTests, _name, None)
del FlowTests

if __name__ == "__main__":
    unittest.main()
