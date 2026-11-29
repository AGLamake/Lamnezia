"""The staff alarm about a relay resolver that stays failed or missing in the image."""

import json
from datetime import timedelta
from typing import Any

import pytest
from django.utils import translation

from apps.notifications.events import EVENTS as EVENT_TYPES
from apps.notifications.events import Event
from apps.notifications.models import Notification, Trouble
from apps.notifications.tests.factories import ChannelFactory
from apps.relays.models import Relay
from apps.relays.services.monitor import STATE_PATH
from apps.relays.services.resolver_alarm import DELAY
from apps.relays.tests.fake_relay import FakeRelayServer
from apps.relays.tests.test_monitor import AT, NOW, Clock, monitor, relay, write_state

pytestmark = pytest.mark.django_db

__all__ = ["relay"]


@pytest.fixture(autouse=True)
def channel() -> None:
    ChannelFactory(events=[Event.RELAY_RESOLVER_FAILED, Event.RELAY_RESOLVER_WORKS])


def told(event: Event) -> list[dict[str, Any]]:
    return [notice.data for notice in Notification.objects.filter(event=event).order_by("pk")]


class Readings:
    """Readings of the relay state, each `step` after the last, with the resolver given."""

    def __init__(self, relay: Relay, fake: FakeRelayServer) -> None:
        self.relay, self._fake = relay, fake
        self.clock = Clock()

    def read(self, status: str, error: str = "", step: timedelta = timedelta(minutes=1)) -> Relay:
        self.clock.now += step
        at = AT + int((self.clock.now - NOW).total_seconds())
        write_state(self._fake, at=at)
        state = json.loads(self._fake.files[STATE_PATH])
        state["resolver"] = {"status": status, "error": error, "lookup_error": ""}
        self._fake.files[STATE_PATH] = json.dumps(state).encode()
        self.relay.refresh_from_db()
        monitor(self._fake, self.clock).poll(self.relay)
        self.relay.refresh_from_db()
        return self.relay


@pytest.fixture
def readings(relay: Relay, relay_fake: FakeRelayServer) -> Readings:
    return Readings(relay, relay_fake)


def test_a_short_failure_is_not_told(readings: Readings) -> None:
    first = readings.read("failed", "resolver stopped with code 1").resolver_failing_since

    relay = readings.read("running", step=DELAY - timedelta(seconds=1))

    assert first is not None and relay.resolver_failing_since is None
    assert told(Event.RELAY_RESOLVER_FAILED) == told(Event.RELAY_RESOLVER_WORKS) == []


def test_a_lasting_failure_is_told_once_and_its_end_once(readings: Readings) -> None:
    since = readings.read("failed", "resolver stopped with code 1").resolver_failing_since
    assert since is not None
    readings.read("failed", "resolver stopped with code 1", step=DELAY)
    readings.read("failed", "resolver stopped with code 1")

    readings.read("running")
    readings.read("running")

    data = {"relay": readings.relay.server.name, "host": readings.relay.server.host}
    assert told(Event.RELAY_RESOLVER_FAILED) == [
        {**data, "since": since.isoformat(), "error": "resolver stopped with code 1"}
    ]
    assert told(Event.RELAY_RESOLVER_WORKS) == [{**data, "since": since.isoformat()}]
    assert not Trouble.objects.exists()


def test_a_missing_resolver_is_told_in_the_reader_language(readings: Readings) -> None:
    readings.read("missing")
    readings.read("missing", step=DELAY)

    (data,) = told(Event.RELAY_RESOLVER_FAILED)
    assert data["error"] == "unbound is not in the relay image"
    with translation.override("ru"):
        _title, text = EVENT_TYPES[Event.RELAY_RESOLVER_FAILED].render(data)
    assert "unbound is not in the relay image" not in text


def test_a_resolver_turned_off_ends_the_failure(readings: Readings) -> None:
    readings.read("missing")
    readings.read("missing", step=DELAY)

    readings.read("off")

    assert len(told(Event.RELAY_RESOLVER_WORKS)) == 1


def test_a_deleted_relay_forgets_its_failure(readings: Readings, relay: Relay) -> None:
    readings.read("missing")
    readings.read("missing", step=DELAY)

    relay.delete()

    assert not Trouble.objects.exists()
