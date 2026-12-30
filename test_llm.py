import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import openai
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import agent_utils
import config
import llm
from test_flow import FakeModel
from tool import get_current_time

USE_TOOL = ("get_current_time", {})


class ModelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        self.server.models = ["a", "b", "c"]
        self.server.requests = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        self.progress = []
        environment = {
            "DEX_MODEL_BASE_URL": self.url, "DEX_MODEL_API_KEY": "k", "DEX_MODEL_MAX_RETRIES": "0",
            "DEX_CODING_MODEL": llm.AUTO, "DEX_MODEL_TIMEOUT": "10",
        }
        for item in (
            patch.dict(os.environ, environment),
            patch.object(config, "CONFIG_FILE", Path(folder.name) / "config.json"),
            patch.object(llm, "_picker", None),
            patch.object(agent_utils, "show_progress", self.progress.append),
        ):
            item.start()
            self.addCleanup(item.stop)

    def ask(self, messages="hi"):
        settings = config.load_settings()
        return llm.call_model(settings, settings.coding_model, [get_current_time], messages)

    def used(self):
        return [request["model"] for request in self.server.requests]

    def test_auto_skips_busy_limited_and_toolless_models(self):
        self.server.models = ["a", "b", "c", "d"]
        self.server.scripts = {"a": [503], "b": [429], "c": ["no tools"], "d": [USE_TOOL, "hello"]}
        self.assertEqual(self.ask().content, "hello")
        self.assertEqual(self.ask().content, "hello")
        self.assertEqual(self.used(), ["a", "b", "c", "d", "d", "d"])  # It stays with the working model.
        self.assertEqual(config.auto_model(self.url), "d")
        self.assertTrue(any("b has reached its usage limit" in line for line in self.progress))

    def test_auto_switches_in_the_middle_of_a_conversation(self):
        self.server.scripts = {"a": [USE_TOOL, "first", 503], "b": [USE_TOOL, "second"]}
        self.assertEqual(self.ask().content, "first")
        self.assertEqual(self.ask().content, "second")

    def test_auto_starts_with_the_model_that_worked_last_time(self):
        config.save_auto_model(self.url, "c")
        self.server.scripts = {"c": ["hello"]}
        self.ask()
        self.assertEqual(self.used(), ["c"])

    def test_auto_gives_up_with_a_clear_message_and_can_try_again(self):
        self.server.scripts = {name: [503] for name in "abc"}
        with self.assertRaisesRegex(llm.ModelError, "No model is available right now"):
            self.ask()
        self.server.scripts = {name: [USE_TOOL, "hello"] for name in "abc"}
        with self.assertRaises(llm.ModelError):
            self.ask()
        llm.try_all_again()
        self.assertEqual(self.ask().content, "hello")

    def test_auto_does_not_try_every_model_with_a_wrong_key(self):
        self.server.scripts = {name: [401] for name in "abc"}
        with self.assertRaisesRegex(llm.ModelError, "did not accept the API key"):
            self.ask()
        self.assertEqual(self.used(), ["a"])

    def test_silent_online_model_is_skipped(self):
        self.server.scripts = {"a": ["slow"], "b": [USE_TOOL, "hello"]}
        real_ask = llm._ask

        def ask(settings, model, *arguments):
            self.waits.append(settings.request_timeout)
            if model == "a":
                raise openai.APITimeoutError(request=None)
            return real_ask(settings, model, *arguments)

        for local, longest in ((False, 45), (True, 300)):
            self.waits = []
            with self.subTest(local=local), patch.object(llm, "_ask", ask), patch.object(llm, "_picker", None), patch.object(
                llm, "is_local", return_value=local
            ), patch.dict(os.environ, {"DEX_MODEL_TIMEOUT": "300"}), patch.object(llm, "auto_model", return_value=""):
                self.server.scripts["b"] = [USE_TOOL, "hello"]
                self.assertEqual(self.ask().content, "hello")
                self.assertEqual(max(self.waits), longest)

    def test_local_addresses_are_recognised(self):
        for host, expected in (("127.0.0.1:1", True), ("localhost:1", True), ("192.168.1.5", True), ("[::1]:1", True),
                               ("host.docker.internal:1", True), ("api.groq.com", False), ("8.8.8.8", False)):
            with self.subTest(host=host):
                self.assertEqual(llm.is_local(f"http://{host}/v1"), expected)

    def test_auto_prefers_free_and_cheap_models(self):
        self.assertEqual(llm.rank_models(["x-pro", "x-mini", "x-tts", "x-embedding"]), ["x-mini", "x-pro"])
        self.assertEqual(llm.rank_models(["paid-mini", "big:free"]), ["big:free"])
        self.assertEqual(llm.rank_models(["llama", "qwen-coder"]), ["qwen-coder", "llama"])

    def test_gemini_tool_signature_is_sent_back(self):
        os.environ["DEX_CODING_MODEL"] = "a"
        extra = {"google": {"thought_signature": "SIGNED"}}
        self.server.scripts = {"a": [(*USE_TOOL, extra), "done"]}
        reply = self.ask()
        self.ask([HumanMessage("hi"), reply, ToolMessage("noon", tool_call_id=reply.tool_calls[0]["id"])])
        self.assertEqual(self.server.requests[1]["messages"][1]["tool_calls"][0]["extra_content"], extra)

    def test_other_servers_never_get_the_gemini_placeholder(self):
        call = AIMessage("", tool_calls=[{"name": "get_current_time", "args": {}, "id": "1"}])
        messages = [HumanMessage("hi"), call, ToolMessage("noon", tool_call_id="1")]
        google = "https://generativelanguage.googleapis.com/v1beta/openai"
        for url, expected in ((self.url, False), (google, True)):
            payload = llm.ChatModel(base_url=url, api_key="k", model="a")._get_request_payload(messages)
            self.assertEqual("extra_content" in payload["messages"][1]["tool_calls"][0], expected)

    def test_leaked_thinking_is_removed(self):
        for text, expected in (
            ("<thought>hmm\nok</thought>VERDICT: approve", "VERDICT: approve"),
            ("<think></think>\n\nHi", "Hi"),
            ("Use the <think> tag", "Use the <think> tag"),
        ):
            self.assertEqual(agent_utils.normalize_tool_call(AIMessage(text), []).content, expected)


if __name__ == "__main__":
    unittest.main()
