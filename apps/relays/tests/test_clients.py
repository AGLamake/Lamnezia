"""The client interface of a split group: its state in the panel, the pages that show it and the
pair of notifications."""

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.dashboard.services.attention import Attention
from apps.groups.models import GroupRouting, ServerGroup
from apps.groups.tests.conftest import LEADER_HOST
from apps.notifications.events import Event
from apps.notifications.tests.factories import ChannelFactory
from apps.relays.models import Relay
from apps.relays.services.health import RelayHealth
from apps.relays.services.image import IMAGE_VERSION, agent_digest
from apps.relays.tests.fake_relay import FakeRelayServer
from apps.relays.tests.test_health import PORT, reading
from apps.relays.tests.test_monitor import (
    AT,
    NOW,
    Clock,
    monitor,
    told,
    write_state,
)

SPLIT = {"routing": "split", "mode": "split"}
UP = SPLIT | {"client_alive": True, "restored_at": None}
DOWN = SPLIT | {"client_alive": False, "restored_at": None}
EMERGENCY = DOWN | {"mode": "forward"}


def group_of(split: dict[str, Any]) -> Any:
    return reading(split=split).groups[PORT]


def test_the_state_of_the_client_interface_is_kept() -> None:
    health = reading(split=UP | {"restored_at": AT - 5})

    stored = RelayHealth.load(health.to_dict())

    assert stored is not None
    assert stored.groups[PORT].client_alive is True
    assert stored.groups[PORT].restored_at == AT - 5


@pytest.mark.parametrize(
    ("split", "refuses", "unknown"),
    [
        (UP, False, False),
        (DOWN, True, False),
        (SPLIT, False, True),  # an older agent tells nothing of the interface
        (EMERGENCY, False, False),  # the clients are forwarded past the interface
        ({}, False, False),  # a forwarded group has no client interface
    ],
)
def test_what_the_interface_means_for_the_clients(
    split: dict[str, Any], refuses: bool, unknown: bool
) -> None:
    group = group_of(split)

    assert group.refuses_clients is refuses
    assert group.clients_unknown is unknown


@pytest.fixture
def channel() -> None:
    ChannelFactory(events=[Event.RELAY_CLIENTS_REFUSED, Event.RELAY_CLIENTS_ACCEPTED])


@pytest.fixture
def split_group(relayed: ServerGroup) -> ServerGroup:
    relayed.routing = GroupRouting.SPLIT
    relayed.save(update_fields=["routing"])
    return relayed


@pytest.fixture
def relay(split_group: ServerGroup, relay_fake: FakeRelayServer) -> Relay:
    relay_fake.state = "running"
    assert split_group.relay is not None
    return Relay.objects.create(
        server=split_group.relay,
        installed_at=timezone.now(),
        image_version=IMAGE_VERSION,
        agent_digest=agent_digest(),
    )


def polls(relay: Relay, fake: FakeRelayServer, *states: dict[str, Any]) -> None:
    """One reading a minute with each of `states` of the split group."""
    clock = Clock()
    watch = monitor(fake, clock)
    for number, split in enumerate(states):
        write_state(fake, at=AT + 60 * number, split=split, active=LEADER_HOST)
        clock.now = NOW.fromtimestamp(AT + 60 * number, NOW.tzinfo)
        relay.refresh_from_db()
        watch.poll(relay)


@pytest.mark.django_db
@pytest.mark.usefixtures("channel")
def test_a_refusal_and_its_end_are_told_once_each(
    relay: Relay, relay_fake: FakeRelayServer
) -> None:
    group = relay.server.relayed_groups.get().name

    polls(relay, relay_fake, UP, DOWN, DOWN, UP | {"restored_at": AT + 170}, UP)

    about = {"group": group, "relay": relay.server.name}
    assert told(Event.RELAY_CLIENTS_REFUSED) == [about]
    assert told(Event.RELAY_CLIENTS_ACCEPTED) == [about]


@pytest.mark.django_db
@pytest.mark.usefixtures("channel")
def test_a_restoration_between_two_readings_is_told_once(
    relay: Relay, relay_fake: FakeRelayServer
) -> None:
    restored = UP | {"restored_at": AT + 30}

    polls(relay, relay_fake, UP, restored, restored)

    assert told(Event.RELAY_CLIENTS_REFUSED) == []
    assert len(told(Event.RELAY_CLIENTS_ACCEPTED)) == 1


@pytest.mark.django_db
@pytest.mark.usefixtures("channel")
def test_the_emergency_forward_takes_clients_again(
    relay: Relay, relay_fake: FakeRelayServer
) -> None:
    polls(relay, relay_fake, DOWN, EMERGENCY)

    assert len(told(Event.RELAY_CLIENTS_REFUSED)) == 1
    assert len(told(Event.RELAY_CLIENTS_ACCEPTED)) == 1


@pytest.mark.django_db
@pytest.mark.usefixtures("channel")
def test_a_group_moved_to_forwarding_takes_clients_again(
    relay: Relay, relay_fake: FakeRelayServer
) -> None:
    polls(relay, relay_fake, DOWN, {})

    assert len(told(Event.RELAY_CLIENTS_ACCEPTED)) == 1


@pytest.mark.django_db
@pytest.mark.usefixtures("channel")
def test_an_older_agent_tells_nothing_of_clients(relay: Relay, relay_fake: FakeRelayServer) -> None:
    polls(relay, relay_fake, SPLIT, SPLIT, DOWN, SPLIT)

    assert len(told(Event.RELAY_CLIENTS_REFUSED)) == 1
    assert told(Event.RELAY_CLIENTS_ACCEPTED) == []


@pytest.fixture
def browser(client: Client, admin: User) -> Client:
    client.force_login(admin)
    return client


def pages(browser: Client, relay: Relay) -> tuple[str, str]:
    group = relay.server.relayed_groups.get()
    card = browser.get(reverse("servers:detail", args=[relay.server_id]))
    detail = browser.get(reverse("groups:detail", args=[group.pk]))
    return card.content.decode(), detail.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("split", "text"),
    [
        (UP, "takes clients"),
        (DOWN, "takes no clients"),
        (SPLIT, "client interface unknown: update the relay"),
    ],
)
def test_the_pages_show_the_client_interface(
    browser: Client,
    relay: Relay,
    relay_fake: FakeRelayServer,
    split: dict[str, Any],
    text: str,
) -> None:
    polls(relay, relay_fake, split)

    card, detail = pages(browser, relay)

    assert text in card
    assert text in detail


@pytest.mark.django_db
def test_a_relay_that_takes_no_clients_needs_attention(
    admin: User, relay: Relay, relay_fake: FakeRelayServer
) -> None:
    group = relay.server.relayed_groups.get()
    polls(relay, relay_fake, DOWN)

    attention = Attention(admin)

    assert [notice.key for notice in attention.notices() if str(group.pk) in notice.key] == [
        f"group-clients:{group.pk}"
    ]
    assert attention.group_problems == 1
    relay.refresh_from_db()
    assert relay.refuses_clients


def test_a_stored_reading_of_an_older_panel_has_no_client_state() -> None:
    data = reading(split=UP).to_dict()
    del data["groups"][0]["client_alive"], data["groups"][0]["restored_at"]

    stored = RelayHealth.load(data)

    assert stored is not None
    assert stored.groups[PORT].clients_unknown
