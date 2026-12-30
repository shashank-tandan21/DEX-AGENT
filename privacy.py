"""Keeps secrets on this computer: every text sent to a model passes through hide_secrets()."""
import os
import re
import threading
from typing import Any
from urllib.parse import urlsplit

from langchain_core.messages import BaseMessage

# LangChain uploads whole conversations to LangSmith when a user has these set for another project.
for _name in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2"):
    os.environ[_name] = "false"

SECRET_PATTERNS = [
    re.compile(pattern)
    for pattern in (
        r"(?s)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        r"\b(?:sk|rk|pk|gsk|hf|freellmapi|glpat|npm|dop_v1)[-_][A-Za-z0-9_-]{16,}",
        r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bxox[abeoprs]-[\w-]{10,}",
        r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bAIza[\w-]{30,}",
        r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*",
        r"(?<=://)[^\s/:@'\"]*:(?P<value>[^\s/@'\"{}$<>]{3,})(?=@)",
        r"(?i)[\w-]*(?:api_?-?key|secret|token|passw(?:or)?d|credential)[\w-]*[\"']?\s*(?::\s*\w+\s*)?[:=]\s*"
        r"(?P<quote>[\"'`])(?P<value>[^\s\"'`{}$<>]{8,})(?P=quote)",
    )
]
PLACEHOLDER = re.compile(r"HIDDEN_SECRET_\d+")

_placeholders: dict[str, str] = {}  # secret -> placeholder; kept in memory only.
_lock = threading.Lock()


def _placeholder(secret: str) -> str:
    with _lock:
        return _placeholders.setdefault(secret, f"HIDDEN_SECRET_{len(_placeholders) + 1}")


def _hide_match(match: re.Match) -> str:
    text = match.group()
    secret = match.groupdict().get("value") or text
    if PLACEHOLDER.search(secret):
        return text
    start = match.start("value") - match.start() if "value" in match.groupdict() else 0
    return text[:start] + _placeholder(secret) + text[start + len(secret):]


def hide_secrets(text: str, api_key: str = "") -> str:
    """Replace keys and passwords with stable names such as HIDDEN_SECRET_1."""
    if len(api_key) >= 12:
        text = text.replace(api_key, _placeholder(api_key)) if api_key in text else text
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(_hide_match, text)
    return text


def restore_secrets(text: str) -> str:
    """Put the real values back when an agent writes a file."""
    secrets = {placeholder: secret for secret, placeholder in _placeholders.items()}
    unknown = [name for name in PLACEHOLDER.findall(text) if name not in secrets]
    if unknown:
        raise ValueError(f"{unknown[0]} does not exist. Keep HIDDEN_SECRET names exactly as you read them.")
    return PLACEHOLDER.sub(lambda match: secrets[match.group()], text)


def hidden_count() -> int:
    return len(_placeholders)


def hide_in_messages(messages: Any, api_key: str) -> Any:
    if isinstance(messages, str):
        return hide_secrets(messages, api_key)
    safe: list[BaseMessage] = []
    for message in messages:
        content = message.content
        if isinstance(content, str):
            clean: Any = hide_secrets(content, api_key)
        else:
            clean = [
                {**part, "text": hide_secrets(part["text"], api_key)} if isinstance(part, dict) and "text" in part
                else hide_secrets(part, api_key) if isinstance(part, str) else part
                for part in content
            ]
        safe.append(message if clean == content else message.model_copy(update={"content": clean}))
    return safe


def where_data_goes(base_url: str, local: bool) -> str:
    host = urlsplit(base_url).hostname
    if local:
        return f"your own model server ({host}); your code stays on your computer or network"
    return f"{host}, an online service: it receives your requests and the files the agents read"
