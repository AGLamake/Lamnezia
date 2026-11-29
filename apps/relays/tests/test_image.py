"""The guard on IMAGE_VERSION: the relay image cannot change without raising it."""

import hashlib

from apps.relays.services import image
from apps.relays.services.container import RelayContainer

# The image the version below stands for. When this test fails, raise IMAGE_VERSION in
# apps/relays/services/image.py (relays need a reinstall), then put the new digest and version here.
GUARDED = (2, "2037e0aa76efd0d3c2776dc0719ad7b957fbcd9b0ccee841b589c7c16ba78572")


def built_image() -> str:
    """SHA-256 of the relay Dockerfile and its `docker run` arguments."""
    run = RelayContainer._run_arguments([5542])
    text = image.dockerfile().replace("\r\n", "\n") + "\n".join(run)
    return hashlib.sha256(text.encode()).hexdigest()


def test_the_image_does_not_change_without_its_version() -> None:
    assert (image.IMAGE_VERSION, built_image()) == GUARDED
