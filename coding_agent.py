from langchain_core.messages import BaseMessage

from agent import run_agent
from prompt import system_prompt


def run_coding_agent(user_input: str, system_message: BaseMessage | None = None):
    return run_agent("coder", system_message or system_prompt, user_input)
