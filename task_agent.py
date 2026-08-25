from typing import Annotated, List, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from agent_utils import normalize_tool_call
from tool import coding_tools


class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]


def build_task_agent():
    llm = ChatOpenAI(
        base_url="http://127.0.0.1:1234/v1",
        api_key="lm_studio",
        model="google/gemma-4-e2b",
    ).bind_tools(coding_tools)

    tool_node = ToolNode(coding_tools)

    def general_agent(state: AgentState) -> AgentState:
        response = llm.invoke(state["messages"])
        return {"messages": [normalize_tool_call(response, coding_tools)]}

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
            "You are an execution agent working inside the project folder. "
            "For any request to create, write, update, modify, edit, or delete a file, "
            "you MUST use the appropriate file tool. Do not merely print code or claim that "
            "a file was changed. Read relevant files first, perform the requested action, "
            "then return STATUS, FILES, and SUMMARY only."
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
        }
    )


if __name__ == "__main__":
    while True:
        user_input = input("Enter task: ")
        if user_input.strip().lower() in {"exit", "quit", "stop"}:
            break
        result = run_task_agent(user_input)
        print(result["messages"][-1].content)

