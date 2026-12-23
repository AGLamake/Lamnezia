"""The files the panel makes for the agent of a server from its protocols, exits and rules."""

import json

import pytest
from django.db import connection

from amnezia_core.cascade import CascadeConfig
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeRule, Exit, RuleAction, RuleExit
from apps.cascade.services.config import CascadePlan
from apps.cascade.services.mismatch import CascadeMismatch
from apps.cascade.tests.conftest import instance_on, socks_exit
from apps.servers.models import Server

pytestmark = pytest.mark.django_db


def through(server: Server, *exits: Exit, **fields: object) -> CascadeRule:
    rule = CascadeRule.objects.create(server=server, action=RuleAction.EXITS, **fields)
    for position, way in enumerate(exits):
        RuleExit.objects.create(rule=rule, exit=way, position=position)
    return rule


def test_entries_are_the_wireguard_containers_still_on_the_server(server: Server) -> None:
    instance_on(server, "amnezia-wireguard", subnet="10.8.3.0/24")
    instance_on(server, "amnezia-xray", subnet="")

    entries = CascadePlan.of(server).config.entries

    assert [(entry.number, entry.container, str(entry.subnet)) for entry in entries] == [
        (1, "amnezia-awg2", "10.8.1.0/24"),
        (3, "amnezia-wireguard", "10.8.3.0/24"),
    ]


def test_only_the_exits_of_the_server_rules_are_written_in_the_order_of_the_rule(
    server: Server,
) -> None:
    second, first, _unused = socks_exit("b"), socks_exit("a"), socks_exit("c")
    rule = through(server, first, second, on_failure="next")

    config = CascadePlan.of(server).config

    assert {way.number for way in config.exits} == {first.pk, second.pk}
    assert config.rules[0].number == rule.pk
    assert config.rules[0].exits == (first.pk, second.pk)
    assert CascadeConfig.from_json(config.to_json()) == config


def test_own_networks_go_to_a_file_of_the_rule(server: Server) -> None:
    rule = CascadeRule.objects.create(
        server=server, action=RuleAction.BLOCK, everywhere=False, networks=["198.51.100.0/24"]
    )

    files = CascadePlan.of(server).files

    assert files[f"networks-{rule.pk}.txt"].decode().split() == ["198.51.100.0/24"]
    assert json.loads(files["config.json"])["rules"][0]["networks"] is True


@pytest.mark.parametrize("networks", [[], ["not a network"]])
def test_a_rule_the_agent_would_not_take_is_an_error(server: Server, networks: list[str]) -> None:
    CascadeRule.objects.create(
        server=server, action=RuleAction.DIRECT, everywhere=False, networks=networks
    )

    with pytest.raises(CascadeError) as caught:
        CascadePlan.of(server)

    assert caught.value.code == CascadeErrorCode.BAD_CONFIG


def test_the_digest_follows_the_settings(server: Server) -> None:
    way = socks_exit("a")
    through(server, way)
    before = CascadePlan.of(server).digest

    assert CascadePlan.of(server).digest == before
    way.enabled = False
    way.save()
    assert CascadePlan.of(server).digest != before


def test_the_password_of_an_exit_is_encrypted_in_the_database(server: Server) -> None:
    socks_exit("a")
    with connection.cursor() as cursor:
        cursor.execute("SELECT settings FROM cascade_exit")
        assert "s3cret" not in str(cursor.fetchone()[0])


def test_a_mismatch_names_changed_missing_and_foreign_files() -> None:
    wanted = {"config.json": b"a", "networks-1.txt": b"b"}
    found = CascadeMismatch.of(wanted, {"config.json": "other", "networks-2.txt": "x"})

    assert found == CascadeMismatch(("config.json",), ("networks-1.txt",), ("networks-2.txt",))
    assert CascadeMismatch.load(found.to_dict()) == found
    assert not CascadeMismatch.load({})


def test_the_domains_of_a_rule_go_to_a_file_of_their_own(server: Server) -> None:
    rule = CascadeRule.objects.create(
        server=server, action=RuleAction.BLOCK, everywhere=False, domains=["b.example", "a.example"]
    )

    files = CascadePlan.of(server).files

    assert files[f"domains-{rule.pk}.txt"].decode().split() == ["a.example", "b.example"]
    assert f"networks-{rule.pk}.txt" not in files
    written = json.loads(files["config.json"])["rules"][0]
    assert (written["domains"], written["networks"]) == (True, False)


def test_a_stored_line_that_is_no_domain_never_reaches_the_server(server: Server) -> None:
    CascadeRule.objects.create(
        server=server,
        action=RuleAction.DIRECT,
        everywhere=False,
        domains=["a.b\nserver=/#/1.2.3.4"],
    )

    with pytest.raises(CascadeError) as caught:
        CascadePlan.of(server)

    assert caught.value.code == CascadeErrorCode.BAD_CONFIG
