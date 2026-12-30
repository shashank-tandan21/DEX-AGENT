"""The live panel in the top right corner: what every agent is doing while the team works.

The top rows of the terminal are reserved, and the messages scroll below them. Without a real terminal, or in a
small window, there is no panel and the messages are printed as usual.
"""
import os
import shutil
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from typing import Dict, Iterable, Iterator, List

from app_ui import plain

BOX_WIDTH = 46
BAR_WIDTH = 14
HEIGHT = 8  # Two borders, four groups, the approval and the totals.
MIN_COLUMNS, MIN_ROWS = 80, 20
REFRESH_SECONDS = 0.5
RESET, BOLD, DIM, CYAN = "\033[0m", "\033[1m", "\033[2m", "\033[36m"
GREEN, YELLOW, RED = "\033[32m", "\033[33m", "\033[31m"

GROUPS = {
    "Supervisors": ("supervisor",), "Workers": ("worker", "coder"), "Evaluators": ("evaluator", "reviewer"),
    "Testers": ("tester",), "Assistant": ("assistant",),
}
VOTES = {"approve", "request_changes", "needs_discussion"}
FINISHED = {"done", "failed", "unclear", *VOTES}


def bar(percent: int) -> str:
    full = round(BAR_WIDTH * percent / 100)
    return "█" * full + "░" * (BAR_WIDTH - full)


class Dashboard:
    def __init__(self, title: str, model: str) -> None:
        self.title = plain(" ".join(title.split()))
        self.model = plain(model)
        self.stage = "Starting"
        self.members: Dict[str, str] = {}
        self.tokens = 0
        self.started = time.monotonic()
        self.lock = threading.RLock()
        self.visible = False
        self.over = threading.Event()
        self.size = (0, 0)

    def set_state(self, names: Iterable[str], state: str) -> None:
        with self.lock:
            self.members.update(dict.fromkeys(names, state))
            self.draw()

    def rows(self) -> List[tuple[str, str]]:
        """The lines inside the box, each with its colour."""
        rows = []
        for label, kinds in GROUPS.items():
            states = [state for name, state in self.members.items() if name.rstrip("0123456789") in kinds]
            if not states:
                continue
            finished = sum(state in FINISHED for state in states)
            percent = 100 * finished // len(states)
            working = states.count("working")
            note = f"{working} working" if working else f"{finished}/{len(states)} done"
            colour = RED if "failed" in states else GREEN if percent == 100 else YELLOW if working else DIM
            rows.append((f"{label:<11} {bar(percent)} {percent:>3}%  {note}", colour))
        votes = Counter(state for state in self.members.values() if state in VOTES)
        if votes:  # Everyone who still has to answer counts, so 100% means that all have approved.
            reviewers = ("evaluator", "tester", "reviewer")
            total = sum(
                state in VOTES or name.startswith(reviewers) or (name.startswith("supervisor") and state == "working")
                for name, state in self.members.items()
            )
            percent = 100 * votes["approve"] // total
            colour = GREEN if percent == 100 else RED if votes["request_changes"] else YELLOW
            rows.append((f"{'Approved':<11} {bar(percent)} {percent:>3}%  {votes['approve']}/{total} votes", colour))
        seconds = int(time.monotonic() - self.started)
        rows.append((f"Time {seconds // 60}:{seconds % 60:02}   Tokens {self.tokens:,}", CYAN))
        return rows

    def active(self) -> str:
        names = [name for name, state in self.members.items() if state == "working"]
        return f"Now: {', '.join(names)}" if names else ""

    def draw(self) -> None:
        with self.lock:
            if not self.visible:
                return
            columns, rows = size = shutil.get_terminal_size()
            fits = columns >= MIN_COLUMNS and rows >= MIN_ROWS
            if size != self.size:  # The user changed the window, so set the scrolling part again.
                self.size = size
                sys.stdout.write(f"\0337\033[{HEIGHT + 1 if fits else 1};{rows}r\0338")
            if not fits:
                return
            inner = BOX_WIDTH - 4
            left, space = columns - BOX_WIDTH + 1, columns - BOX_WIDTH - 3
            box = [f"{CYAN}╭─ LIVE {'─' * (BOX_WIDTH - 9)}╮{RESET}"]
            box += [f"{CYAN}│{RESET} {colour}{text[:inner]:<{inner}}{RESET} {CYAN}│{RESET}" for text, colour in self.rows()]
            box += [f"{CYAN}│{RESET} {'':<{inner}} {CYAN}│{RESET}"] * (HEIGHT - 1 - len(box))
            box.append(f"{CYAN}╰{'─' * (BOX_WIDTH - 2)}╯{RESET}")
            about = [f"{BOLD}{CYAN}DEX-AGENT{RESET}", f"{DIM}{self.model[:space]}{RESET}", "", self.title[:space],
                     f"{YELLOW}{self.stage[:space]}{RESET}", f"{DIM}{self.active()[:space]}{RESET}"]
            about += [""] * (HEIGHT - len(about))
            # Save the cursor, draw the reserved rows, go back.
            lines = [f"\033[{n};1H\033[2K {text}\033[{n};{left}H{side}" for n, (text, side) in enumerate(zip(about, box), 1)]
            sys.stdout.write("\0337" + "".join(lines) + "\0338")
            sys.stdout.flush()

    def show(self) -> None:
        columns, rows = shutil.get_terminal_size()
        if not sys.stdout.isatty() or "NO_COLOR" in os.environ or columns < MIN_COLUMNS or rows < MIN_ROWS:
            return
        with self.lock:
            self.size = (columns, rows)
            # Move the earlier text into the scroll history, then let new text scroll below the panel only.
            sys.stdout.write("\n" * rows + f"\033[{HEIGHT + 1};{rows}r\033[{HEIGHT + 1};1H")
            self.visible = True
            self.draw()

    def hide(self) -> None:
        with self.lock:
            if self.visible:
                self.draw()
                self.visible = False
                sys.stdout.write("\0337\033[r\0338")  # The whole window scrolls again.
                sys.stdout.flush()

    def _refresh(self) -> None:
        while not self.over.wait(REFRESH_SECONDS):
            self.draw()


current: Dashboard | None = None


@contextmanager
def live(title: str, model: str) -> Iterator[Dashboard]:
    global current
    current = panel = Dashboard(title, model)
    panel.show()
    threading.Thread(target=panel._refresh, daemon=True).start()
    try:
        yield panel
    finally:
        panel.over.set()
        panel.hide()
        current = None


@contextmanager
def paused(come_back: bool = True) -> Iterator[None]:
    """Give the whole window to a question for the user, and take it back when the work goes on."""
    panel = current
    was_visible = bool(panel and panel.visible)
    if was_visible:
        panel.hide()
    try:
        yield
    finally:
        if was_visible and come_back and not panel.over.is_set():
            panel.show()


def message(text: str) -> None:
    """Print one line. The lock keeps it apart from the panel."""
    text = plain(text)
    panel = current
    if not panel:
        print(text, flush=True)
        return
    with panel.lock:
        if text and not text.startswith(" "):
            panel.stage = text
        print(text, flush=True)
        panel.draw()


def set_state(state: str, *names: str) -> None:
    if current:
        current.set_state(names, state)


def add_tokens(number: int) -> None:
    if current:
        with current.lock:
            current.tokens += number
