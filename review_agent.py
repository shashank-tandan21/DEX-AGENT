from typing import Annotated, List, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from agent_utils import AGENT_RUN_CONFIG, normalize_tool_call
from config import load_settings
from review_prompt import system_prompt
from tool import review_tools


class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]


def build_review_agent():
    settings = load_settings()
    llm = ChatOpenAI(
        base_url=settings.base_url,
        api_key=settings.api_key,
        model=settings.review_model,
        timeout=settings.request_timeout,
        max_retries=settings.max_retries,
    ).bind_tools(review_tools)

    tool_node = ToolNode(review_tools, handle_tool_errors=True)

    def brain(state: AgentState) -> AgentState:
        response = llm.invoke(state["messages"])
        return {"messages": [normalize_tool_call(response, review_tools)]}

    graph = StateGraph(AgentState)
    graph.add_node("agent", brain)
    graph.add_node("tools", tool_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()


review_agent = build_review_agent()


def run_review_agent(review_input: str):
    return review_agent.invoke(
        {"messages": [system_prompt, HumanMessage(content=review_input)]},
        config=AGENT_RUN_CONFIG,
    )


if __name__ == "__main__":
    while True:
        user_input = input("Enter review task: ")
        if user_input.strip().lower() in {"exit", "quit", "stop"}:
            break
        result = run_review_agent(user_input)
        print(result["messages"][-1].content)
