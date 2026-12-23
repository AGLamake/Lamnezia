"""One file with an agent and the modules it shares with the other agents (`agent_kit`).

Python runs a ZIP archive with a `__main__.py` like a script, whatever its name. So the server
gets a single file, replaced at once: an agent never starts with the modules of another version,
and an image that runs `agent.py` needs no change.
"""

import io
import zipfile
from collections.abc import Iterable
from pathlib import Path

import agent_kit

_KIT = Path(agent_kit.__file__).resolve().parent
# The archive depends on the sources only: the panel compares its digest with the installed one.
_MOMENT = (1980, 1, 1, 0, 0, 0)
_UNIX = 3


def agent_bundle(main: Path, modules: Iterable[Path] = ()) -> bytes:
    """The archive that runs the module `main` with `agent_kit` next to it.

    `modules` are the other sources the agent imports, by the names they have in the repository.
    """
    sources = {"__main__.py": main}
    sources |= {f"{_KIT.name}/{path.name}": path for path in sorted(_KIT.glob("*.py"))}
    sources |= {path.relative_to(_KIT.parent).as_posix(): path for path in sorted(modules)}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for name, path in sources.items():
            entry = zipfile.ZipInfo(name, _MOMENT)
            entry.create_system = _UNIX
            archive.writestr(entry, path.read_bytes())
    return buffer.getvalue()
