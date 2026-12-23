"""Russian addresses of a server: the choice on its card and the rule it makes."""

from ipaddress import IPv4Network
from unittest.mock import Mock

import pytest
from django.test import Client
from django.urls import reverse

from amnezia_core.cascade import Action, OnFailure
from amnezia_core.cascade_files import networks_file, networks_text
from apps.accounts.models import User
from apps.cascade.models import (
    CascadeAgent,
    CascadeRule,
    Exit,
    ExitKind,
    FailurePolicy,
    RuleAction,
)
from apps.cascade.services.config import CascadePlan
from apps.cascade.services.ru_addresses import RuMode, ru_rules, set_ru_mode
from apps.cascade.services.warp_rules import WarpMode, apply_mode
from apps.cascade.tests.conftest import socks_exit
from apps.cascade.tests.exit_case import installed
from apps.cascade.tests.test_views import card
from apps.netlists.models import RIPE_DELEGATIONS_URL, ListFormat, NetworkList
from apps.netlists.services.lists import list_at
from apps.servers.models import Server

pytestmark = pytest.mark.django_db


@pytest.fixture
def page(client: Client, admin: User, server: Server) -> Client:
    installed(server)
    client.force_login(admin)
    return client


def choose(page: Client, server: Server, **data: object) -> None:
    response = page.post(reverse("cascade:ru-addresses", args=[server.pk]), data)
    assert response.status_code == 302


def downloaded() -> NetworkList:
    network_list = list_at(RIPE_DELEGATIONS_URL, ListFormat.RIPE)
    network_list.networks, network_list.size = "77.88.0.0/18\n", 1
    network_list.save()
    return network_list


def test_dropping_takes_the_list_of_split_routing(page: Client, server: Server) -> None:
    shared = downloaded()
    choose(page, server, mode="drop")
    rule = CascadeRule.objects.get()
    assert (rule.action, rule.everywhere, list(rule.lists.all())) == ("block", False, [shared])
    plan = CascadePlan.of(server)
    assert plan.config.rules[0].action == Action.BLOCK
    expected = networks_text([IPv4Network("77.88.0.0/18")]).encode()
    assert plan.files[networks_file(rule.pk)] == expected


def test_the_rule_goes_first_and_stays_one(page: Client, server: Server) -> None:
    other = CascadeRule.objects.create(server=server, action=RuleAction.DIRECT, position=1)
    way = socks_exit("Oslo")
    choose(page, server, mode="drop")
    choose(page, server, mode="exit", way=way.pk)
    downloaded()
    first, second = CascadeRule.objects.order_by("position")
    assert second == other
    assert (first.action, first.on_failure) == (RuleAction.EXITS, FailurePolicy.BLOCK)
    assert [step.exit for step in first.steps.all()] == [way]
    assert CascadePlan.of(server).config.rules[0].on_failure == OnFailure.BLOCK


def test_as_usual_removes_the_rule_and_the_unused_list(page: Client, server: Server) -> None:
    choose(page, server, mode="drop")
    choose(page, server, mode="as_is")
    assert not CascadeRule.objects.exists()
    assert not NetworkList.objects.exists()


def test_a_rule_with_more_networks_is_not_taken_over(server: Server, admin: User) -> None:
    set_ru_mode(server, RuMode.DROP, None, user=admin)
    CascadeRule.objects.update(networks=["1.1.1.0/24"])
    assert ru_rules(server.pk) == []
    set_ru_mode(server, RuMode.AS_IS, None, user=admin)
    assert CascadeRule.objects.count() == 1


def test_a_rule_with_domains_too_is_not_taken_over(server: Server, admin: User) -> None:
    set_ru_mode(server, RuMode.DROP, None, user=admin)
    CascadeRule.objects.update(domains=["example.org"])
    assert ru_rules(server.pk) == []


def test_an_exit_must_be_named(page: Client, server: Server) -> None:
    choose(page, server, mode="exit")
    assert not CascadeRule.objects.exists()


def test_nothing_is_chosen_without_the_agent(client: Client, admin: User, server: Server) -> None:
    client.force_login(admin)
    choose(client, server, mode="drop")
    assert not CascadeAgent.objects.exists()
    assert not CascadeRule.objects.exists()


def test_the_card_warns_about_dropping_and_about_rules_above(page: Client, server: Server) -> None:
    choose(page, server, mode="drop")
    text = card(page, server)
    assert "Russian addresses are dropped" in text
    assert "is not downloaded yet" in text
    CascadeRule.objects.filter(pk=CascadeRule.objects.get().pk).update(position=2)
    CascadeRule.objects.create(server=server, action=RuleAction.DIRECT, position=1)
    assert "The rule for Russian addresses is number 2" in card(page, server)


def test_all_traffic_through_warp_leaves_the_russian_addresses_dropped(
    server: Server, admin: User
) -> None:
    set_ru_mode(server, RuMode.DROP, None, user=admin)
    way = Exit.objects.create(name="WARP", kind=ExitKind.WARP, server=server)
    apply_mode(way, server.pk, WarpMode.ALL, Mock(user=admin))
    first, second = CascadeRule.objects.order_by("position")
    assert first == ru_rules(server.pk)[0]
    assert second.everywhere
