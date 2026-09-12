import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSettings:
    base_url: str
    api_key: str
    coding_model: str
    task_model: str
    review_model: str
    request_timeout: float
    max_retries: int


def _required(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()
    if not value:
        raise ValueError(f"{name} must not be empty")
    return value


def _positive_float(name: str, default: str) -> float:
    value = os.getenv(name, default).strip()
    try:
        parsed = float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a number") from error
    if parsed <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return parsed


def _non_negative_int(name: str, default: str) -> int:
    value = os.getenv(name, default).strip()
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
