from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
import os
import re
import shlex
import subprocess
from contextlib import nullcontext
from typing import Any, Callable

from langchain_core.tools import BaseTool, tool
from pydantic import Field, create_model

import agent_utils
import files
import memory
import skills
from privacy import hide_secrets, restore_secrets
from undo import ChangeJournal

APP_DIR = Path(__file__).resolve().parent
# The folder the agents work in. Change it only through set_project_root().
PROJECT_ROOT = APP_DIR
# Set by the supervisor while a task runs, so its file changes can be undone.
journal: ChangeJournal | None = None
IGNORED_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules", memory.SHARED_FOLDER}

SECRET_DIRS = {".git", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", ".dex-agent", memory.SHARED_FOLDER}
SECRET_FILES = (
    ".env", ".env.*", "*.env", ".envrc", "*.pem", "*.key", "*.pfx", "*.p12", "*.jks", "*.keystore",
    "*.kdbx", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".npmrc", ".pypirc", ".netrc", "_netrc",
    ".git-credentials", ".htpasswd", "credentials", "credentials.json", "secrets.json", "secrets.y*ml",
    "secrets.toml", "service-account*.json", "service_account*.json", "*.tfvars", "*.tfstate",
)
SAFE_ENV_TEMPLATES = (".env.example", ".env.sample", ".env.template")
SECRET_VARIABLES = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.IGNORECASE)
SECRET_MESSAGE = "is blocked because it may hold secrets. Do not try another way; ask the user if you need it."


def is_secret_path(path: str | Path) -> bool:
    # Windows ignores trailing dots and spaces, and "name:stream" opens the same file.
    names = [part.split(":")[0].rstrip(". ").lower() for part in Path(path).parts]
    if any(name in SECRET_DIRS for name in names):
        return True
    name = names[-1] if names else ""
    return name not in SAFE_ENV_TEMPLATES and any(fnmatch(name, pattern) for pattern in SECRET_FILES)


def _is_secret_argument(value: str) -> bool:
    """Check the path as written and after following links, but only below the project folder."""
    candidate = Path(value)
    full_path = candidate if candidate.is_absolute() else PROJECT_ROOT / candidate
    resolved = full_path.resolve()
    if resolved.is_relative_to(PROJECT_ROOT):
        resolved = resolved.relative_to(PROJECT_ROOT)
    return is_secret_path(candidate.name) or is_secret_path(resolved)


def _has_secrets(root: Path) -> bool:
    for folder, subfolders, names in os.walk(root):
        subfolders[:] = [name for name in subfolders if name not in IGNORED_DIRS]
        if any(is_secret_path(name) for name in [*subfolders, *names]):
            return True
    return False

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
    executable = parts[0].lower()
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


def _blocked_reason(parts: list[str]) -> str:
    # The Windows versions of ls, cat and echo expand wildcards and @files by themselves.
    if any(re.search(r"[*?\[\]{}@~'\"]", part) for part in parts[1:]):
        return "Wildcards, quotes, @ and ~ are not allowed in command arguments."
    if parts[0] != "echo":
        for part in parts[1:]:
            if not part.startswith("-") and _is_secret_argument(part):
                return f"{part} {SECRET_MESSAGE}"
    if parts[1:3] == ["-m", "pytest"] and _has_secrets(PROJECT_ROOT):
        return "pytest is blocked because this project has secret files that test code could read."
    return ""


