"""How the terminal looks: colours, the banner, and the menu for the project's language and framework."""
import os
import shutil
import sys

import questionary
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.history import InMemoryHistory

STYLES = {"bold": 1, "dim": 2, "red": 31, "green": 32, "yellow": 33, "cyan": 36}
BANNER = """\
██████╗ ███████╗██╗  ██╗          ██╗██╗   ██╗███╗   ██╗██╗ ██████╗ ██████╗
██╔══██╗██╔════╝╚██╗██╔╝          ██║██║   ██║████╗  ██║██║██╔═══██╗██╔══██╗
██║  ██║█████╗   ╚███╔╝█████╗     ██║██║   ██║██╔██╗ ██║██║██║   ██║██████╔╝
██║  ██║██╔══╝   ██╔██╗╚════╝██   ██║██║   ██║██║╚██╗██║██║██║   ██║██╔══██╗
██████╔╝███████╗██╔╝ ██╗     ╚█████╔╝╚██████╔╝██║ ╚████║██║╚██████╔╝██║  ██║
╚═════╝ ╚══════╝╚═╝  ╚═╝      ╚════╝  ╚═════╝ ╚═╝  ╚═══╝╚═╝ ╚═════╝ ╚═╝  ╚═╝"""
BANNER_COLOURS = (51, 45, 39, 33, 27, 63)  # From cyan to violet, one per line.


def prepare_terminal() -> None:
    """Characters that the terminal cannot show become ? instead of stopping the app."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if os.name == "nt" and sys.stdout.isatty():
        import ctypes

        windows = ctypes.windll.kernel32
        windows.GetStdHandle.restype = ctypes.c_void_p
        handle, mode = ctypes.c_void_p(windows.GetStdHandle(-11)), ctypes.c_ulong()
        if windows.GetConsoleMode(handle, ctypes.byref(mode)):
            windows.SetConsoleMode(handle, mode.value | 4)  # Older Windows consoles need this for colours.


def has_colours() -> bool:
    return sys.stdout.isatty() and "NO_COLOR" not in os.environ


def paint(text: str, *styles: str) -> str:
    if not has_colours() or not text:
        return text
    return f"\033[{';'.join(str(STYLES[style]) for style in styles)}m{text}\033[0m"


def plain(text: str) -> str:
    """Models and files can contain control characters. They must not move the cursor or change colours."""
    # The last two join letters in Hindi and other scripts, and parts of emojis.
    return "".join(char if char.isprintable() or char in "\n\t\u200c\u200d" else "?" for char in text)


def rule(text: str = "") -> str:
    """A thin line over the whole window, with a short text in it."""
    width = min(shutil.get_terminal_size().columns, 120) - 1
    text = f" {text[:width - 6]} " if text else ""
    return paint(f"──{text}{'─' * (width - 2 - len(text))}", "dim")


_history = InMemoryHistory()  # For the arrow keys. Never saved, because it can hold private text.


def completer(commands: dict[str, str]) -> WordCompleter:
    return WordCompleter(list(commands), meta_dict=commands, sentence=True)


def ask_line(prompt: str, commands: dict[str, str]) -> str:
    """Read one request. Typing / lists the commands, and pasted lines stay together as one request."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return input(prompt)
    return PromptSession(history=_history, completer=completer(commands), complete_while_typing=True).prompt(prompt)


def main() -> None:
    if sys.stdout.isatty():
        os.system("cls" if os.name == "nt" else "clear")
    lines = BANNER.splitlines()
    if shutil.get_terminal_size().columns <= max(map(len, lines)):
        lines = ["DEX-JUNIOR"]
    for line, colour in zip(lines, BANNER_COLOURS):
        print(f"\033[38;5;{colour}m{line}\033[0m" if has_colours() else line)
    print(paint("Your private team of coding agents. Your computer, your model, your code.\n", "dim"))


def get_project_setup():
    ecosystem = questionary.select(
        "Select your main tech ecosystem:",
        choices=[
            "Python Ecosystem",
            "Mainframe & Enterprise Systems",
            "Frontend Web Frameworks",
            "Backend Development",
            "Data Science & AI"
        ]
    ).ask()
    
    framework = "None"
    language = "None"

    if ecosystem == "Python Ecosystem":
        language = "Python"
        framework = questionary.select(
            "Select your Python framework:",
            choices=["FastAPI", "Django", "Flask", "Streamlit", "None / Pure Python"]
        ).ask()

    elif ecosystem == "Mainframe & Enterprise Systems":
        language = questionary.select(
            "Select your Mainframe programming language:",
            choices=["COBOL", "PL/I", "Assembly", "JCL (Job Control Language)", "Java"]
        ).ask()
        framework = questionary.select(
            "Select the subsystem / environment:",
            choices=["CICS", "IMS", "DB2", "Batch Processing", "z/OS Native"]
        ).ask()

    elif ecosystem == "Frontend Web Frameworks":
        framework = questionary.select(
            "Select a frontend framework:",
            choices=["React", "Vue", "Angular", "Svelte", "Solid", "Vanilla"]
        ).ask()
        choices = ["TypeScript"] if framework == "Angular" else ["TypeScript", "JavaScript"]
        language = questionary.select(f"Select language for {framework}:", choices=choices).ask()

    elif ecosystem == "Backend Development":
        language = questionary.select(
            "Select your backend language:",
            choices=["Go", "Rust", "Node.js (JavaScript)", "Node.js (TypeScript)", "Java", "C# (.NET)"]
        ).ask()
        framework = "Standard Backend"

    elif ecosystem == "Data Science & AI":
        language = questionary.select(
            "Select your core language:",
            choices=["Python", "R", "Julia"]
        ).ask()
        framework = questionary.select(
            "Select your primary library/stack:",
            choices=["PyTorch", "TensorFlow", "Pandas / Scikit-Learn", "HuggingFace"]
        ).ask()

    return ecosystem, framework, language
