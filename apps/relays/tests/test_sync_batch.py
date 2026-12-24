"""A relay sync goes out after a change outside a transaction too, one per transaction."""

from unittest.mock import Mock

import pytest
from django.db import transaction
from django.utils import timezone

from apps.groups.models import ServerGroup
from apps.relays import tasks
from apps.relays.models import Relay
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def delay(monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock()
    monkeypatch.setattr(tasks.sync, "delay", mock)
    return mock


def installed(server: Server) -> Server:
    Relay.objects.create(server=server, installed_at=timezone.now())
    return server


def test_a_save_outside_a_transaction_syncs_its_relay(
    relayed: ServerGroup, relay_server: Server, delay: Mock
) -> None:
    installed(relay_server)

    relayed.port = 51820
    relayed.save(update_fields=["port"])

    delay.assert_called_once_with([relay_server.pk])


def test_a_transaction_syncs_all_its_relays_once(
    relayed: ServerGroup, relay_server: Server, delay: Mock
) -> None:
    installed(relay_server)
    other_relay = installed(ServerFactory())
    other = ServerGroup.objects.create(name="Other", port=40000, relay=other_relay)
    delay.reset_mock()  # the setup runs outside a transaction too

    with transaction.atomic():
        relayed.port = 51820
        relayed.save(update_fields=["port"])
        other.port = 40001
        other.save(update_fields=["port"])

    delay.assert_called_once_with(sorted([relay_server.pk, other_relay.pk]))


def test_a_rolled_back_transaction_syncs_nothing(
    relayed: ServerGroup, relay_server: Server, delay: Mock
) -> None:
    installed(relay_server)

    with pytest.raises(RuntimeError), transaction.atomic():
        relayed.port = 51820
        relayed.save(update_fields=["port"])
        raise RuntimeError

    delay.assert_not_called()
