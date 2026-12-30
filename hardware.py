"""Looks at this computer's graphics card and says which model fits. It only reads, and sends nothing."""
import ipaddress
import os
import platform
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

GB = 1024 ** 3
DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
NVIDIA_TOOLS = ("/usr/bin/nvidia-smi", "/usr/lib/wsl/lib/nvidia-smi")  # Full paths: never a file from the project.
SMALL_MODEL = 12  # Billions of parameters. Below this, a model manages one small change at a time.
TEAM_MODEL = 20  # From here on, sharing work between several agents is worth it.
BIG_TASK = re.compile(
    r"\b(?:whole|entire|complete|full)\s+(?:\w+\s+){0,2}(?:app|application|project|website|site|system|codebase|program|game)\b"
    r"|\bfrom scratch\b"
    r"|\b(?:build|create|make|develop|write)\s+(?:me\s+)?an?\s+(?:(?!(?:for|the|of|in|on|to|with)\b)[\w-]+\s+){0,4}?"
    r"(?:app|application|website|web\s?site|platform|game|dashboard|shop|store)\b"
    r"(?=\s*(?:$|[,;:!?]|\.(?!\w)|(?:with|for|that|which|where|using|in|like|and)\b))",
    re.IGNORECASE,
)
LONG_TASK_WORDS = 150


class Card(NamedTuple):
    name: str
    gb: float
    shared: bool = False  # The computer's normal memory is used for graphics too.


def _windows_cards() -> list[Card]:
    import winreg

    cards = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DISPLAY_CLASS) as devices:
        for number in range(winreg.QueryInfoKey(devices)[0]):
            try:
                with winreg.OpenKey(devices, winreg.EnumKey(devices, number)) as device:
                    size = winreg.QueryValueEx(device, "HardwareInformation.qwMemorySize")[0]
                    cards.append(Card(str(winreg.QueryValueEx(device, "DriverDesc")[0]), int(size) / GB))
            except (OSError, ValueError, TypeError):
                continue  # Built-in graphics have no memory of their own, and some entries are locked.
    return cards


def _mac_cards() -> list[Card]:
    if platform.machine() != "arm64":
        return []
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / GB
    return [Card("Apple graphics", memory * 0.7, shared=True)]  # macOS keeps the rest for itself.


def _linux_cards() -> list[Card]:
    cards = []
    for file in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total"):
        cards.append(Card("AMD graphics card", int(file.read_text()) / GB))
    program = next((path for path in NVIDIA_TOOLS if Path(path).is_file()), "")
    if program:
        output = subprocess.run(
            [program, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        ).stdout
        for line in output.splitlines():
            name, _, size = line.rpartition(",")
            if size.strip().isdigit():
                cards.append(Card(name.strip(), int(size) / 1024))
    return cards


@lru_cache(maxsize=1)
def find_card() -> Card | None:
    """The card with the most memory. None when there is no usable one, or it cannot be read."""
    readers = {"Windows": _windows_cards, "Darwin": _mac_cards, "Linux": _linux_cards}
    try:
        cards = readers.get(platform.system(), list)()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    best = max(cards, key=lambda card: card.gb, default=None)
    return best if best and best.gb >= 2 else None


def is_this_computer(base_url: str) -> bool:
    host = urlsplit(base_url).hostname or ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def model_size(name: str) -> float:
    """Billions of parameters, read from a name such as "qwen3:8b". 0 when the name does not say."""
    found = re.search(r"(?<![a-z0-9.])(?:(\d+)x)?(\d+(?:\.\d+)?)b(?![a-z0-9])", name.lower())
    return float(found.group(2)) * int(found.group(1) or 1) if found else 0


def needed_gb(name: str) -> float:
    """A rough estimate: the model itself and 1 GB to work in. Models are usually compressed to about 4 bits."""
    words = set(re.split(r"[^a-z0-9]+", name.lower()))
    per_billion = 2.0 if words & {"fp16", "f16", "bf16"} else 1.1 if words & {"q8", "int8", "8bit"} else 0.6
    size = model_size(name)
    return size * per_billion + 1 if size else 0


def largest_model(card: Card) -> int:
    return max(1, int((card.gb - 1) / 0.6))


def describe_card() -> str:
    card = find_card()
    if not card:
        return "no graphics card with its own memory found"
    return f"{card.name}, {card.gb:.0f} GB" + (" usable for models" if card.shared else "")


def advice() -> str:
    """What this computer can realistically do with a local model."""
    card = find_card()
    if not card:
        return (
            "Your graphics card: none found that can run a model. A local model would be very slow here.\n"
            "Better: a model on a stronger computer in your network, or an online service."
        )
    size = largest_model(card)
    if size < SMALL_MODEL:
        fit = "Good for questions and small changes. For a whole project, use a stronger model."
        team = "one coder and one reviewer"
    elif size < TEAM_MODEL:
        fit = "Good for small and medium changes."
        team = "one coder and one reviewer"
    elif size < 30:
        fit = "Good for real work on small and medium tasks."
        team = "2 workers, 1 evaluator, 1 tester"
    else:
        fit = "Good for real work, also with a team."
        team = "3 workers, 2 evaluators, 1 tester"
    return (
        f"Your graphics card: {describe_card()}\n"
        f"Models that fit: up to about {size}B (the number in the model's name). {fit}\n"
        f"Suggested team: {team}. These are estimates."
    )


def model_warning(model: str, base_url: str) -> str:
    """Tell the user before they wait: a model that does not fit runs many times slower."""
    card = find_card() if is_this_computer(base_url) else None
    needed = needed_gb(model)
    if not card or needed <= card.gb:
        return ""
    return (
        f"{model} needs about {needed:.0f} GB, but your graphics card has {card.gb:.0f} GB. "
        f"It may be very slow or not start. Models up to about {largest_model(card)}B fit."
    )


def _strength(model: str, base_url: str) -> float:
    """The model's size, or the largest that fits on this computer when the name does not say. 0: not known."""
    size = model_size(model)
    if size or not is_this_computer(base_url):
        return size
    card = find_card()
    return largest_model(card) if card else 0


def team_warning(workers: int, model: str, base_url: str) -> str:
    strength = _strength(model, base_url)
    if workers < 2 or not strength or strength >= SMALL_MODEL:
        return ""
    return (
        "Your model is small. Several weak agents often make the same mistake, "
        "so one coder with small tasks usually works better. The team is saved anyway."
    )


def task_warning(request: str, model: str, base_url: str) -> str:
    strength = _strength(model, base_url)
    if not strength or strength >= SMALL_MODEL:
        return ""
    if not BIG_TASK.search(request) and len(request.split()) < LONG_TASK_WORDS:
        return ""
    return (
        "Tip: this looks like a big task for a small model. You get better results in small steps, "
        "for example one file or one function at a time. I will try it anyway."
    )
