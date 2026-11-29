"""Test session setup shared by every package: the POSIX tools of Git for Windows on PATH.

Tests of shell scripts look for `sh`, `bash` and `tar` on PATH. A shell other than Git Bash, such
as PowerShell, lacks them, and those tests used to be skipped without a word; on Windows the tar
on PATH is also bsdtar, which writes other bytes than the GNU tar of servers.
"""

import os
import shutil
import sys
from pathlib import Path


def git_tools() -> Path | None:
    """Git\\usr\\bin of Git for Windows, with sh, bash and GNU tar, if Git is found.

    Not Git\\bin: its sh.exe is a launcher that puts its own folders first on PATH, so the
    commands a test puts first on PATH would be passed over.
    """
    git = shutil.which("git")
    # git.exe lies in Git\cmd, Git\bin or Git\mingw64\bin.
    roots = list(Path(git).resolve().parents)[1:3] if git else []
    roots.append(Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Git")
    for root in roots:
        if (tools := root / "usr" / "bin").joinpath("sh.exe").exists():
            return tools
    return None


if sys.platform == "win32" and shutil.which("sh") is None and (tools := git_tools()):
    os.environ["PATH"] = os.pathsep.join([str(tools), os.environ.get("PATH", "")])
