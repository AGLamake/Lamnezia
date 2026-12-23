"""Network lists in the cascade rules: their networks, their update and the sync of the agents."""

from typing import Any

import pytest
from django.db.models import ProtectedError
from django.utils import timezone

from apps.cascade.errors import CascadeError
from apps.cascade.models import CascadeAgent, CascadeRule, RuleAction, RuleList
from apps.cascade.receivers import SyncBatch
from apps.cascade.services import lists as cascade_lists
from apps.cascade.services.config import CascadePlan
from apps.netlists.models import ListKind, NetworkList
from apps.netlists.services.lists import discard_unused
from apps.netlists.services.update import ListUpdate
from apps.netlists.tasks import update
from apps.notifications.events import Event
from apps.notifications.services.channels import DeliveryError, HttpClient
from apps.protocols.tests.awg_case import OnCommit
from apps.servers.models import Server

pytestmark = pytest.mark.django_db


@pytest.fixture
def bodies(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """What each address answers; another one does not answer."""
    found: dict[str, bytes] = {}

    def get(self: HttpClient, url: str, *, limit: int) -> bytes:
        if url not in found:
            raise DeliveryError("offline", retryable=True)
        return found[url]

    monkeypatch.setattr(HttpClient, "get", get)
    return found


@pytest.fixture
def country() -> NetworkList:
    return NetworkList.objects.create(kind=ListKind.COUNTRY, code="RU")


def rule_with(server: Server, *lists: NetworkList, networks: tuple[str, ...] = ()) -> CascadeRule:
    rule = CascadeRule.objects.create(
        server=server, action=RuleAction.DIRECT, everywhere=False, networks=list(networks)
    )
    for network_list in lists:
        RuleList.objects.create(rule=rule, network_list=network_list)
    return rule


def synced(callbacks: list[Any]) -> list[set[int]]:
    return [callback.servers for callback in callbacks if isinstance(callback, SyncBatch)]


def test_the_lists_and_the_own_networks_of_a_rule_make_one_file(server: Server) -> None:
    first = NetworkList.objects.create(kind=ListKind.ASN, code="1", networks="5.8.0.0/16\n", size=1)
    second = NetworkList.objects.create(
        kind=ListKind.OWN, name="b", networks="5.9.0.0/16\n", size=1
    )
    rule = rule_with(server, first, second, networks=("198.51.100.0/24",))

    text = CascadePlan.of(server).files[f"networks-{rule.pk}.txt"].decode()

    assert text.split() == ["5.8.0.0/15", "198.51.100.0/24"]


def test_a_rule_waits_for_a_list_without_networks(server: Server, country: NetworkList) -> None:
    rule_with(server, country, networks=("198.51.100.0/24",))

    with pytest.raises(CascadeError, match="RU has no networks yet"):
        CascadePlan.of(server)


def test_a_list_added_to_a_rule_is_downloaded_at_once_and_goes_to_the_agent(
    server: Server,
    country: NetworkList,
    bodies: dict[str, bytes],
    django_capture_on_commit_callbacks: OnCommit,
) -> None:
    bodies[country.source_url] = b"# RU\n5.8.0.0/16\n"

    with django_capture_on_commit_callbacks() as added:
        rule = rule_with(server, country)
    CascadeAgent.objects.create(server=server, installed_at=timezone.now())
    with django_capture_on_commit_callbacks() as downloaded:
        update()

    assert update.delay in added
    assert synced(downloaded) == [{server.pk}]
    assert CascadePlan.of(server).files[f"networks-{rule.pk}.txt"] == b"5.8.0.0/16\n"


def test_saved_own_networks_go_to_the_agent(
    server: Server, django_capture_on_commit_callbacks: OnCommit
) -> None:
    own = NetworkList.objects.create(kind=ListKind.OWN, name="a", networks="5.8.0.0/16\n", size=1)
    rule_with(server, own)
    CascadeAgent.objects.create(server=server, installed_at=timezone.now())
    own.networks = "5.9.0.0/16\n"

    with django_capture_on_commit_callbacks() as callbacks:
        own.save()

    assert synced(callbacks) == [{server.pk}]


def test_only_lists_in_use_are_downloaded(server: Server, country: NetworkList) -> None:
    run = ListUpdate.from_settings(timezone.now())
    own = NetworkList.objects.create(kind=ListKind.OWN, name="a", networks="5.8.0.0/16\n", size=1)
    assert not run.due().exists()

    rule_with(server, country, own)

    assert list(run.due()) == [country]


def test_the_administrators_hear_of_a_stale_list_once_for_a_server(
    server: Server,
    country: NetworkList,
    bodies: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any], str]] = []
    monkeypatch.setattr(
        cascade_lists, "emit", lambda event, data, *, key: calls.append((event, data, key))
    )
    rule_with(server, country)
    rule_with(server, country)

    update()

    ((event, data, key),) = calls
    assert event == Event.CASCADE_LIST_STALE
    assert (data["server"], data["source"], data["days"]) == (server.name, "RU", 1)
    assert key.startswith(f"cascade_list_stale:{server.pk}:{country.pk}:")


def test_a_list_of_a_rule_is_not_deleted(server: Server) -> None:
    used = NetworkList.objects.create(kind=ListKind.URL, url="https://lists.example/a")
    rule_with(server, used)

    discard_unused(used.pk)
    with pytest.raises(ProtectedError):
        used.delete()

    assert NetworkList.objects.filter(pk=used.pk).exists()
