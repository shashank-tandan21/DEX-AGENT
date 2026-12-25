from datetime import datetime
from langchain.tools import tool
from pathlib import Path
import shlex
import subprocess
import sys

from langchain_community.tools import DuckDuckGoSearchRun
from langchain_community.agent_toolkits import FileManagementToolkit

PROJECT_ROOT = Path(__file__).resolve().parent

@tool
def validator_tool(path: str) -> str:
    """Validate that a path stays inside the current project folder."""
    candidate = Path(path)
    full_path = candidate if candidate.is_absolute() else (PROJECT_ROOT / candidate)
    full_path = full_path.resolve()
    if not full_path.is_relative_to(PROJECT_ROOT):
        raise PermissionError("outside project folder")
    return str(full_path)


ALLOWED_COMMANDS = {
    "dir",
    "ls",
    "pwd",
    "echo",
    "type",
    "cat",
    "python",
}

READ_ONLY_COMMANDS = {"dir", "ls", "pwd", "type", "cat"}
SAFE_OUTPUT_COMMANDS = {"echo"}
PYTHON_CHECK_COMMANDS = {"-m py_compile", "-m pytest"}


def _is_project_path(value: str) -> bool:
    candidate = Path(value)
    full_path = candidate if candidate.is_absolute() else (PROJECT_ROOT / candidate)
    try:
        return full_path.resolve().is_relative_to(PROJECT_ROOT)
    except OSError:
        return False


def _is_allowed_command(parts: list[str]) -> bool:
    executable = Path(parts[0]).name.lower()
    if executable not in ALLOWED_COMMANDS:
        return False
    if executable in SAFE_OUTPUT_COMMANDS:
        return True
    if executable in READ_ONLY_COMMANDS:
        return all(_is_project_path(part) for part in parts[1:] if not part.startswith("-"))
    if executable == "python":
        if len(parts) < 3 or parts[1] != "-m":
            return False
        module_command = " ".join(parts[1:3])
        return module_command in PYTHON_CHECK_COMMANDS and all(
            _is_project_path(part) for part in parts[3:] if not part.startswith("-")
        )
    return False


@tool
def get_current_time() -> str:
    """Returns the current date and time in a human-readable format."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z")

@tool
def safe_shell_cmd(command: str) -> str:
    """Execute only approved read-only and Python validation commands."""
    command = command.strip()

    try:
        parts = shlex.split(command)
    except Exception:
        return "Invalid command."

    if not parts:
        return "Empty command."

    if not _is_allowed_command(parts):
        return "Command is not approved. Only project-scoped read commands and Python validation commands are allowed."

    if Path(parts[0]).name.lower() == "python":
        parts[0] = sys.executable

    try:
        result = subprocess.run(
            parts,
            capture_output=True,
            text=True,
            shell=False,
            timeout=30,
            cwd=PROJECT_ROOT,
        )
    except subprocess.TimeoutExpired:
        return "Command timed out after 30 seconds."
    except OSError as error:
        return f"Command is not available here ({error}). Use list_directory or read_file instead."

    output = result.stdout if result.stdout else result.stderr
    return f"Exit code: {result.returncode}\n{output}".strip()


search_tools = DuckDuckGoSearchRun()
toolkit = FileManagementToolkit(root_dir=str(PROJECT_ROOT))

tools = [
    *toolkit.get_tools(),
    get_current_time,
    safe_shell_cmd,
    search_tools,
    validator_tool,
]

tools_by_name = {tool.name: tool for tool in tools}

coding_tool_names = [
    "read_file",
    "write_file",
    "list_directory",
    "file_search",
    "move_file",
    "copy_file",
    "file_delete",
    "get_current_time",
    "safe_shell_cmd",
    "duckduckgo_search",
    "validator_tool",
]

review_tool_names = [
    "read_file",
    "list_directory",
    "file_search",
    "get_current_time",
    "validator_tool",
]

coding_tools = [tools_by_name[name] for name in coding_tool_names if name in tools_by_name]
review_tools = [tools_by_name[name] for name in review_tool_names if name in tools_by_name]
task_tools = review_tools

