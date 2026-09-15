import json
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from config import ModelSettings, load_settings


@dataclass(frozen=True)
class HealthReport:
    ok: bool
    message: str


def check_model_endpoint(settings: ModelSettings) -> HealthReport:
    endpoint = f"{settings.base_url.rstrip('/')}/models"
    request = Request(
        endpoint,
        headers={"Authorization": f"Bearer {settings.api_key}"},
        method="GET",
    )
    try:
        with urlopen(request, timeout=settings.request_timeout) as response:
            if response.status < 200 or response.status >= 300:
                return HealthReport(False, f"Model endpoint returned HTTP {response.status}.")
            json.load(response)
    except HTTPError as error:
        return HealthReport(False, f"Model endpoint returned HTTP {error.code}.")
    except (URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        return HealthReport(False, f"Model endpoint is unavailable: {reason}")
    except (ValueError, json.JSONDecodeError):
        return HealthReport(False, "Model endpoint returned invalid JSON.")
    return HealthReport(True, "Model endpoint is reachable.")


def run_startup_checks() -> HealthReport:
    try:
        settings = load_settings()
    except ValueError as error:
        return HealthReport(False, f"Invalid model configuration: {error}")
    return check_model_endpoint(settings)
