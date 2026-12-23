"""The cascade card on the server page: who sees it, what it shows, and its buttons."""

from collections.abc import Callable

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.accounts.tests.factories import UserFactory
from apps.cascade.models import CascadeAgent
from apps.cascade.services.deployment import INSTALL_KIND
from apps.cascade.services.image import IMAGE_VERSION
from apps.operations.models import Operation
from apps.servers.models import Server

pytestmark = pytest.mark.django_db


def card(client: Client, server: Server) -> str:
    page = client.get(reverse("servers:detail", args=[server.pk])).content.decode()
    if 'id="cascade"' not in page:
        return ""
    return page.split('id="cascade"', 1)[1].split("</details>", 1)[0]


def test_an_administrator_installs_from_the_card(
    client: Client, server: Server, admin: User
) -> None:
    client.force_login(admin)
    assert "not installed" in card(client, server)

    response = client.post(reverse("cascade:install", args=[server.pk]), {"confirmed": ["blog"]})

    operation = Operation.objects.get(kind=INSTALL_KIND)
    assert response["Location"] == reverse("operations:detail", args=[operation.pk])
    assert operation.params == {"server_id": server.pk, "confirmed": ["blog"]}


def test_the_card_lists_the_containers_to_confirm(
    client: Client, server: Server, admin: User
) -> None:
    CascadeAgent.objects.create(server=server, foreign=["blog"])
    client.force_login(admin)

    text = card(client, server)

    assert 'name="confirmed" value="blog"' in text
    assert "Install anyway" in text


def test_the_card_shows_the_state_of_the_agent(client: Client, server: Server, admin: User) -> None:
    now = timezone.now()
    CascadeAgent.objects.create(
        server=server,
        installed_at=now,
        image_version=IMAGE_VERSION,
        synced_at=now,
        read_at=now,
        mismatch={"changed": ["config.json"]},
        health={
            "guard": False,
            "error": "nft failed",
            "entries": [{"container": "amnezia-awg2", "attached": False, "error": "gone"}],
            "exits": [
                {"name": "Frankfurt", "alive": False, "udp": False},
                {"name": "Oslo", "alive": True, "udp": False},
            ],
        },
    )
    client.force_login(admin)

    text = card(client, server)

    for part in ("has errors", "config.json", "leak guard", "nft failed", "gone", "Frankfurt"):
        assert part in text
    assert "Oslo: works, but does not carry UDP" in text


def test_an_update_without_an_agent_goes_back_with_a_message(
    client: Client, server: Server, admin: User
) -> None:
    client.force_login(admin)

    response = client.post(reverse("cascade:update", args=[server.pk]), follow=True)

    assert "The cascade agent is not on the server." in response.content.decode()
    assert not Operation.objects.exists()


def test_a_server_owner_neither_sees_nor_runs_the_cascade(client: Client, server: Server) -> None:
    owner = UserFactory(role=Role.OWNER)
    server.moderators.add(owner)
    client.force_login(owner)

    assert card(client, server) == ""
    response = client.post(reverse("cascade:install", args=[server.pk]))

    assert response.status_code in {403, 404}
    assert not CascadeAgent.objects.exists()


def test_the_dashboard_names_a_cascade_that_is_not_read(
    client: Client, server: Server, admin: User, run: Callable[..., Operation]
) -> None:
    run(INSTALL_KIND)
    CascadeAgent.objects.update(read_error="stale")
    client.force_login(admin)

    page = client.get(reverse("dashboard:index")).content.decode()

    assert f"Cascade on {server.name}" in page
