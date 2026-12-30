import json
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from config import ModelSettings, load_settings


@dataclass(frozen=True)
class HealthReport:
    ok: bool
    message: str
    needs_key: bool = False


def list_models(base_url: str, api_key: str, timeout: float = 10) -> tuple[HealthReport, list[str]]:
    endpoint = f"{base_url.rstrip('/')}/models"
    try:
        request = Request(endpoint, headers={"Authorization": f"Bearer {api_key}", "User-Agent": "dex-agent"}, method="GET")
        with urlopen(request, timeout=timeout) as response:
            if response.status < 200 or response.status >= 300:
                return HealthReport(False, f"Model endpoint returned HTTP {response.status}."), []
            data = json.load(response)
    except HTTPError as error:
        # Gemini answers 400 instead of 401 when the key is wrong.
        needs_key = error.code in {401, 403} or (error.code == 400 and b"api key" in error.read().lower())
        return HealthReport(False, f"Model endpoint returned HTTP {error.code}.", needs_key), []
    except (URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        return HealthReport(False, f"Model endpoint is unavailable: {reason}"), []
    except ValueError:
        return HealthReport(False, "Model endpoint returned invalid JSON, or the address is not valid."), []
    entries = data.get("data") if isinstance(data, dict) else None
    names = [str(item["id"]) for item in entries or [] if isinstance(item, dict) and item.get("id")]
    return HealthReport(True, "Model endpoint is reachable."), names


def check_model_endpoint(settings: ModelSettings) -> HealthReport:
    # Listing models is quick even when answering is not, so do not wait the full model timeout.
    return list_models(settings.base_url, settings.api_key, min(settings.request_timeout, 10))[0]


def run_startup_checks() -> HealthReport:
    try:
        settings = load_settings()
    except ValueError as error:
        return HealthReport(False, f"Invalid model configuration: {error}")
    return check_model_endpoint(settings)