@tool
def get_current_time() -> str:
    """Returns the current date and time in a human-readable format."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z")

@tool
def safe_shell_cmd(command: str) -> str:
    """Run one approved check inside the project; it cannot run programs or scripts.

    Allowed: "python -m py_compile <file>", "python -m pytest <file>", ls, dir, pwd, cat, type, echo.
    """
    command = command.strip()

    try:
        parts = shlex.split(command)
    except Exception:
        return "Invalid command."

    if not parts:
        return "Empty command."

    if parts[0].lower() == "python3":
        parts[0] = "python"

    if not _is_allowed_command(parts):
        return "Command is not approved. Programs cannot be run here. Allowed: 'python -m py_compile <file>', 'python -m pytest <file>', ls, dir, pwd, cat, type, echo."

    parts[0] = parts[0].lower()
    # Windows looks for programs in the current folder first, so a cat.exe in the project would run instead.
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    blocked = _blocked_reason(parts)
    if blocked:
        return blocked
    if parts[1:3] == ["-m", "pytest"] and not agent_utils.allowed_by_user(
        f"An agent wants to run: {command}\n"
        "Test code can do anything on this computer, including using the internet and reading your files."
    ):
        return "The user did not allow running tests. Continue without it and say so in SUMMARY."

    if parts[1:3] == ["-m", "py_compile"]:
        parts.insert(1, "-I")  # Otherwise a py_compile.py in the project would run instead of Python's own.

    try:
        result = subprocess.run(
            parts,
            capture_output=True,
            text=True,
            shell=False,
            timeout=30,
            cwd=PROJECT_ROOT,
            env={name: value for name, value in os.environ.items() if not SECRET_VARIABLES.search(name)},
        )
    except subprocess.TimeoutExpired:
        return "Command timed out after 30 seconds."
    except OSError as error:
        return f"Command is not available here ({error}). Use list_directory or read_file instead."

    output = result.stdout if result.stdout else result.stderr
    return f"Exit code: {result.returncode}\n{output}".strip()


def _web_search(query: str) -> str:
    from ddgs import DDGS  # Loaded only when needed; it is large.

    try:
        # Without a name, the package would also ask Google, Yandex and others. The user agreed to DuckDuckGo only.
        found = DDGS().text(query, max_results=5, backend="duckduckgo")
    except Exception as error:
        return f"The search did not work ({error}). DuckDuckGo often refuses automatic searches. Continue without it."
    return "\n\n".join(f"{item['title']}\n{item['href']}\n{item['body']}" for item in found) or "Nothing found."


@tool
def duckduckgo_search(query: str) -> str:
    """Search the web. The user must allow each search. Never put private data in the query."""
    query = hide_secrets(query)
    if not agent_utils.allowed_by_user(f"An agent wants to send this search to DuckDuckGo: {query}"):
        return "The user did not allow this search. Continue without it."
    return _web_search(query)


@tool
def recall_memory(query: str) -> str:
    """Search what earlier agents and people did in this project, and what your team finished just now.

    Use file names or words from the subject, for example "login.py password check". Empty lists the latest work.
    """
    return memory.current.recall(query) if memory.current else "There is no project memory yet."


@tool
def read_skill(name: str) -> str:
    """Read the full instructions of one of the user's skills."""
    skill = skills.find(name.strip().lower())
    return skill.text if skill else f"There is no skill {name}."


OUTSIDE = "Error: {path} is outside the project folder. You can only work inside it."


class FileTool(BaseTool):
    """One file action. Checks the paths, asks the team, and records changes, in one place for every action."""

    work: Callable[..., str]
    root_dir: str = str(PROJECT_ROOT)

    def _resolve(self, path: str) -> Path:
        root = Path(self.root_dir).resolve()
        full_path = (root / path).resolve()
        if not full_path.is_relative_to(root):
            raise ValueError(OUTSIDE.format(path=path))
        if _is_secret_argument(path):
            raise PermissionError(f"{path} {SECRET_MESSAGE}")
        return full_path

    def _paths_to_change(self, arguments: dict) -> list[Path]:
        if self.name in {"write_file", "edit_file", "file_delete"}:
            return [arguments["file_path"]]
        if self.name not in {"copy_file", "move_file"}:
            return []
        source, target = arguments["source_path"], arguments["destination_path"]
        if target.is_dir():
            target = target / source.name
        if self.name == "copy_file":
            return [target]
        if not source.is_dir():
            return [source, target]
        if _has_secrets(source):
            raise PermissionError(f"{source.name} contains a secret file and {SECRET_MESSAGE}")
        inside = [path.relative_to(source) for path in source.rglob("*")]
        folders = [Path("."), *(path for path in inside if (source / path).is_dir())]
        if journal and not target.exists():
            journal.moved_dirs.update(source / path for path in folders if source not in journal.created_dirs)
            journal.created_dirs.update(target / path for path in folders)
        files = [path for path in inside if (source / path).is_file()]
        return [base / path for path in files for base in (source, target)]

    def _run(self, **arguments) -> str:
        member = agent_utils.current_member.get()
        with member.lock if member else nullcontext():  # Nobody can stop the team or claim a file halfway.
            return self._change(arguments, member)

    def _change(self, arguments: dict, member) -> str:
        try:
            for name, value in arguments.items():
                if name.endswith("_path"):
                    arguments[name] = self._resolve(value)
                elif name in {"text", "old_text", "new_text"}:
                    arguments[name] = restore_secrets(value)
        except PermissionError:
            raise
        except ValueError as error:
            return str(error)
        paths = self._paths_to_change(arguments)
        if member and self.name == "read_file":
            member.has_read(arguments["file_path"])
        if member:
            member.claim(paths)
        if journal and paths:
            journal.before_change(paths)
        try:
            return self.work(**arguments)
        except (OSError, ValueError) as error:
            return f"Error: {error}"
        finally:
            if journal and paths:
                journal.after_change(paths)


