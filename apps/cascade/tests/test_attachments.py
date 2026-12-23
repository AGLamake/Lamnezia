"""Containers against entries: started again, missing, sharing a namespace, without cascade."""

from ipaddress import IPv4Network
from typing import Any

import pytest

from amnezia_core.cascade import Entry
from apps.cascade.agent.attachments import Attachments
from apps.cascade.agent.docker import DockerError
from apps.cascade.agent.guard import Guard
from apps.cascade.agent.links import Links
from apps.cascade.agent.netns import HOST_PID, Veth
from apps.cascade.tests.fake_network import AGENT, HELD, PAST, FakeDocker, FakeNetwork

NAME = "amnezia-awg2"
ENTRY = Entry(1, NAME, "awg0", IPv4Network("10.8.1.0/24"))


class Bench:
    """Attachments over a network and a Docker in memory; `now` is the clock."""

    def __init__(self, network: FakeNetwork, docker: FakeDocker) -> None:
        self.network, self.docker = network, docker
        self.now = 100.0
        self.log: list[str] = []
        fake: Any = docker
        self.parts = Attachments(fake, Links(), Guard(), lambda: self.now, self.log.append)

    def start(self, name: str, pid: int) -> None:
        """Start a container with a port on docker0, in place of a former one of this name."""
        if name in self.docker.containers:
            self.network.stop(self.docker.containers[name])
        self.docker.containers[name] = pid
        self.network.container(pid).veths = (Veth(2, "eth0", pid),)
        self.network.spaces[HOST_PID].veths += (Veth(pid, f"veth{pid}", 2, "docker0"),)

    def passes(self, pid: int) -> bool:
        return f'"veth{pid}"' in self.network.spaces[HOST_PID].nft


@pytest.fixture
def bench(network: FakeNetwork, docker: FakeDocker) -> Bench:
    return Bench(network, docker)


def test_only_a_container_without_cascade_passes_the_guard(bench: Bench) -> None:
    bench.start(NAME, 50)
    bench.start("amnezia-xray", 60)

    bench.parts.sync((ENTRY,))

    assert bench.network.spaces[50].way() == AGENT
    assert (bench.passes(50), bench.passes(60)) == (False, True)
    assert bench.parts.guarded
    assert bench.parts.states[1].since == 100


def test_a_container_started_again_is_attached_and_never_passes(bench: Bench) -> None:
    bench.start(NAME, 50)
    bench.parts.sync((ENTRY,))
    bench.start(NAME, 51)
    assert not bench.passes(51)

    bench.now = 200.0
    bench.parts.sync((ENTRY,))

    assert bench.network.spaces[51].way() == AGENT
    assert PAST not in bench.network.ways[51]
    assert not bench.passes(51)
    assert bench.parts.states[1].since == 200


def test_an_attached_container_is_left_alone(bench: Bench) -> None:
    bench.start(NAME, 50)
    bench.parts.sync((ENTRY,))
    bench.network.commands.clear()
    bench.now = 200.0

    bench.parts.sync((ENTRY,))

    assert not bench.network.ran("add")
    assert bench.parts.states[1].since == 100


def test_a_stopped_container_is_named_in_the_state(bench: Bench) -> None:
    bench.parts.sync((ENTRY,))

    assert bench.parts.states[1].since is None
    assert "not running" in bench.parts.states[1].error


def test_a_failed_attach_holds_the_clients_and_is_tried_again(bench: Bench) -> None:
    bench.start(NAME, 50)
    bench.network.broken = "type veth"
    bench.parts.sync((ENTRY,))
    assert bench.network.spaces[50].way() == HELD
    assert bench.parts.states[1].error
    assert not bench.passes(50)

    bench.network.broken = ""
    bench.parts.sync((ENTRY,))

    assert bench.network.spaces[50].way() == AGENT


def test_the_network_of_the_host_is_never_touched(bench: Bench) -> None:
    bench.docker.containers[NAME] = 50
    bench.network.spaces[50] = bench.network.spaces[HOST_PID]

    bench.parts.sync((ENTRY,))

    assert "network of the host" in bench.parts.states[1].error
    assert not bench.network.ran("ip rule")


def test_a_container_in_the_namespace_of_an_entry_does_not_open_its_port(bench: Bench) -> None:
    bench.start(NAME, 50)
    bench.docker.containers["sidecar"] = 55
    bench.network.spaces[55] = bench.network.spaces[50]

    bench.parts.sync((ENTRY,))

    assert not bench.passes(50)
    assert bench.network.spaces[50].way() == AGENT


def test_an_entry_taken_out_of_the_config_is_released(bench: Bench) -> None:
    bench.start(NAME, 50)
    bench.parts.sync((ENTRY,))

    bench.parts.sync(())

    assert bench.network.spaces[50].rules == []
    assert bench.passes(50)
    assert bench.parts.states == {}


def test_a_container_new_to_the_cascade_is_held_before_its_port_closes(bench: Bench) -> None:
    bench.start(NAME, 50)
    bench.parts.sync(())
    bench.network.commands.clear()

    bench.parts.sync((ENTRY,))

    lines = [line for _pid, line in bench.network.commands]
    assert lines.index("nft -f -") > max(i for i, line in enumerate(lines) if "rule add" in line)


def test_the_state_says_the_guard_is_not_kept_when_docker_is_silent(bench: Bench) -> None:
    bench.parts.sync((ENTRY,))
    bench.docker.down = True

    with pytest.raises(DockerError):
        bench.parts.sync((ENTRY,))

    assert not bench.parts.guarded
