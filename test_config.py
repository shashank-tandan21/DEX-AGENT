import os
import unittest
from pathlib import Path
from unittest.mock import patch

import config
from config import load_settings


class ConfigTests(unittest.TestCase):
    def setUp(self):
        # Never read the model the developer saved on this computer.
        no_file = patch.object(config, "CONFIG_FILE", Path("missing") / "config.json")
        no_file.start()
        self.addCleanup(no_file.stop)

    def test_defaults_preserve_local_model_configuration(self):
        names = (
            "DEX_MODEL_BASE_URL",
            "DEX_MODEL_API_KEY",
            "DEX_CODING_MODEL",
            "DEX_TASK_MODEL",
            "DEX_REVIEW_MODEL",
            "DEX_MODEL_TIMEOUT",
            "DEX_MODEL_MAX_RETRIES",
        )
        with patch.dict(os.environ, {}, clear=True):
            settings = load_settings()
        self.assertEqual(settings.base_url, "http://127.0.0.1:1234/v1")
        self.assertEqual(settings.review_model, "google/gemma-3-4b")
        self.assertEqual(settings.request_timeout, 60.0)

    def test_environment_values_override_defaults(self):
        values = {
            "DEX_MODEL_BASE_URL": "http://localhost:9000/v1",
            "DEX_MODEL_API_KEY": "local-key",
            "DEX_CODING_MODEL": "coder",
            "DEX_TASK_MODEL": "tasker",
            "DEX_REVIEW_MODEL": "reviewer",
            "DEX_MODEL_TIMEOUT": "12.5",
            "DEX_MODEL_MAX_RETRIES": "3",
        }
        with patch.dict(os.environ, values, clear=False):
            settings = load_settings()
        self.assertEqual(settings.base_url, values["DEX_MODEL_BASE_URL"])
        self.assertEqual(settings.coding_model, "coder")
        self.assertEqual(settings.request_timeout, 12.5)
        self.assertEqual(settings.max_retries, 3)

    def test_invalid_timeout_is_rejected(self):
        with patch.dict(os.environ, {"DEX_MODEL_TIMEOUT": "0"}, clear=False):
            with self.assertRaisesRegex(ValueError, "greater than zero"):
                load_settings()


if __name__ == "__main__":
    unittest.main()