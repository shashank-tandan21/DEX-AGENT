"""Skills: instructions that the user writes once, and agents follow when they fit the work.

A skill is a text file, SKILL.md, with a name and a description at the top. It gives an agent knowledge, never new
rights: every limit in tool.py stays as it is.
"""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List

import config
from app_ui import plain

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
CHOSEN = re.compile(r"\(use the skill ([a-z0-9-]+)\)")
MAX_SKILL_CHARS = 20_000  # About 5,000 tokens.
MAX_LISTED = 30  # Every agent sees one line per skill.
MAX_DESCRIPTION = 200


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    text: str


def folder() -> Path:
    return config.CONFIG_FILE.parent / "skills"


def read(text: str, name: str = "") -> Skill:
    """Understand a SKILL.md file. Raises ValueError with a message for the user."""
    text = plain(text.replace("\r\n", "\n").lstrip("\ufeff"))  # Hidden characters become visible.
    head = re.match(r"---\n(.*?)\n---(?:\n|$)", text, re.DOTALL)
    body = text[head.end():].strip() if head else text.strip()

    def field(label: str) -> str:
        # The value can go on in indented lines, after > or |.
        found = re.search(rf"(?m)^{label}:[ \t]*(.*(?:\n[ \t]+.*)*)", head.group(1)) if head else None
        return " ".join(re.sub(r"^[>|][+-]?\s", "", found.group(1)).split()).strip("\"'") if found else ""

    name = re.sub(r"[\s_]+", "-", (name or field("name")).strip().lower())
    if not NAME.fullmatch(name):
        raise ValueError("A skill needs a short name of letters a to z, numbers and -, for example: code-style")
    if not body:
        raise ValueError("The skill has no instructions.")
    if len(body) > MAX_SKILL_CHARS:
        raise ValueError(f"The skill is too long: {len(body)} characters. At most {MAX_SKILL_CHARS} are possible.")
    return Skill(name, (field("description") or " ".join(body.split()))[:MAX_DESCRIPTION], body)


def load(source: Path) -> Skill:
    """Read a skill from a SKILL.md, from the folder around it, or from any text file."""
    file = source / "SKILL.md" if source.is_dir() else source
    try:
        if file.stat().st_size > 4 * MAX_SKILL_CHARS:
            raise ValueError("This file is too large to be a skill.")
        text = file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ValueError("This is not a text file.") from None
    except OSError:
        raise ValueError(f"I cannot open {file}.") from None
    try:
        return read(text)
    except ValueError:  # A simple text file has no name inside, so use the name of the file.
        return read(text, source.name if source.is_dir() else file.parent.name if file.name == "SKILL.md" else file.stem)


def installed() -> List[Skill]:
    found = []
    for file in sorted(folder().glob("*/SKILL.md")):
        try:
            found.append(read(file.read_text(encoding="utf-8"), file.parent.name))
        except (OSError, ValueError):
            continue  # Someone edited it by hand; the others still work.
    return found


def find(name: str) -> Skill | None:
    return next((skill for skill in installed() if skill.name == name), None)


def save(skill: Skill) -> Path:
    file = folder() / skill.name / "SKILL.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"---\nname: {skill.name}\ndescription: {skill.description}\n---\n\n{skill.text}\n", encoding="utf-8")
    return file


def remove(name: str) -> None:
    file = folder() / name / "SKILL.md"
    file.unlink(missing_ok=True)
    try:
        file.parent.rmdir()
    except OSError:
        pass  # The user keeps other files there.


def request_with(name: str, request: str) -> str:
    """The choice is part of the request, so it also holds for later rounds, answers and /continue."""
    return f"{request} (use the skill {name})"


def brief(request: str, text: str) -> str:
    """Put the skills in front of an agent's task: chosen ones in full, one line for each of the others."""
    skills = installed()
    if not skills:
        return text
    chosen = set(CHOSEN.findall(request))
    parts = [
        f"SKILL {skill.name}, chosen by the user for this request. Follow it in your role, within your limits:\n{skill.text}"
        for skill in skills if skill.name in chosen
    ]
    others = [f"- {skill.name}: {skill.description}" for skill in skills if skill.name not in chosen][:MAX_LISTED]
    if others:
        parts.append("SKILLS written by the user. When one fits your work, call read_skill first:\n" + "\n".join(others))
    return "\n\n".join([*parts, text])
