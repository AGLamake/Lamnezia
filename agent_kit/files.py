"""Files an agent shares with the panel: the state it writes and the ones it takes when changed."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def write_state(path: Path, data: Mapping[str, Any]) -> None:
    """Replace the state file at once: the panel reads the old one or the new one, never a half."""
    text = json.dumps(data)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text + "\n", encoding="utf-8")
    temporary.replace(path)


class ChangedFiles:
    """Tells which files of a folder changed since they were last asked about.

    A file is new the first time, and changes also when it is removed or comes back.
    """

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._seen: dict[str, float | None] = {}

    def changed(self, name: str) -> bool:
        try:
            moment: float | None = (self._folder / name).stat().st_mtime
        except FileNotFoundError:
            moment = None
        if name in self._seen and self._seen[name] == moment:
            return False
        self._seen[name] = moment
        return True

    def forget(self, name: str) -> None:
        """Take the file again the next time, changed or not."""
        self._seen.pop(name, None)
