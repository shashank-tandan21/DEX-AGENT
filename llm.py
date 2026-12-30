"""Calls the chosen model. In auto mode it picks one, and moves on when a model fails."""
import ipaddress
import re
import threading
import time
from dataclasses import replace
from functools import lru_cache
from typing import Any, Sequence
from urllib.parse import urlsplit

import openai
from langchain_core.messages import AIMessage, BaseMessage
from langchain_openai import ChatOpenAI

import agent_utils
import dashboard
import hardware
from config import ModelSettings, auto_model, save_auto_model
from health import list_models
from privacy import hide_in_messages
from tool import get_current_time

AUTO = "dex:auto"
MAX_SWITCHES = 8
ONLINE_WAIT_SECONDS = 45  # Auto mode moves on when an online model stays silent this long.
BUSY_SECONDS = 60
LIMIT_SECONDS = 300
NEVER = float("inf")

NOT_CHAT_WORDS = {
    "embed", "embedding", "embeddings", "whisper", "tts", "dall", "moderation", "transcribe", "image", "guard",
    "audio", "live", "realtime", "video", "robotics", "rerank", "ocr", "translate", "speech", "banana",
}
CHEAP_WORDS = {"flash", "mini", "small", "lite", "instant", "haiku", "nano"}
COSTLY_WORDS = {"pro", "opus", "ultra", "large", "max", "o1", "o3"}
UNSTABLE_WORDS = {"preview", "exp", "experimental", "beta", "customtools", "computer"}


class ModelError(RuntimeError):
    """The model could not answer. The message is written for the user."""


class ChatModel(ChatOpenAI):
    """Keeps the extra data that Gemini attaches to tool calls and requires back."""

    def _create_chat_result(self, response, generation_info=None):
        result = super()._create_chat_result(response, generation_info)
        data = response if isinstance(response, dict) else response.model_dump()
        for generation, choice in zip(result.generations, data.get("choices") or []):
            calls = choice["message"].get("tool_calls") or []
            extras = {call["id"]: call["extra_content"] for call in calls if call.get("extra_content")}
            if extras:
                generation.message.additional_kwargs["tool_extras"] = extras
        return result

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        extras: dict[str, Any] = {}
        for message in self._convert_input(input_).to_messages():
            extras.update(message.additional_kwargs.get("tool_extras", {}))
        gemini = "generativelanguage.googleapis.com" in str(self.openai_api_base)
        for message in payload.get("messages", []):
            for call in message.get("tool_calls") or []:
                if call.get("id") in extras:
                    call["extra_content"] = extras[call["id"]]
                elif gemini:  # The call came from another model; this is Google's documented placeholder.
                    call["extra_content"] = {"google": {"thought_signature": "skip_thought_signature_validator"}}
        return payload


@lru_cache(maxsize=16)
def _client(settings: ModelSettings, model: str, retries: int) -> ChatModel:
    return ChatModel(
        base_url=settings.base_url,
        api_key=settings.api_key,
        model=model,
        timeout=settings.request_timeout,
        max_retries=retries,
    )


def _ask(settings: ModelSettings, model: str, tools: Sequence[Any], messages: Any, retries: int) -> AIMessage:
    messages = hide_in_messages(messages, settings.api_key)  # The only way out to a model.
    client = _client(settings, model, retries)
    reply = (client.bind_tools(tools) if tools else client).invoke(messages)
    dashboard.add_tokens((reply.usage_metadata or {}).get("total_tokens", 0))
    return agent_utils.normalize_tool_call(reply, tools)


def can_use_tools(settings: ModelSettings, model: str) -> bool:
    question = "What time is it? Call the get_current_time tool to find out."
    return bool(_ask(settings, model, [get_current_time], question, 0).tool_calls)


def _is_too_long(error: Exception) -> bool:
    return isinstance(error, openai.BadRequestError) and bool(
        re.search(r"context (length|window|size)|too long|too many tokens|maximum.*tokens", str(error), re.IGNORECASE)
    )


def explain(error: Exception, model: str) -> str:
    if isinstance(error, openai.AuthenticationError):
        return "The server did not accept the API key."
    if isinstance(error, openai.APITimeoutError):
        return f"{model} took too long to answer."
    if isinstance(error, openai.APIConnectionError):
        return "The model server could not be reached. Check that it is running, or your internet connection."
    if isinstance(error, openai.RateLimitError):
        return f"{model} has reached its usage limit."
    if isinstance(error, openai.InternalServerError):
        return f"{model} is busy or unavailable right now."
    if isinstance(error, openai.NotFoundError):
        return f"{model} is not available on this server."
    if _is_too_long(error):
        return f"The task is too big for {model}. Try a smaller request, or a model with a larger context."
    return f"{model} could not answer: {str(error)[:200]}"


def _affects_every_model(error: Exception) -> bool:
    if isinstance(error, openai.APITimeoutError):
        return False
    return isinstance(error, (openai.AuthenticationError, openai.APIConnectionError)) or _is_too_long(error)


def is_local(base_url: str) -> bool:
    host = urlsplit(base_url).hostname or ""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return "." not in host or host.endswith((".local", ".internal", ".localhost"))


