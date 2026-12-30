import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

CONFIG_FILE = Path.home() / ".dex-agent" / "config.json"
MODEL_VARIABLES = ("DEX_CODING_MODEL", "DEX_TASK_MODEL", "DEX_REVIEW_MODEL")
# A model on the user's own computer can need minutes to load and answer.
SAVED_MODEL_DEFAULTS = {"DEX_MODEL_TIMEOUT": "300", "DEX_MODEL_MAX_RETRIES": "3"}


@dataclass(frozen=True)
class ModelSettings:
    base_url: str
    api_key: str
    coding_model: str
    task_model: str
    review_model: str
    request_timeout: float
    max_retries: int


def read_config() -> Dict[str, Any]:
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


_write_lock = threading.Lock()


def _write_config(data: Dict[str, Any]) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = CONFIG_FILE.with_suffix(".tmp")
    with _write_lock:
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        temporary.replace(CONFIG_FILE)


def save_model(base_url: str, api_key: str, model: str, ask_key: bool = False) -> None:
    saved = {"DEX_MODEL_BASE_URL": base_url, **dict.fromkeys(MODEL_VARIABLES, model)}
    if api_key:
        saved["DEX_MODEL_API_KEY"] = api_key
    else:
        saved["ask_key"] = ask_key
    _write_config({**read_config(), "model": saved})


def use_model(base_url: str, api_key: str, model: str = "") -> None:
    """Use a model for the rest of this run, ahead of any earlier setting."""
    os.environ.update(DEX_MODEL_BASE_URL=base_url, DEX_MODEL_API_KEY=api_key)
    if model:
        os.environ.update(dict.fromkeys(MODEL_VARIABLES, model))


def must_ask_key() -> bool:
    """True when the user chose not to save the key of the saved model."""
    in_use = os.getenv("DEX_MODEL_BASE_URL") or os.getenv("DEX_MODEL_API_KEY")
    return not in_use and bool(read_config().get("model", {}).get("ask_key"))


def change_model_name(model: str) -> None:
    """Switch model but keep the server and key."""
    base_url = load_settings().base_url
    os.environ.update(dict.fromkeys(MODEL_VARIABLES, model))
    data = read_config()
    if data.get("model", {}).get("DEX_MODEL_BASE_URL") == base_url:
        _write_config({**data, "model": {**data["model"], **dict.fromkeys(MODEL_VARIABLES, model)}})


def auto_model(base_url: str) -> str:
    """The model that last worked in auto mode on this server."""
    return read_config().get("auto", {}).get(base_url, "")


def save_auto_model(base_url: str, model: str) -> None:
    data = read_config()
    _write_config({**data, "auto": {**data.get("auto", {}), base_url: model}})


def has_model_settings() -> bool:
    return bool(read_config().get("model")) or any(
        os.getenv(name) for name in ("DEX_MODEL_BASE_URL", *MODEL_VARIABLES)
    )


def project_notes(folder: Path) -> str | None:
    """What the user said about a project; None when they were never asked."""
    return read_config().get("projects", {}).get(str(folder))


def save_project_notes(folder: Path, notes: str) -> None:
    data = read_config()
    _write_config({**data, "projects": {**data.get("projects", {}), str(folder): notes}})


def project_team(folder: Path) -> Dict[str, int] | None:
    """The team for a project: empty means the normal setup, None that the user was never asked."""
    return read_config().get("teams", {}).get(str(folder))


def save_project_team(folder: Path, team: Dict[str, int]) -> None:
    data = read_config()
    _write_config({**data, "teams": {**data.get("teams", {}), str(folder): team}})


def project_memory(folder: Path) -> Dict[str, Any]:
    """Memory choices for a project: "off", and "share" with the name other people see."""
    return read_config().get("memory", {}).get(str(folder), {})


def save_project_memory(folder: Path, **options: Any) -> None:
    data = read_config()
    saved = {**project_memory(folder), **options}
    _write_config({**data, "memory": {**data.get("memory", {}), str(folder): saved}})


def _value(name: str, default: str) -> str:
    """Environment variables win over the saved setup, which wins over the defaults."""
    saved = read_config().get("model", {})
    if saved:
        default = SAVED_MODEL_DEFAULTS.get(name, default)
    return str(os.getenv(name) if name in os.environ else saved.get(name, default)).strip()


def _required(name: str, default: str) -> str:
    value = _value(name, default)
    if not value:
        raise ValueError(f"{name} must not be empty")
    return value


def _positive_float(name: str, default: str) -> float:
    value = _value(name, default)
    try:
        parsed = float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a number") from error
    if parsed <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return parsed


def _non_negative_int(name: str, default: str) -> int:
    value = _value(name, default)
    try:
        parsed = int(value)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if parsed < 0:
        raise ValueError(f"{name} must not be negative")
    return parsed


def load_settings() -> ModelSettings:
    return ModelSettings(
        base_url=_required("DEX_MODEL_BASE_URL", "http://127.0.0.1:1234/v1"),
        api_key=_required("DEX_MODEL_API_KEY", "lm_studio"),
        coding_model=_required("DEX_CODING_MODEL", "google/gemma-4-e2b"),
        task_model=_required("DEX_TASK_MODEL", "google/gemma-4-e2b"),
        review_model=_required("DEX_REVIEW_MODEL", "google/gemma-3-4b"),
        request_timeout=_positive_float("DEX_MODEL_TIMEOUT", "60"),
        max_retries=_non_negative_int("DEX_MODEL_MAX_RETRIES", "1"),
    )
