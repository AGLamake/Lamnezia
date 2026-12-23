"""The page of all exits: their state on each server and the check button."""

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.cascade.models import CascadeRule, Exit, RuleAction, RuleExit
from apps.cascade.services.health import CascadeHealth, ExitHealth
from apps.cascade.tasks import monitor_agent
from apps.cascade.tests.conftest import socks_exit
from apps.cascade.tests.exit_case import installed
from apps.servers.models import Server

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff(client: Client, admin: User) -> Client:
    client.force_login(admin)
    return client


@pytest.fixture
def oslo(server: Server) -> Exit:
    way = socks_exit("Oslo")
    rule = CascadeRule.objects.create(server=server, action=RuleAction.EXITS)
    RuleExit.objects.create(rule=rule, exit=way)
    return way


@pytest.mark.parametrize(
    ("health", "text"),
    [
        ({"alive": True}, "works"),
        ({"alive": True, "udp": False}, "works, but does not carry UDP"),
        ({"alive": False}, "does not work"),
        ({"alive": False, "checked": False}, "not checked yet"),
    ],
    ids=["works", "no-udp", "down", "new"],
)
def test_the_state_on_each_server(
    staff: Client, server: Server, oslo: Exit, health: dict[str, bool], text: str
) -> None:
    state = CascadeHealth(guard=True, exits=(ExitHealth("Oslo", number=oslo.pk, **health),))
    installed(server, health=state.to_dict())
    body = staff.get(reverse("cascade:exits")).content.decode()
    assert f">{text}</span>" in body
    assert f"{server.name}, rule 1" in body


def test_an_exit_no_rule_uses(staff: Client) -> None:
    assert "There are no exits yet." in staff.get(reverse("cascade:exits")).content.decode()
    socks_exit("Bergen")
    assert "No rule uses the exit" in staff.get(reverse("cascade:exits")).content.decode()


def test_the_check_asks_the_servers_of_the_exit(
    staff: Client, server: Server, oslo: Exit, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = installed(server)
    asked: list[int] = []
    monkeypatch.setattr(monitor_agent, "delay", asked.append)
    staff.post(reverse("cascade:exit-check", args=[oslo.pk]))
    staff.post(reverse("cascade:exit-check", args=[socks_exit("Bergen").pk]))
    assert asked == [agent.pk]


def test_health_kept_by_an_older_panel_still_reads() -> None:
    old = {"guard": True, "error": "", "entries": [], "exits": [{"name": "Oslo", "alive": True}]}
    state = CascadeHealth.load(old)
    assert state is not None
    assert state.exits[0].checked
