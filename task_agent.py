from typing import Annotated, List, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from agent_utils import AGENT_RUN_CONFIG, normalize_tool_call
from config import load_settings
from tool import task_tools


class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]


def build_task_agent():
    settings = load_settings()
    llm = ChatOpenAI(
        base_url=settings.base_url,
        api_key=settings.api_key,
        model=settings.task_model,
        timeout=settings.request_timeout,
        max_retries=settings.max_retries,
    ).bind_tools(task_tools)

    tool_node = ToolNode(task_tools, handle_tool_errors=True)

    def general_agent(state: AgentState) -> AgentState:
        response = llm.invoke(state["messages"])
        return {"messages": [normalize_tool_call(response, task_tools)]}

    graph = StateGraph(AgentState)
    graph.add_node("general_ag", general_agent)
    graph.add_node("tools", tool_node)
    graph.add_edge(START, "general_ag")
    graph.add_conditional_edges("general_ag", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "general_ag")
    return graph.compile()


task_agent = build_task_agent()


def run_task_agent(user_input: str, system_message: BaseMessage | None = None):
    active_system_message = system_message or SystemMessage(
        content=(
            "You are a read-only task agent working inside the project folder. "
            "Answer questions and inspect project files when needed, but never create, "
            "write, update, modify, move, copy, or delete files. Requests that require "
            "file changes are handled by the coding agent through the supervisor."
        )
    )
    return task_agent.invoke(
        {
            "messages": [
                active_system_message,
                HumanMessage(
                    content=(
                        f"User request: {user_input}"
                    )
                )
            ]
        },
        config=AGENT_RUN_CONFIG,
    )


if __name__ == "__main__":
    while True:
        user_input = input("Enter task: ")
        if user_input.strip().lower() in {"exit", "quit", "stop"}:
            break
        result = run_task_agent(user_input)
        print(result["messages"][-1].content)

