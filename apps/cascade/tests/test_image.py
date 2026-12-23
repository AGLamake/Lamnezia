"""What the panel ships: the guard on IMAGE_VERSION, the agent file and what it may import."""

import ast
import hashlib
import io
import subprocess
import sys
import zipfile
from pathlib import Path

from apps.cascade.services import image

# The image the version below stands for. When this test fails, raise IMAGE_VERSION in
# apps/cascade/services/image.py (agents need a reinstall), then put the new digest and version
# here.
GUARDED = (3, "04ef7ffa9df8cfce4986b9db9989828a97a470a95eb92c72d1fa17702f010139")

SHARED = ("agent_kit", "amnezia_core", "apps.cascade.agent")


def test_the_image_does_not_change_without_its_version() -> None:
    text = image.dockerfile().replace("\r\n", "\n") + "\n".join(image.RUN_OPTIONS)

    assert (image.IMAGE_VERSION, hashlib.sha256(text.encode()).hexdigest()) == GUARDED


def test_the_agent_loads_from_its_file_alone(tmp_path: Path) -> None:
    agent = tmp_path / "agent.py"
    agent.write_bytes(image.agent_source())
    load = "import runpy, sys; print(runpy.run_path(sys.argv[1], run_name='loaded')['FOLDER'])"

    done = subprocess.run(
        [sys.executable, "-I", "-c", load, str(agent)],
        cwd=tmp_path, capture_output=True, text=True, check=False,
    )  # fmt: skip

    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()) == Path(image.FOLDER)


def test_the_agent_imports_the_standard_library_and_its_own_modules() -> None:
    archive = zipfile.ZipFile(io.BytesIO(image.agent_source()))
    names = {
        name
        for source in archive.namelist()
        for node in ast.walk(ast.parse(archive.read(source)))
        for name in _imported(node)
    }

    foreign = {
        name
        for name in names
        if not name.startswith(SHARED) and name.partition(".")[0] not in sys.stdlib_module_names
    }
    assert foreign == set()
    assert not any("/tests/" in name or "/services/" in name for name in archive.namelist())


def test_the_digest_is_that_of_the_agent_file() -> None:
    assert image.agent_digest() == hashlib.sha256(image.agent_source()).hexdigest()


def _imported(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    return [node.module or ""] if isinstance(node, ast.ImportFrom) else []
