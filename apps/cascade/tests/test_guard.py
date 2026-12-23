"""The leak guard: which ports pass, when its rules are loaded, and the unit of the host."""

import pytest

from agent_kit.tests.nft_check import check_ruleset
from apps.cascade.agent.guard import TABLE, Guard, ruleset
from apps.cascade.agent.netns import HOST_PID, Namespace, Veth
from apps.cascade.services import guard_scripts
from apps.cascade.tests.fake_network import FakeNetwork

ONE, TWO = 50, 60


@pytest.fixture
def bridged(network: FakeNetwork) -> FakeNetwork:
    """Two containers whose interfaces have the same index, on two bridges."""
    network.container(ONE).veths = (Veth(2, "eth0", 11),)
    network.container(TWO).veths = (Veth(2, "eth0", 12), Veth(3, "eth1", 13))
    network.spaces[HOST_PID].veths = (
        Veth(11, "veth-one", 2, "docker0"),
        Veth(12, "veth-two", 2, "amn0"),
        Veth(13, "veth-other", 3, "br-custom"),
    )
    return network


def test_a_port_belongs_to_the_container_when_both_ends_agree(bridged: FakeNetwork) -> None:
    guard = Guard()

    assert guard.ports([Namespace(ONE)]) == {"veth-one"}
    assert guard.ports([Namespace(TWO)]) == {"veth-two"}
    assert guard.ports([]) == frozenset()


def test_the_rules_are_loaded_again_only_when_needed(network: FakeNetwork) -> None:
    guard = Guard()
    host = network.spaces[HOST_PID]
    guard.keep(frozenset())
    guard.keep(frozenset())
    assert len(network.ran("nft -f")) == 1

    guard.keep(frozenset({"veth-one"}))
    assert '"veth-one"' in host.nft

    host.nft = ""  # a `nft flush ruleset` on the host
    guard.keep(frozenset({"veth-one"}))
    assert TABLE in host.nft
    assert {pid for pid, line in network.commands if line == "nft -f -"} == {HOST_PID}


def test_the_rules_are_loaded_the_first_time_over_those_of_the_boot(network: FakeNetwork) -> None:
    network.spaces[HOST_PID].nft = ruleset()

    Guard().keep(frozenset())

    assert network.ran("nft -f")


def test_nothing_passes_without_ports() -> None:
    assert "elements" not in ruleset()
    assert ruleset().index("0x40000000 != 0") < ruleset().index("counter drop")


@pytest.mark.parametrize("ports", [(), ("veth1a2b3c", "vethffffff")])
def test_nft_accepts_the_guard(ports: tuple[str, ...]) -> None:
    check_ruleset(ruleset(ports))


def test_the_old_nft_of_the_host_can_read_the_set_of_the_ports() -> None:
    """nft 1.0.6 crashes on a set nft 1.1 declared by `type`, and then removes no table."""
    assert "set ports { typeof iifname;" in ruleset()


def test_the_unit_loads_the_closed_guard_before_docker() -> None:
    files = {path: text for path, text, _mode in guard_scripts.FILES}

    assert files[guard_scripts.RULES_PATH] == ruleset()
    service = files[guard_scripts.SERVICE_PATH]
    assert "Before=network-pre.target docker.service" in service
    assert f"nft -f {guard_scripts.RULES_PATH}" in service
    for family in ("inet", "bridge"):
        assert f"nft delete table {family} {TABLE}" in guard_scripts.DISABLE
