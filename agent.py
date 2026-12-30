"""One tool-using agent loop, shared by every role."""
from functools import lru_cache
from typing import Annotated, List, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from agent_utils import AGENT_RUN_CONFIG
from config import ModelSettings, load_settings
from llm import call_model
from memory import brief
import skills
from tool import coding_tools, review_tools, task_tools, test_tools

# role: (which model setting it uses, its tools). Only the coder can change files.
ROLES = {
    "coder": ("coding_model", coding_tools),
    "reviewer": ("review_model", review_tools),
    "tester": ("review_model", test_tools),
    "assistant": ("task_model", task_tools),
    "router": ("task_model", []),  # Decides whether a request needs changes.
}


class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]


@lru_cache(maxsize=8)
def build_agent(settings: ModelSettings, role: str, has_skills: bool = False):
    model_name, tools = ROLES[role]
    if not has_skills:  # Every tool costs tokens in every call.
        tools = [tool for tool in tools if tool.name != "read_skill"]

    def think(state: AgentState) -> AgentState:
        return {"messages": [call_model(settings, getattr(settings, model_name), tools, state["messages"])]}

    graph = StateGraph(AgentState)
    graph.add_node("agent", think)
    graph.add_edge(START, "agent")
    if not tools:
        graph.add_edge("agent", END)
        return graph.compile()
    graph.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()


def run_agent(role: str, system_message: BaseMessage, text: str, reviewing: bool = False):
    """Every agent starts here, so every agent knows what was done before."""
    # Rebuilt only when the settings change, so a model chosen in the terminal applies at once.
    has_skills = bool(ROLES[role][1] and skills.installed())
    task = brief(text, reviewing)
    if has_skills:
        task = skills.brief(text, task)
    return build_agent(load_settings(), role, has_skills).invoke(
        {"messages": [system_message, HumanMessage(content=task)]}, config=AGENT_RUN_CONFIG
    )
