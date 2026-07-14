# from langchain.tools import tools ## custom tool (we have to use this)
# Removed circular import of model from agent to avoid circular dependency
from datetime import datetime 
from langchain.tools import tool
import subprocess ,shlex
from langchain_community.tools import DuckDuckGoSearchRun
from langchain_community.agent_toolkits import FileManagementToolkit
from langchain_experimental.tools.python.tool import PythonREPLTool
from langchain_community.tools import ShellTool
from pathlib import Path 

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
    "python",
    "pip",
    "git",
    "dir",      # Windows
    "ls",       # Linux/macOS
    "pwd",
    "echo",
    "type",     # Windows
    "cat",      # Linux/macOS
}

# Dangerous commands or patterns
BLOCKED_PATTERNS = [
    "rm",
    "del",
    "rmdir",
    "format",
    "shutdown",
    "reboot",
    "taskkill",
    "mkfs",
    "diskpart",
    "curl",
    "wget",
    "powershell",
    "cmd /c",
]
@tool
def get_current_time() -> str:
    """Returns the current date and time in a human-readable format."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z")

@tool
def safe_shell_cmd(command:str)-> str:
    """Execute only approved shell commands."""
    command = command.strip().lower()

    # Block dangerous patterns
    for pattern in BLOCKED_PATTERNS:
        if pattern in command:
            return f"Blocked: '{pattern}' is not allowed."

    # Parse command
    try:
        parts = shlex.split(command)
    except Exception:
        return "Invalid command."

    if not parts:
        return "Empty command."

    executable = parts[0]

    # Allow only approved commands
    if executable not in ALLOWED_COMMANDS:
        return f"'{executable}' is not an approved command."

    result = subprocess.run(
        parts,
        capture_output=True,
        text=True,
        shell=False
    )

    return result.stdout if result.stdout else result.stderr


search_tools = DuckDuckGoSearchRun()
python_Tools =PythonREPLTool()
toolkit = FileManagementToolkit(root_dir=str(PROJECT_ROOT))
# shell_tools = ShellTool() this use can should be used carefully Precaution using this before study about this 

tools = [
    *toolkit.get_tools(),
    get_current_time,
    safe_shell_cmd,
    search_tools,
    python_Tools,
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
    "Python_REPL",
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
supervisor_tools = []