def _file_tool(work: Callable[..., str], description: str, **arguments: Any) -> FileTool:
    """Each argument is a description, or a description with a default value."""
    fields = {
        name: (type(about[1]), Field(about[1], description=about[0])) if isinstance(about, tuple)
        else (str, Field(description=about))
        for name, about in arguments.items()
    }
    return FileTool(name=work.__name__, description=description, args_schema=create_model(work.__name__, **fields), work=work)


def file_search(dir_path: Path, pattern: str) -> str:
    return files.file_search(dir_path, pattern, IGNORED_DIRS)


file_tools = [
    _file_tool(files.read_file, "Read a text file. A large file comes in parts.",
               file_path="name of file", start_line=("first line to read", 1)),
    _file_tool(files.write_file, "Write a complete file: a new one, or a small one that changes almost everywhere.",
               file_path="name of file", text="the whole text of the file"),
    _file_tool(files.edit_file, "Change one place in an existing file. The rest stays as it is.",
               file_path="name of file", old_text="the exact text to replace; it must occur only once", new_text="the new text"),
    _file_tool(files.list_directory, "List files and directories in a folder", dir_path=("folder to list", ".")),
    _file_tool(file_search, "Find files by name in a folder and its subfolders",
               pattern="file name, where * matches everything", dir_path=("folder to search in", ".")),
    _file_tool(files.move_file, "Move or rename a file or folder", source_path="path to move", destination_path="new path"),
    _file_tool(files.copy_file, "Copy a file", source_path="file to copy", destination_path="path of the copy"),
    _file_tool(files.file_delete, "Delete a file", file_path="file to delete"),
]

tools = [
    *file_tools,
    get_current_time,
    safe_shell_cmd,
    duckduckgo_search,
    recall_memory,
    read_skill,
    validator_tool,
]

tools_by_name = {tool.name: tool for tool in tools}

coding_tool_names = [
    "read_file",
    "write_file",
    "edit_file",
    "list_directory",
    "file_search",
    "move_file",
    "copy_file",
    "file_delete",
    "get_current_time",
    "safe_shell_cmd",
    "duckduckgo_search",
    "recall_memory",
    "read_skill",
    "validator_tool",
]

test_tool_names = ["read_file", "list_directory", "file_search", "safe_shell_cmd", "recall_memory", "read_skill"]

review_tool_names = [
    "read_file",
    "list_directory",
    "file_search",
    "get_current_time",
    "recall_memory",
    "read_skill",
    "validator_tool",
]


def set_project_root(folder: str | Path) -> Path:
    """Point every file tool, shell command and supervisor check at the user's project."""
    global PROJECT_ROOT
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Folder does not exist: {root}")
    if root == root.parent or root == Path.home().resolve():
        raise ValueError("Choose a project folder, not a whole drive or your home folder.")
    if APP_DIR.is_relative_to(root):
        raise ValueError("That folder contains DEX-AGENT itself. Choose a different project folder.")
    PROJECT_ROOT = root
    for item in tools:
        if hasattr(item, "root_dir"):
            item.root_dir = str(root)
    return root


coding_tools = [tools_by_name[name] for name in coding_tool_names if name in tools_by_name]
review_tools = [tools_by_name[name] for name in review_tool_names if name in tools_by_name]
test_tools = [tools_by_name[name] for name in test_tool_names]
task_tools = review_tools

