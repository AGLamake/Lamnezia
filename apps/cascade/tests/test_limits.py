import pytest

from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_state import Limiting
from amnezia_core.tests.test_cascade import awg
from apps.cascade.agent.limits import LimitedTunnels
from apps.cascade.agent.netns import Namespace
from apps.cascade.tests.fake_exits import FakeTunnels
from apps.cascade.tests.fake_network import FakeNetwork


class Bench:
    def __init__(self, network: FakeNetwork) -> None:
        self.network = network
        self.inner = FakeTunnels(7)
        self.log: list[str] = []
        self.tunnels = LimitedTunnels(self.inner, Namespace(), self.log.append)
        network.indexes["ce7"] = 3

    def check(self, limit: int) -> Limiting:
        """One check; the commands of the earlier ones are forgotten."""
        self.network.commands.clear()
        answer = self.tunnels.check(Exit(7, awg(), speed_limit=limit))
        assert answer.alive
        return answer.limiting


@pytest.fixture
def bench(network: FakeNetwork) -> Bench:
    return Bench(network)


def test_both_ways_are_queued(bench: Bench) -> None:
    assert bench.check(50) is Limiting.SHAPED

    classes = [line.split("dev ")[1] for line in bench.network.ran("tc class add")]
    limit = "parent 1: classid 1:1 htb rate 50mbit ceil 50mbit"
    assert classes == [f"ce7 {limit}", f"cq7 {limit}"]
    assert bench.network.ran("tc filter add")[0].endswith("mirred egress redirect dev cq7")


def test_without_ifb_the_incoming_traffic_is_policed(bench: Bench) -> None:
    bench.network.broken = "type ifb"

    assert bench.check(50) is Limiting.POLICED
    assert "police rate 50mbit burst 625000 mtu 65536 drop" in bench.network.ran("filter add")[0]


def test_an_applied_limit_is_left_alone(bench: Bench) -> None:
    bench.check(50)

    assert bench.check(50) is Limiting.SHAPED
    assert bench.network.commands == []


def test_a_new_interface_gets_the_limit_again(bench: Bench) -> None:
    bench.check(50)
    bench.network.indexes["ce7"] = 4

    assert bench.check(50) is Limiting.SHAPED
    assert bench.network.ran("tc class add")


def test_a_changed_limit_replaces_the_old_one(bench: Bench) -> None:
    bench.check(50)

    assert bench.check(20) is Limiting.SHAPED
    assert bench.network.commands[0][1] == "tc qdisc del dev ce7 root"
    assert "rate 20mbit" in bench.network.ran("tc class add")[0]


def test_a_limit_is_taken_off(bench: Bench) -> None:
    bench.check(50)

    assert bench.check(0) is Limiting.OFF
    assert [line for _pid, line in bench.network.commands] == [
        "tc qdisc del dev ce7 root",
        "tc qdisc del dev ce7 ingress",
        "ip link del cq7",
    ]


def test_an_exit_without_a_limit_costs_no_commands(bench: Bench) -> None:
    assert bench.check(0) is Limiting.OFF
    assert bench.network.commands == []


def test_an_exit_without_its_interface_waits(bench: Bench) -> None:
    bench.network.indexes.clear()

    assert bench.check(50) is Limiting.OFF
    assert bench.network.commands == []


def test_a_failure_leaves_the_exit_working_and_is_tried_again(bench: Bench) -> None:
    bench.network.broken = "tc class"
    assert bench.check(50) is Limiting.FAILED
    assert "no speed limit" in bench.log[0]
    assert bench.network.commands[-1][1] == "ip link del cq7"

    bench.network.broken = ""
    assert bench.check(50) is Limiting.SHAPED


def test_a_closed_exit_takes_its_queue_with_it(bench: Bench) -> None:
    bench.check(50)
    bench.tunnels.close(Exit(7, awg(), speed_limit=50))

    assert bench.network.ran("ip link del cq7")
    assert bench.inner.closed == [7]
    assert bench.check(50) is Limiting.SHAPED
