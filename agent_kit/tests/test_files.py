"""The state file of an agent, the files it takes when changed and its secrets."""

import json
import os
from pathlib import Path

import pytest

from agent_kit.commands import write_secret
from agent_kit.files import ChangedFiles, write_state


def test_the_state_is_replaced_and_leaves_no_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    write_state(path, {"version": 1})

    write_state(path, {"version": 1, "updated_at": 5})

    assert json.loads(path.read_text()) == {"version": 1, "updated_at": 5}
    assert os.listdir(tmp_path) == ["state.json"]


def test_a_state_that_cannot_be_written_keeps_the_old_one(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    write_state(path, {"version": 1})

    with pytest.raises(TypeError):
        write_state(path, {"version": object()})

    assert json.loads(path.read_text()) == {"version": 1}


def test_a_file_is_taken_when_it_appears_changes_and_goes(tmp_path: Path) -> None:
    files, path = ChangedFiles(tmp_path), tmp_path / "list.txt"
    assert files.changed("list.txt"), "asked for the first time"
    assert not files.changed("list.txt")

    path.write_text("a")
    os.utime(path, (1, 1))
    assert files.changed("list.txt")
    assert not files.changed("list.txt")

    os.utime(path, (2, 2))
    assert files.changed("list.txt")

    path.unlink()
    assert files.changed("list.txt")
    assert not files.changed("list.txt")


def test_a_forgotten_file_is_taken_again(tmp_path: Path) -> None:
    files = ChangedFiles(tmp_path)
    files.changed("list.txt")

    files.forget("list.txt")

    assert files.changed("list.txt")


def test_a_secret_tells_whether_it_changed(tmp_path: Path) -> None:
    path = tmp_path / "ce1.conf"

    assert write_secret(path, "key\n")
    assert not write_secret(path, "key\n")
    assert write_secret(path, "new\n")
    assert path.read_text() == "new\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_secret_is_readable_by_its_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "ce1.conf"

    write_secret(path, "key\n")

    assert path.stat().st_mode & 0o777 == 0o600
