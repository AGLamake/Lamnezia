"""The one file of an agent runs on plain Python, without the code of the panel around it."""

import io
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import agent_kit
from apps.protocols.services.agent_bundle import agent_bundle
from apps.relays.services.image import agent_source


def python(*arguments: str | Path, cwd: Path) -> str:
    """Isolated Python: neither the current folder nor the environment gives it modules."""
    done = subprocess.run(
        [sys.executable, "-I", *arguments], cwd=cwd, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_bundle_runs_as_a_script_with_the_kit_from_itself(tmp_path: Path) -> None:
    main = tmp_path / "some_agent.py"
    main.write_text("from agent_kit import nft\nprint(__name__, nft.__file__)\n", encoding="utf-8")
    agent = tmp_path / "agent.py"
    agent.write_bytes(agent_bundle(main))

    name, _, origin = python(agent, cwd=tmp_path).strip().partition(" ")

    assert name == "__main__"
    assert Path(origin) == agent / "agent_kit" / "nft.py"


def test_the_relay_agent_loads_from_its_bundle(tmp_path: Path) -> None:
    agent = tmp_path / "agent.py"
    agent.write_bytes(agent_source())
    load = "import runpy, sys; print(runpy.run_path(sys.argv[1], run_name='loaded')['TABLE'])"

    assert python("-c", load, agent, cwd=tmp_path).strip() == "lamnezia_relay"


def test_the_bundle_depends_on_the_sources_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = tmp_path / "some_agent.py"
    main.write_text("pass\n", encoding="utf-8")
    first = agent_bundle(main)
    monkeypatch.setattr(sys, "platform", "other")
    main.touch()

    assert agent_bundle(main) == first
    main.write_text("print()\n", encoding="utf-8")
    assert agent_bundle(main) != first


def test_the_bundle_has_the_whole_kit_without_its_tests(tmp_path: Path) -> None:
    main = tmp_path / "some_agent.py"
    main.write_text("pass\n", encoding="utf-8")

    names = zipfile.ZipFile(io.BytesIO(agent_bundle(main))).namelist()

    kit = Path(agent_kit.__file__).parent
    assert set(names) == {"__main__.py", *(f"agent_kit/{path.name}" for path in kit.glob("*.py"))}


def test_other_modules_keep_their_names_in_the_repository(tmp_path: Path) -> None:
    main = tmp_path / "some_agent.py"
    main.write_text("from amnezia_core import errors\nprint(errors.__file__)\n", encoding="utf-8")
    core = Path(agent_kit.__file__).parent.parent / "amnezia_core"
    agent = tmp_path / "agent.py"
    agent.write_bytes(agent_bundle(main, [core / "__init__.py", core / "errors.py"]))

    assert Path(python(agent, cwd=tmp_path).strip()) == agent / "amnezia_core" / "errors.py"
