"""The button that restarts the relay container and waits for its agent."""

import json
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditEvent
from apps.groups.models import ServerGroup
from apps.operations.models import Operation, OperationStatus
from apps.relays.errors import RelayErrorCode
from apps.relays.models import Relay
from apps.relays.services.deployment import RESTART_KIND
from apps.relays.services.monitor import STATE_PATH
from apps.relays.tests.fake_relay import FakeRelayServer

pytestmark = pytest.mark.django_db


class FakeTime:
    """The clock of `waiting`: a pause moves it forward at once."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def waiting_time(monkeypatch: pytest.MonkeyPatch) -> FakeTime:
    fake = FakeTime()
    monkeypatch.setattr("apps.operations.services.waiting.time", fake)
    return fake


@pytest.fixture
def relay(relayed: ServerGroup, relay_fake: FakeRelayServer) -> Relay:
    relay_fake.state = "running"
    assert relayed.relay is not None
    return Relay.objects.create(server=relayed.relay, installed_at=timezone.now())


def state(at: int, **group: Any) -> bytes:
    return json.dumps(
        {
            "version": 1,
            "updated_at": at,
            "groups": [
                {
                    "port": 51820,
                    "active": None,
                    "switched_at": None,
                    "backends": [],
                    "bytes_from_clients": 0,
                    "bytes_to_clients": 0,
                    **group,
                }
            ],
        }
    ).encode()


def agent_writes(fake: FakeRelayServer, content: bytes) -> None:
    def write() -> None:
        fake.files[STATE_PATH] = content

    fake.on_restart = write


def press(client: Client, user: User, relay: Relay, capture: Any) -> Any:
    client.force_login(user)
    with capture(execute=True):
        return client.post(reverse("relays:restart", args=[relay.server_id]))


def operation() -> Operation:
    return Operation.objects.get(kind=RESTART_KIND)


def test_the_restart_waits_for_a_fresh_state(
    client: Client,
    admin: User,
    relay: Relay,
    relay_fake: FakeRelayServer,
    django_capture_on_commit_callbacks: Any,
) -> None:
    agent_writes(relay_fake, state(relay_fake.clock, client_alive=True))

    response = press(client, admin, relay, django_capture_on_commit_callbacks)

    assert response.url == reverse("operations:detail", args=[operation().pk])
    assert operation().status == OperationStatus.SUCCEEDED
    assert "restart" in relay_fake.docker_calls
    assert AuditEvent.objects.filter(action=RESTART_KIND).exists()


@pytest.mark.parametrize(
    ("age", "reported"),
    [(3600, {"client_alive": True}), (0, {"client_alive": False})],
    ids=["old state", "interface gone"],
)
def test_the_restart_fails_when_the_agent_is_not_back(  # noqa: PLR0913, PLR0917
    client: Client,
    admin: User,
    relay: Relay,
    relay_fake: FakeRelayServer,
    django_capture_on_commit_callbacks: Any,
    waiting_time: FakeTime,
    age: int,
    reported: dict[str, Any],
) -> None:
    agent_writes(relay_fake, state(relay_fake.clock - age, **reported))

    press(client, admin, relay, django_capture_on_commit_callbacks)

    assert operation().status == OperationStatus.FAILED
    assert operation().error_code == RelayErrorCode.NOT_BACK
    assert waiting_time.now >= 60


def test_a_moderator_cannot_restart(client: Client, relay: Relay) -> None:
    client.force_login(UserFactory(role=Role.MODERATOR))

    response = client.post(reverse("relays:restart", args=[relay.server_id]))

    assert response.status_code == 403
    assert not Operation.objects.filter(kind=RESTART_KIND).exists()


def test_the_card_offers_the_restart(client: Client, admin: User, relay: Relay) -> None:
    client.force_login(admin)

    page = client.get(reverse("servers:detail", args=[relay.server_id])).content.decode()

    assert reverse("relays:restart", args=[relay.server_id]) in page
