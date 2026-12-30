from agent import run_agent
from review_prompt import system_prompt


def run_review_agent(review_input: str):
    return run_agent("reviewer", system_prompt, review_input)