def _words(name: str) -> set[str]:
    return set(re.split(r"[^a-z0-9]+", name.lower()))


def chat_models(names: Sequence[str]) -> list[str]:
    """Drop models that cannot chat, and put free ones first."""
    usable = [name for name in names if not _words(name) & NOT_CHAT_WORDS]
    return sorted(usable, key=lambda name: not name.endswith(":free"))


def rank_models(names: Sequence[str]) -> list[str]:
    """Best first for auto mode. It avoids costly models, so it cannot surprise the user with a bill."""
    usable = chat_models(names)
    free = [name for name in usable if name.endswith(":free")]

    def score(name: str) -> int:
        words = _words(name)
        return (
            -100 * (name == "auto")
            - 20 * bool(words & {"coder", "code"})
            - 10 * bool(words & CHEAP_WORDS)
            - 5 * ("latest" in words)
            + 8 * bool(words & UNSTABLE_WORDS)
            + 30 * bool(words & COSTLY_WORDS)
        )

    return sorted(free or usable, key=score)


class AutoPicker:
    """Remembers which models work on one server."""

    def __init__(self, settings: ModelSettings) -> None:
        self.server = (settings.base_url, settings.api_key)
        report, names = list_models(settings.base_url, settings.api_key)
        if not report.ok:
            raise ModelError(report.message)
        # On this computer, models that fit the graphics card come first.
        self.models = sorted(rank_models(names), key=lambda name: bool(hardware.model_warning(name, settings.base_url)))
        self.resting: dict[str, float] = {}
        saved = auto_model(settings.base_url)
        self.current = saved if saved in self.models else ""
        self.verified = {self.current} if self.current else set()

    def next_model(self) -> str:
        now = time.monotonic()
        order = [self.current, *self.models] if self.current else self.models
        return next((name for name in order if self.resting.get(name, 0) <= now), "")

    def rest(self, name: str, seconds: float) -> None:
        self.resting[name] = time.monotonic() + seconds


_picker: AutoPicker | None = None
_picker_lock = threading.Lock()  # Team members can start at the same time.


def _get_picker(settings: ModelSettings) -> AutoPicker:
    global _picker
    with _picker_lock:
        if _picker is None or _picker.server != (settings.base_url, settings.api_key):
            _picker = AutoPicker(settings)
        return _picker


def current_auto_model() -> str:
    return _picker.current if _picker else ""


def try_all_again() -> None:
    """Forget which models were busy, when the user asks to try again."""
    if _picker:
        _picker.resting = {name: until for name, until in _picker.resting.items() if until == NEVER}


def _call_auto(settings: ModelSettings, tools: Sequence[Any], messages: Any) -> AIMessage:
    picker = _get_picker(settings)
    if not is_local(settings.base_url):  # A local model may need minutes to load.
        settings = replace(settings, request_timeout=min(settings.request_timeout, ONLINE_WAIT_SECONDS))
    problem = "the server lists no usable models."
    for _ in range(MAX_SWITCHES):
        name = picker.next_model()
        if not name:
            break
        try:
            if name not in picker.verified and not can_use_tools(settings, name):
                problem = f"{name} cannot use tools."
                picker.rest(name, NEVER)
                agent_utils.show_progress(f"  {problem} Trying another model...")
                continue
            picker.verified.add(name)
            reply = _ask(settings, name, tools, messages, 0)
        except Exception as error:
            problem = explain(error, name)
            if _affects_every_model(error):
                raise ModelError(problem) from error
            temporary = isinstance(error, (openai.InternalServerError, openai.APITimeoutError))
            limited = isinstance(error, openai.RateLimitError)
            picker.rest(name, BUSY_SECONDS if temporary else LIMIT_SECONDS if limited else NEVER)
            agent_utils.show_progress(f"  {problem} Trying another model...")
            continue
        if picker.current != name:
            picker.current = name
            try:
                save_auto_model(settings.base_url, name)
            except OSError:
                pass  # Only a hint for the next start.
            agent_utils.show_progress(f"  Using {name}")
        return reply
    raise ModelError(f"No model is available right now. Last problem: {problem}")


def call_model(settings: ModelSettings, model: str, tools: Sequence[Any], messages: Sequence[BaseMessage]) -> AIMessage:
    member = agent_utils.current_member.get()
    if member and member.stopped:
        raise ModelError("The team was stopped.")
    if model == AUTO:
        return _call_auto(settings, tools, messages)
    try:
        return _ask(settings, model, tools, messages, settings.max_retries)
    except Exception as error:
        raise ModelError(explain(error, model)) from error


def check_model(settings: ModelSettings) -> str:
    """Return a problem, or an empty string when the chosen model works and can use tools."""
    model = settings.coding_model
    try:
        if model == AUTO:
            _call_auto(settings, [get_current_time], "Say hello.")
        elif not can_use_tools(settings, model):
            return "This model did not use a tool when asked, so it probably cannot create or edit files."
    except Exception as error:
        return str(error) if isinstance(error, ModelError) else explain(error, model)
    return ""
