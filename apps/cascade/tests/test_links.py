"""The link to a container: its clients go to the agent or nowhere, at every command."""

import subprocess
from ipaddress import IPv4Network

import pytest

from amnezia_core.cascade import Entry
from apps.cascade.agent.links import Links
from apps.cascade.tests.fake_network import AGENT, HELD, PAST, FakeNetwork

ENTRY = Entry(1, "amnezia-awg2", "awg0", IPv4Network("10.8.1.0/24"))
PID = 50


def test_a_new_container_is_held_first_and_then_attached(network: FakeNetwork) -> None:
    space = network.container(PID)
    assert not Links().attached(ENTRY, PID)

    Links().attach(ENTRY, PID)

    assert Links().attached(ENTRY, PID)
    assert space.way() == AGENT
    assert network.ways[PID][0] == HELD
    assert PAST not in network.ways[PID]
    assert network.commands[0] == (
        PID, "ip rule add pref 7098 from 10.8.1.0/24 iif awg0 unreachable"
    )  # fmt: skip


def test_amnezia_dns_answers_past_the_agent(network: FakeNetwork) -> None:
    space = network.container(PID)

    Links().attach(ENTRY, PID)

    assert [rule for rule in sorted(space.rules) if rule[0] == 7099] == [
        (7099, ("from", "10.8.1.0/24", "iif", "awg0", "to", "172.29.172.0/24", "lookup", "main"))
    ]


def test_a_repeated_attach_leaves_one_set_of_rules_and_no_leak(network: FakeNetwork) -> None:
    space = network.container(PID)
    Links().attach(ENTRY, PID)
    network.ways[PID].clear()

    Links().attach(ENTRY, PID)

    assert sorted(preference for preference, _ in space.rules) == [7099, 7100, 7101]
    assert PAST not in network.ways[PID]


@pytest.mark.parametrize(
    "broken", ["type veth", "address add", "link set", "route replace", "pref 7101", "pref 7100"]
)
def test_the_clients_stay_held_when_a_command_fails(network: FakeNetwork, broken: str) -> None:
    space = network.container(PID)
    network.broken = f"rule add {broken}" if broken.startswith("pref") else broken

    with pytest.raises(subprocess.CalledProcessError):
        Links().attach(ENTRY, PID)

    assert space.way() == HELD
    network.broken = ""
    assert not Links().attached(ENTRY, PID)
    Links().attach(ENTRY, PID)
    assert space.way() == AGENT


def test_the_clients_are_held_when_the_agent_is_gone(network: FakeNetwork) -> None:
    space = network.container(PID)
    Links().attach(ENTRY, PID)

    network.ok(None, ("ip", "link", "del", ENTRY.link))

    assert space.way() == HELD
    assert not Links().attached(ENTRY, PID)


def test_a_change_of_the_subnet_attaches_again(network: FakeNetwork) -> None:
    network.container(PID)
    Links().attach(ENTRY, PID)

    assert not Links().attached(Entry(1, "amnezia-awg2", "awg0", IPv4Network("10.9.0.0/24")), PID)


def test_release_gives_the_clients_their_own_way_back(network: FakeNetwork) -> None:
    space = network.container(PID)
    Links().attach(ENTRY, PID)

    assert Links().release(PID)

    assert (space.rules, space.pairs, space.routes) == ([], {}, {})
    assert not Links().release(PID)
