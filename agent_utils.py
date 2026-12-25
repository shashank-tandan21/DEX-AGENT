import json
import re
from typing import Any, Iterable

from langchain_core.messages import AIMessage

# Caps the steps inside one agent run; each tool call uses two steps.
AGENT_RUN_CONFIG = {"recursion_limit": 50}


def normalize_tool_call(response: AIMessage, available_tools: Iterable[Any]) -> AIMessage:
    """Convert local-model JSON tool requests into native LangChain tool calls."""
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
