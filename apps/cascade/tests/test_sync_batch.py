"""A cascade sync goes out after a change outside a transaction too, one per transaction."""

from unittest.mock import Mock

import pytest
from django.db import transaction
from django.utils import timezone

from apps.cascade import tasks
from apps.cascade.models import CascadeAgent
from apps.cascade.tests.conftest import instance_on
from apps.protocols.models import ProtocolInstance
from apps.servers.tests.factories import ServerFactory

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def delay(monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock()
    monkeypatch.setattr(tasks.sync, "delay", mock)
    return mock


def agent_instance() -> ProtocolInstance:
    """An AmneziaWG on a server whose cascade agent is installed."""
    server = ServerFactory()
    CascadeAgent.objects.create(server=server, installed_at=timezone.now())
    return instance_on(server, "amnezia-awg2", subnet="10.8.1.0/24")


def test_a_save_outside_a_transaction_syncs_its_server(delay: Mock) -> None:
    instance = agent_instance()
    delay.reset_mock()  # the setup runs outside a transaction too

    instance.subnet = "10.8.2.0/24"
    instance.save(update_fields=["subnet"])

    delay.assert_called_once_with([instance.server_id])


def test_a_transaction_syncs_all_its_servers_once(delay: Mock) -> None:
    first, second = agent_instance(), agent_instance()
    delay.reset_mock()

    with transaction.atomic():
        first.subnet = "10.8.2.0/24"
        first.save(update_fields=["subnet"])
        second.subnet = "10.8.3.0/24"
        second.save(update_fields=["subnet"])

    delay.assert_called_once_with(sorted([first.server_id, second.server_id]))


def test_a_rolled_back_transaction_syncs_nothing(delay: Mock) -> None:
    instance = agent_instance()
    delay.reset_mock()  # the setup runs outside a transaction too

    with pytest.raises(RuntimeError), transaction.atomic():
        instance.subnet = "10.8.2.0/24"
        instance.save(update_fields=["subnet"])
        raise RuntimeError

    delay.assert_not_called()
