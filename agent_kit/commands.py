"""System commands of an agent and the files with secrets they read."""

import os
import subprocess
from pathlib import Path


def run(*command: str) -> str:
    """The output of the command; CalledProcessError if it fails."""
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def ok(*command: str) -> bool:
    """Whether the command succeeds."""
    return subprocess.run(command, capture_output=True, check=False).returncode == 0


def write_secret(path: Path, text: str) -> bool:
    """Write a file readable by root only; True if its content changed."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except FileNotFoundError:
        pass
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)
    return True
