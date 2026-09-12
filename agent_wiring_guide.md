# Agent Wiring Guide

This project uses three layers:

1. Coding Agent: writes or changes files.
2. Review Agent: checks the result and returns a verdict.
3. Supervisor: orchestrates the loop between the two.

## How the wiring works

The key idea is to keep each agent small and give it only the tools it should use.

- `tool.py` defines the shared tools and then splits them into `coding_tools` and `review_tools`.
- `coding_agent.py` builds a LangGraph agent with `coding_tools` and exposes `run_coding_agent()`.
- `review_agent.py` builds a separate LangGraph agent with `review_tools` and exposes `run_review_agent()`.
- `supervisor.py` calls the coding agent first, sends that output to the review agent, and repeats if the review says `request_changes`.

## The tool split

In `tool.py` the full tool list is built first:

```python
tools = [
    *toolkit.get_tools(),
    get_current_time,
    safe_shell_cmd,
    search_tools,
    validator_tool,
]
```

Then it creates named subsets:

```python
coding_tools = [tools_by_name[name] for name in coding_tool_names if name in tools_by_name]
review_tools = [tools_by_name[name] for name in review_tool_names if name in tools_by_name]
```

That is the most important design choice. The coding agent can edit files and run project-scoped validation commands. The review agent is more restricted and only reads files and validates paths.

## Coding agent

`coding_agent.py` does three things:

1. Creates a ChatOpenAI model.
2. Binds `coding_tools` to it.
3. Wraps it in a LangGraph so tool calls are handled automatically.

Core structure:

```python
def build_coding_agent():
    llm = ChatOpenAI(
        base_url="http://127.0.0.1:1234/v1",
        api_key="lm_studio",
        model="qwen2.5-coder-3b-instruct",
    ).bind_tools(coding_tools)

    tool_node = ToolNode(coding_tools)

    def brain(state: AgentState) -> AgentState:
        response = llm.invoke(state["messages"])
        return {"messages": [response]}

    graph = StateGraph(AgentState)
    graph.add_node("agent", brain)
    graph.add_node("tools", tool_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()
```

Why this works:

- `LLM.bind_tools(...)` lets the model request tool calls.
- `ToolNode(...)` executes those tools.
- `tools_condition` decides whether the graph should go back to tool execution or finish.

The runner function is:

```python
def run_coding_agent(user_input: str):
    return coding_agent.invoke({"messages": [system_prompt, HumanMessage(content=user_input)]})
```

## Review agent

`review_agent.py` is the same pattern, but it uses `review_tools` and a review-specific system prompt.

```python
def build_review_agent():
    llm = ChatOpenAI(
        base_url="http://127.0.0.1:1234/v1",
        api_key="lm_studio",
        model="qwen2.5-coder-3b-instruct",
    ).bind_tools(review_tools)

    tool_node = ToolNode(review_tools)

    def brain(state: AgentState) -> AgentState:
        response = llm.invoke(state["messages"])
        return {"messages": [response]}

    graph = StateGraph(AgentState)
    graph.add_node("agent", brain)
    graph.add_node("tools", tool_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()
```

The review prompt tells the model to return a structured verdict:

```text
VERDICT: approve | request_changes | needs_discussion
SUMMARY: one sentence summary of the result
ISSUES:
- issue 1
- issue 2
```

That format is important because the supervisor parses it.

## Supervisor

`supervisor.py` is not a LangGraph agent right now. It is a simple orchestration loop.

Flow:

1. Send the user request to the coding agent.
2. Take the coding output and build a review task.
3. Send that task to the review agent.
4. Read the verdict.
5. If the verdict is `approve`, stop.
6. If the verdict is `request_changes`, send the review feedback back to the coding agent.
7. Repeat until approval or the maximum round count is reached.

Important helper functions:

```python
def _extract_field(text: str, field_name: str) -> str:
    pattern = rf"(?im)^{re.escape(field_name)}\s*:\s*(.+)$"
    match = re.search(pattern, text)
    return match.group(1).strip() if match else ""
```

This reads fields like `VERDICT:` and `SUMMARY:` from the review output.

The main loop:

```python
def run_supervisor(user_input: str, max_rounds: int = MAX_REVIEW_ROUNDS) -> Dict[str, Any]:
    history: List[Dict[str, str]] = []
    coding_text = ""
    review_text = ""
    revision_task = user_input

    for round_number in range(1, max_rounds + 1):
        coding_result = run_coding_agent(revision_task)
        coding_text = _latest_message_content(coding_result)
        changed_files = _extract_files(coding_text)

        review_task = (
            "Review the implementation below and verify it matches the user request.\n\n"
            f"User request:\n{user_input}\n\n"
            f"Coding agent summary:\n{coding_text}\n\n"
            f"Touched files: {changed_files or 'not specified'}\n\n"
            "Inspect the relevant files and return the required structured verdict."
        )
        review_result = run_review_agent(review_task)
        review_text = _latest_message_content(review_result)
        verdict = _extract_verdict(review_text)
```

## Why this architecture is useful

This layout keeps responsibilities separated:

- Coding agent: action.
- Review agent: inspection.
- Supervisor: coordination.

That separation makes it easier to debug because you can test each piece independently.

## How to rebuild it yourself

If you want to make something like this again:

1. Define a shared tool file.
2. Split tools into safe subsets per agent.
3. Give each agent its own system prompt.
4. Wrap each agent in a `build_*_agent()` function.
5. Add a small `run_*_agent()` helper.
6. Add a supervisor loop that passes outputs from one agent into the next.
7. Keep the review output structured so it can be parsed.

## Practical tip

The most common bug in multi-agent setups is mixing the orchestration logic into the agent file itself. Keeping `run_coding_agent()`, `run_review_agent()`, and `run_supervisor()` separate makes the system much easier to understand and extend.
