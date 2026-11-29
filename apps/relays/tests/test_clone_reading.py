"""The monitor reads the clone files back from the relay, for the copies of the leaders' keys."""

import pytest

from amnezia_core.awg import Peer
from amnezia_core.keys import KeyPair
from amnezia_core.relay import ClonePeers, clone_peers_file
from apps.groups.models import GroupRouting, ServerGroup
from apps.groups.tests.conftest import PORT
from apps.relays.models import Relay
from apps.relays.services.container import FOLDER
from apps.relays.tests.fake_relay import FakeRelayServer
from apps.relays.tests.test_monitor import Clock, monitor, relay, write_state

pytestmark = pytest.mark.django_db

__all__ = ["relay"]

CLONE_PATH = f"{FOLDER}/{clone_peers_file(PORT)}"


@pytest.fixture
def split(relayed: ServerGroup) -> None:
    ServerGroup.objects.filter(pk=relayed.pk).update(routing=GroupRouting.SPLIT)


def read(relay: Relay, fake: FakeRelayServer) -> dict[str, list[str]]:
    write_state(fake)
    monitor(fake, Clock()).poll(relay)
    relay.refresh_from_db()
    keys: dict[str, list[str]] = relay.clone_keys
    return keys


@pytest.mark.usefixtures("split")
def test_the_peers_of_a_clone_file_are_kept(relay: Relay, relay_fake: FakeRelayServer) -> None:
    key = KeyPair.generate().public_key
    relay_fake.files[CLONE_PATH] = ClonePeers((Peer(key, ("10.8.1.1/32",)),)).to_text().encode()

    assert read(relay, relay_fake) == {str(PORT): [key]}


@pytest.mark.usefixtures("split")
def test_a_clone_never_written_is_empty(relay: Relay, relay_fake: FakeRelayServer) -> None:
    assert read(relay, relay_fake) == {str(PORT): []}


@pytest.mark.usefixtures("split")
def test_a_clone_file_not_to_trust_is_left_unread(
    relay: Relay, relay_fake: FakeRelayServer
) -> None:
    relay_fake.files[CLONE_PATH] = b"[Peer]\nPublicKey = not-a-key\n"

    assert read(relay, relay_fake) == {}


def test_a_forwarded_group_has_no_clone_to_read(relay: Relay, relay_fake: FakeRelayServer) -> None:
    relay_fake.files[CLONE_PATH] = b"left from before"

    assert read(relay, relay_fake) == {}
