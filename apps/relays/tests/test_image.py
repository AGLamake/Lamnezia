"""The guard on IMAGE_VERSION: the relay image cannot change without raising it."""

import hashlib
from typing import Any
from unittest.mock import Mock

from apps.protocols.services.agent_container import AgentContainer
from apps.relays.services import image
from apps.relays.services.container import FOLDER, NAME, RelayContainer

# The image the version below stands for. When this test fails, raise IMAGE_VERSION in
# apps/relays/services/image.py (relays need a reinstall), then put the new digest and version here.
GUARDED = (2, "50b1b00db527a8f7e84bbb9d3b10bf8a49878deddec83f7be14ede9ab561aa62")


def built_image() -> str:
    """SHA-256 of the relay Dockerfile and its `docker run` arguments."""
    nowhere: Any = Mock()
    container = AgentContainer(nowhere, nowhere, NAME, FOLDER)
    run = container.run_arguments(RelayContainer._options([5542]))
    text = image.dockerfile().replace("\r\n", "\n") + "\n".join(run)
    return hashlib.sha256(text.encode()).hexdigest()


def test_the_image_does_not_change_without_its_version() -> None:
    assert (image.IMAGE_VERSION, built_image()) == GUARDED
