"""The page of all exits: their state on each server and the check button."""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditEvent
from apps.cascade.models import CascadeRule, Exit, ExitDay, LimitAction, RuleAction, RuleExit
from apps.cascade.services.exit_usage import GIGABYTE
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
    staff: Client, server: Server, oslo: Exit, health: dict[str, Any], text: str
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


@pytest.mark.parametrize(
    ("health", "text"),
    [
        ({"speed": 12.34}, "12.3 of 20 Mbit/s"),
        ({"limiting": "policed"}, "the speed limit works roughly"),
        ({"limiting": "failed"}, "the speed limit does not work"),
    ],
    ids=["load", "policed", "failed"],
)
def test_the_load_and_the_speed_limit(
    staff: Client, server: Server, oslo: Exit, health: dict[str, Any], text: str
) -> None:
    Exit.objects.filter(pk=oslo.pk).update(speed_limit=20)
    way = ExitHealth("Oslo", alive=True, number=oslo.pk, **health)
    installed(server, health=CascadeHealth(guard=True, exits=(way,)).to_dict())
    assert text in staff.get(reverse("cascade:exits")).content.decode()


@pytest.mark.parametrize(
    ("action", "text"),
    [
        (LimitAction.SWITCH_OFF, "switched off by the limit"),
        (LimitAction.NOTIFY, "the traffic is used up"),
    ],
)
def test_the_traffic_of_the_month(staff: Client, oslo: Exit, action: str, text: str) -> None:
    Exit.objects.filter(pk=oslo.pk).update(monthly_limit=2 * GIGABYTE, limit_action=action)
    today = timezone.localdate()
    ExitDay.objects.create(exit=oslo, day=today - timedelta(days=40), used=GIGABYTE)
    day = ExitDay.objects.create(exit=oslo, day=today, used=GIGABYTE)
    body = staff.get(reverse("cascade:exits")).content.decode()
    assert "1.0\xa0GB / 2.0\xa0GB" in body and text not in body

    ExitDay.objects.filter(pk=day.pk).update(used=2 * GIGABYTE)
    assert text in staff.get(reverse("cascade:exits")).content.decode()


def test_the_limits_are_saved_and_can_be_cleared(staff: Client, oslo: Exit) -> None:
    address = reverse("cascade:exit-limits", args=[oslo.pk])
    fields = {"limit_day": 5, "limit_action": "notify"}
    answer = staff.post(address, {**fields, "monthly_limit": "1.5", "speed_limit": 100})
    assert answer.status_code == 302
    oslo.refresh_from_db()
    assert (oslo.monthly_limit, oslo.limit_day, oslo.speed_limit) == (3 * GIGABYTE // 2, 5, 100)
    assert oslo.limit_action == LimitAction.NOTIFY
    assert AuditEvent.objects.filter(action="cascade.exit_limits").exists()
    assert "1.5" in staff.get(address).content.decode()

    staff.post(address, fields)
    oslo.refresh_from_db()
    assert oslo.monthly_limit is None and oslo.speed_limit is None


@pytest.mark.parametrize(
    "wrong", [{"limit_day": 29}, {"speed_limit": 0}, {"speed_limit": 100_001}, {"monthly_limit": 0}]
)
def test_wrong_limits_are_not_saved(staff: Client, oslo: Exit, wrong: dict[str, int]) -> None:
    fields = {"limit_day": 1, "limit_action": "notify", **wrong}
    answer = staff.post(reverse("cascade:exit-limits", args=[oslo.pk]), fields)
    assert list(answer.context["form"].errors) == list(wrong)


def test_a_client_cannot_change_the_limits(client: Client, oslo: Exit) -> None:
    client.force_login(UserFactory())
    assert client.post(reverse("cascade:exit-limits", args=[oslo.pk])).status_code == 403
