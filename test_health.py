import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from config import ModelSettings
from health import check_model_endpoint, run_startup_checks


SETTINGS = ModelSettings(
    base_url="http://localhost:1234/v1",
    api_key="secret-key",
    coding_model="coder",
    task_model="tasker",
    review_model="reviewer",
    request_timeout=2,
    max_retries=1,
)


class FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return b'{"data": []}'


class HealthCheckTests(unittest.TestCase):
    def test_reachable_endpoint_is_healthy(self):
        with patch("health.urlopen", return_value=FakeResponse()) as urlopen:
            report = check_model_endpoint(SETTINGS)

        self.assertTrue(report.ok)
        self.assertIn("reachable", report.message)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://localhost:1234/v1/models")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-key")

    def test_endpoint_http_error_does_not_expose_key(self):
        error = HTTPError("http://localhost:1234/v1/models", 503, "Unavailable", {}, BytesIO())
        with patch("health.urlopen", side_effect=error):
            report = check_model_endpoint(SETTINGS)

        self.assertFalse(report.ok)
        self.assertIn("HTTP 503", report.message)
        self.assertNotIn("secret-key", report.message)

    def test_wrong_keys_are_recognised(self):
        for code, body, expected in (
            (401, b"", True),
            (400, b"Please pass a valid API key", True),
            (400, b"bad request", False),
            (500, b"API key", False),
        ):
            error = HTTPError("http://localhost:1234/v1/models", code, "Error", {}, BytesIO(body))
            with self.subTest(code=code, body=body), patch("health.urlopen", side_effect=error):
                self.assertEqual(check_model_endpoint(SETTINGS).needs_key, expected)

    def test_endpoint_connection_error_is_reported(self):
        with patch("health.urlopen", side_effect=URLError("connection refused")):
            report = check_model_endpoint(SETTINGS)

        self.assertFalse(report.ok)
        self.assertIn("unavailable", report.message)

    def test_invalid_endpoint_json_is_rejected(self):
        response = FakeResponse()
        response.read = lambda: b"not-json"
        with patch("health.urlopen", return_value=response):
            report = check_model_endpoint(SETTINGS)

        self.assertFalse(report.ok)
        self.assertIn("invalid JSON", report.message)

    def test_invalid_configuration_stops_startup(self):
        with patch("health.load_settings", side_effect=ValueError("DEX_MODEL_TIMEOUT must be greater than zero")):
            report = run_startup_checks()

        self.assertFalse(report.ok)
        self.assertIn("Invalid model configuration", report.message)


if __name__ == "__main__":
    unittest.main()
