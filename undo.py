import difflib
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable


def _state(path: Path) -> tuple[int, int] | None:
    if not path.is_file():
        return None
    info = path.stat()
    return info.st_size, info.st_mtime_ns


class ChangeJournal:
    """Keeps the original of every file the agent changes during one task."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.folder: Path | None = None
        self.originals: Dict[Path, Path | None] = {}  # None: the file did not exist.
        self.left_as: Dict[Path, tuple[int, int] | None] = {}
        self.created_dirs: set[Path] = set()
        self.moved_dirs: set[Path] = set()
        self.lock = threading.Lock()  # Tool calls can run in parallel.

    def before_change(self, paths: Iterable[Path]) -> None:
        with self.lock:
            for path in paths:
                if path in self.originals:
                    continue
                self.created_dirs.update(parent for parent in path.parents if not parent.exists())
                backup = None
                if path.is_file():
                    if self.folder is None:
                        self.folder = Path(tempfile.mkdtemp(prefix="dex-task-"))
                    backup = self.folder / "before" / path.relative_to(self.root)
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, backup)
                self.originals[path] = backup

    def after_change(self, paths: Iterable[Path]) -> None:
        with self.lock:
            for path in paths:
                self.left_as[path] = _state(path)

    def changes(self) -> Dict[str, tuple[str, list[str]]]:
        """What happened to each file, with a diff that is empty when there are no lines to show."""
        result = {}
        with self.lock:
            for path, backup in self.originals.items():
                old, new = (item.read_bytes() if item and item.is_file() else None for item in (backup, path))
                if old == new:
                    continue
                kind = "new" if old is None else "deleted" if new is None else "changed"
                try:
                    lines = [(data or b"").decode("utf-8").splitlines() for data in (old, new)]
                    diff = list(difflib.unified_diff(*lines, lineterm="", n=2))[2:]
                except UnicodeError:
                    diff = []
                result[str(path.relative_to(self.root))] = kind, diff
        return dict(sorted(result.items()))

    def undo(self) -> Dict[str, Any]:
        """Restore the originals. Files changed by someone else since then are left alone."""
        restored, skipped = [], []
        attempt = None
        # Remove new files first, so moved files can return to their old place.
        for path, backup in sorted(self.originals.items(), key=lambda item: item[1] is not None):
            name = str(path.relative_to(self.root))
            current = _state(path)
            if current == (_state(backup) if backup else None):
                continue
            if current != self.left_as.get(path):
                skipped.append(name)
                continue
            try:
                if current:
                    if self.folder is None:
                        self.folder = Path(tempfile.mkdtemp(prefix="dex-task-"))
                    attempt = self.folder / "attempt"
                    copy = attempt / name
                    copy.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, copy)
                if backup:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup, path)
                else:
                    path.unlink()
                restored.append(name)
            except OSError:
                skipped.append(name)
        for folder in self.moved_dirs:
            folder.mkdir(parents=True, exist_ok=True)
        for folder in sorted(self.created_dirs, key=lambda item: len(item.parts), reverse=True):
            try:
                folder.rmdir()
            except OSError:
                pass  # It is not empty, so something else uses it.
        originals = self.folder / "before" if self.folder else None
        if originals and not skipped:
            shutil.rmtree(originals, ignore_errors=True)
        if self.folder and not attempt and not skipped:
            self.discard()
        return {
            "restored": sorted(restored),
            "skipped": sorted(skipped),
            "attempt": str(attempt or ""),
            "originals": str(originals) if originals and skipped else "",
        }

    def discard(self) -> None:
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
