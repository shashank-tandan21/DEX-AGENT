import logging
import uuid
from typing import Any


SENSITIVE_FIELDS = {"api_key", "authorization", "prompt", "user_input", "session_context"}


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def new_task_id() -> str:
    return uuid.uuid4().hex[:12]


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    safe_fields = {
        key: value
        for key, value in fields.items()
        if key.lower() not in SENSITIVE_FIELDS
    }
    details = " ".join(f"{key}={value!r}" for key, value in sorted(safe_fields.items()))
    logger.info("event=%s%s", event, f" {details}" if details else "")
