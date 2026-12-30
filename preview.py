"""Shows what the agents changed and asks the user before it reaches the project."""
import unicodedata
from typing import Dict, List, Tuple

import questionary

SHORT_PREVIEW_LINES = 40  # Per file.
APPLY, SHOW_ALL, DISCARD = "Apply these changes", "Show every changed line first", "Discard them"
STOP_ASKING = "Apply, and do not ask again until I restart"
APPLY_ANYWAY = "Apply them anyway"
STYLES = {"+": "fg:ansigreen", "-": "fg:ansired", "@": "fg:ansicyan"}

_stop_asking = False


def _visible(line: str) -> str:
    """Show control and invisible characters as codes, so text in a file cannot hide or fake a change."""
    return "".join(
        char if char == "\t" or unicodedata.category(char) not in {"Cc", "Cf"} else f"<U+{ord(char):04X}>"
        for char in line
    )


def show_changes(changes: Dict[str, Tuple[str, List[str]]], limit: int | None) -> bool:
    """Print the changes. Returns True when some lines were left out."""
    shortened = False
    for name, (kind, diff) in changes.items():
        added, removed = (sum(line.startswith(sign) for line in diff) for sign in "+-")
        questionary.print(f"\n{_visible(name)}  ({kind}, +{added} -{removed} lines)", style="bold")
        if not diff:
            questionary.print("  No lines to show: the file is empty, not text, or only its line endings changed.")
        for line in diff[:limit]:
            questionary.print(f"  {_visible(line)}", style=STYLES.get(line[:1], ""))
        if limit and len(diff) > limit:
            shortened = True
            questionary.print(f"  ... {len(diff) - limit} more lines")
    return shortened


def approve_changes(changes: Dict[str, Tuple[str, List[str]]], warning: str = "") -> bool:
    """A warning is always shown, also when the user chose not to be asked."""
    global _stop_asking
    if _stop_asking and not warning:
        return True
    questionary.print("\nThe agents are done. Please check their changes:")
    shortened = show_changes(changes, SHORT_PREVIEW_LINES)
    if warning:
        questionary.print("\nATTENTION", style="bold fg:ansiyellow")
        for line in warning.splitlines():
            questionary.print(f"  {_visible(line)}", style="fg:ansiyellow")
    while True:
        more = [SHOW_ALL] if shortened else []
        choices = [DISCARD, *more, APPLY_ANYWAY] if warning else [APPLY, *more, DISCARD, STOP_ASKING]
        choice = questionary.select("What should I do with these changes?", choices=choices).ask()
        if choice != SHOW_ALL:
            _stop_asking = _stop_asking or choice == STOP_ASKING
            return choice in {APPLY, APPLY_ANYWAY, STOP_ASKING}
        shortened = show_changes(changes, None)
