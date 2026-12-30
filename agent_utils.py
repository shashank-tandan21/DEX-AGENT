import json
import re
import threading
from contextvars import ContextVar
from typing import Any, Callable, Iterable

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage

# Caps the steps inside one agent run; each tool call uses two steps.
MAX_AGENT_STEPS = 50

# The terminal app replaces this to show what the agents are doing.
show_progress: Callable[[str], None] = lambda message: None

# The terminal app replaces this to ask the user. Without a user, the answer is no.
ask_permission: Callable[[str], bool] = lambda question: False
# The terminal app replaces this to show the finished changes and ask before they are kept.
# A warning means that the reviewers have doubts: without a user, the answer is then no.
approve_changes: Callable[..., bool] = lambda changes, warning="": not warning
_permission_lock = threading.Lock()  # Agents can run in parallel; ask one question at a time.

# The team member that is working right now: anything with a name and a stopped flag.
current_member: ContextVar[Any] = ContextVar("current_member", default=None)


def allowed_by_user(question: str) -> bool:
    with _permission_lock:
        return ask_permission(question)


TOOL_LABELS = {
    "read_file": "Reading",
    "write_file": "Writing",
    "edit_file": "Editing",
    "file_delete": "Deleting",
    "copy_file": "Copying",
    "move_file": "Moving",
    "list_directory": "Looking in",
    "file_search": "Searching for",
    "safe_shell_cmd": "Running check:",
    "duckduckgo_search": "Searching the web for",
    "recall_memory": "Remembering",
    "read_skill": "Using the skill",
}


class _ProgressHandler(BaseCallbackHandler):
    def on_tool_start(self, serialized, input_str, *, inputs=None, **kwargs) -> None:
        name = (serialized or {}).get("name", "")
        if name in TOOL_LABELS:
            values = inputs or {}
            details = [
                str(values[key])
                for key in ("file_path", "source_path", "destination_path", "pattern", "command", "query", "name")
                if values.get(key)
            ]
            target = " to ".join(details) or str(values.get("dir_path") or "the project folder")
            target = "the project folder" if target == "." else " ".join(target.split())[:100]
            show_progress(f"  {TOOL_LABELS[name]} {target}")


AGENT_RUN_CONFIG = {"recursion_limit": MAX_AGENT_STEPS, "callbacks": [_ProgressHandler()]}


def normalize_tool_call(response: AIMessage, available_tools: Iterable[Any]) -> AIMessage:
    """Remove leaked thinking and convert JSON tool requests into native LangChain tool calls."""
    if isinstance(response.content, str):
        content = re.sub(
            r"^\s*<(think|thinking|thought)>.*?</\1>\s*", "", response.content, flags=re.DOTALL | re.IGNORECASE
        )
        if content != response.content:
            response = response.model_copy(update={"content": content})
    if response.tool_calls or not response.content:
        return response

    content = response.content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL).strip()

    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return response

    if not isinstance(payload, dict) or not isinstance(payload.get("name"), str):
        return response

    tool_names = {tool.name for tool in available_tools}
    if payload["name"] not in tool_names:
        return response

    arguments = payload.get("arguments", {})
    if not isinstance(arguments, dict):
        return response

    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": payload["name"],
                "args": arguments,
                "id": "local-model-tool-call",
                "type": "tool_call",
            }
        ],
    )
