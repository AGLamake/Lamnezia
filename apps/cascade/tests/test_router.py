"""The order in which the rules get in place, and the dropped connections."""

import subprocess
from ipaddress import IPv4Network

import pytest

from amnezia_core.cascade import Action, CascadeConfig, Entry, Rule
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_nft import policy_rules
from amnezia_core.cascade_rule_nft import RuleData
from amnezia_core.errors import CascadeFormatError
from amnezia_core.tests.test_cascade import awg
from apps.cascade.agent.router import Router
from apps.cascade.tests.fake_network import FakeNetwork

ENTRY = Entry(1, "amnezia-awg2", "awg0", IPv4Network("10.8.1.0/24"))
RULES = (Rule(1, Action.EXITS, (7,), everywhere=True),)
CONFIG = CascadeConfig((ENTRY,), exits=(Exit(7, awg()),), rules=RULES)
DATA = {1: RuleData()}


def lines(network: FakeNetwork) -> list[str]:
    return [line for _pid, line in network.commands]


def test_the_routes_that_hold_the_traffic_come_before_the_rules(network: FakeNetwork) -> None:
    Router().apply(CONFIG, DATA, {7})

    assert lines(network) == [*(f"ip {line}" for line in policy_rules(CONFIG)), "nft -f -"]


def test_only_the_difference_is_applied(network: FakeNetwork) -> None:
    router = Router()
    router.apply(CONFIG, DATA, {7})
    network.commands.clear()

    router.apply(CONFIG, DATA, ())
    assert lines(network) == ["nft -f -"]

    network.commands.clear()
    router.apply(CascadeConfig((ENTRY,)), {}, ())
    assert lines(network) == [
        "nft -f -",
        "ip route del unreachable default metric 9999 table 10007",
        "ip rule del pref 300 fwmark 0x700/0xfffff00 lookup 10007",
    ]


def test_after_an_error_it_goes_on_from_the_same_line(network: FakeNetwork) -> None:
    router = Router()
    network.broken = "table 7201"
    with pytest.raises(subprocess.CalledProcessError):
        router.apply(CONFIG, DATA, {7})
    assert not network.ran("nft")
    network.broken = ""

    router.apply(CONFIG, DATA, {7})

    done = [line for line in lines(network) if "table 7201" not in line]
    assert len(done) == len(set(done))


def test_the_connections_of_an_exit_are_dropped_by_its_mark(network: FakeNetwork) -> None:
    Router().forget({9, 7})

    assert lines(network) == [
        f"conntrack -D -m {0x700}/{0xFFFFF00}",
        f"conntrack -D -m {0x900}/{0xFFFFF00}",
    ]


def test_a_rule_without_its_file_does_not_pass_the_check() -> None:
    config = CascadeConfig(
        (ENTRY,), rules=(Rule(2, Action.DIRECT, selected=True, everywhere=True),)
    )

    with pytest.raises(CascadeFormatError, match="no clients"):
        Router.check(config, {2: RuleData()})


def test_the_traffic_of_the_interfaces(network: FakeNetwork) -> None:
    assert Router().traffic() == {"ce7": (10, 20)}
