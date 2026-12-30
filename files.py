"""What the file tools do. Every path here was already checked: inside the project, and not a secret file."""
import fnmatch
import os
import shutil
from pathlib import Path

MAX_READ_CHARS = 30_000  # About 7,500 tokens. A whole large file does not fit into a small model.
MAX_MATCHES = 200


def _text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ValueError(f"{path.name} is not UTF-8 text, so it cannot be read or changed safely.") from None


def _save(path: Path, text: str) -> None:
    """Keep the line endings that the file had."""
    data = text.replace("\r\n", "\n").encode("utf-8")
    if path.is_file() and b"\r\n" in path.read_bytes():
        data = data.replace(b"\n", b"\r\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def read_file(file_path: Path, start_line: int = 1) -> str:
    if not file_path.exists():
        return f"Error: no such file: {file_path.name}"
    text = _text(file_path)
    if len(text) <= MAX_READ_CHARS and start_line <= 1:
        return text
    lines = text.splitlines(keepends=True)
    part, size, number = [], 0, max(start_line, 1) - 1
    while number < len(lines) and (not part or size + len(lines[number]) <= MAX_READ_CHARS):
        part.append(lines[number][:MAX_READ_CHARS])
        size += len(lines[number])
        number += 1
    if not part:
        return f"The file has only {len(lines)} lines."
    more = f" Call read_file with start_line={number + 1} for more." if number < len(lines) else ""
    return f"{''.join(part)}\n[Lines {max(start_line, 1)} to {number} of {len(lines)}.{more}]"


def write_file(file_path: Path, text: str) -> str:
    if file_path.is_file() and len(_text(file_path)) > MAX_READ_CHARS:
        return f"Error: {file_path.name} is too large to write again without losing parts. Use edit_file."
    _save(file_path, text)
    return f"File written successfully to {file_path.name}."


def edit_file(file_path: Path, old_text: str, new_text: str) -> str:
    if not file_path.is_file():
        return f"Error: no such file: {file_path.name}. Use write_file to create it."
    text, old = _text(file_path), old_text.replace("\r\n", "\n")
    count = text.count(old) if old else 0
    if count != 1:
        problem = f"was found {count} times. Add more lines around it" if count else "was not found. Read the file again"
        return f"Error: old_text {problem}, and copy the text exactly. Nothing was changed."
    _save(file_path, text.replace(old, new_text))
    return f"File edited successfully: {file_path.name}."


def list_directory(dir_path: Path) -> str:
    return "\n".join(sorted(os.listdir(dir_path))) or "This folder is empty."


def file_search(dir_path: Path, pattern: str, ignored: set[str]) -> str:
    found = []
    for folder, subfolders, names in os.walk(dir_path):
        subfolders[:] = [name for name in subfolders if name not in ignored]
        found += [os.path.relpath(os.path.join(folder, name), dir_path) for name in fnmatch.filter(names, pattern)]
    more = f"\n... and {len(found) - MAX_MATCHES} more. Use a more exact pattern." if len(found) > MAX_MATCHES else ""
    return "\n".join(found[:MAX_MATCHES]) + more if found else f"No files found for {pattern}."


def move_file(source_path: Path, destination_path: Path) -> str:
    shutil.move(source_path, destination_path)
    return f"Moved {source_path.name} successfully."


def copy_file(source_path: Path, destination_path: Path) -> str:
    shutil.copy2(source_path, destination_path, follow_symlinks=False)
    return f"Copied {source_path.name} successfully."


def file_delete(file_path: Path) -> str:
    file_path.unlink()
    return f"File deleted successfully: {file_path.name}."
