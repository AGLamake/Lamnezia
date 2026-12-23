"""When an exit goes out of use and when it comes back."""

import threading

import pytest

from amnezia_core.cascade import CascadeConfig
from amnezia_core.cascade_exits import Exit
from amnezia_core.tests.test_cascade import awg
from apps.cascade.agent import checks as module
from apps.cascade.agent.checks import Answer, Checks
from apps.cascade.tests.fake_exits import FakeTunnels, InlinePool

A, B = Exit(7, awg()), Exit(9, awg())


def config(*exits: Exit) -> CascadeConfig:
    return CascadeConfig((), exits=exits, check_interval=10, failures=3, recovery=2)


class Bench:
    """Checks with their clock; `turn` starts the checks that are due and takes the results."""

    def __init__(self, *alive: int) -> None:
        self.now = 1000.0
        self.tunnels = FakeTunnels(*alive)
        self.log: list[str] = []
        self.checks = Checks(self.tunnels.by_kind, lambda: None, lambda: self.now, self.log.append)

    def turn(self, times: int = 1) -> frozenset[int]:
        for _ in range(times):
            self.checks.poll()
            self.checks.poll()
            self.now += 10
        return self.checks.working


@pytest.fixture(autouse=True)
def _inline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "ThreadPoolExecutor", InlinePool)


def test_a_new_exit_works_after_its_first_good_check() -> None:
    bench = Bench(7)
    bench.checks.configure(config(A, B))
    assert not bench.checks.settled

    assert bench.turn() == {7}
    assert bench.checks.settled


def test_one_lost_check_changes_nothing_and_several_do() -> None:
    bench = Bench(7)
    bench.checks.configure(config(A))
    bench.turn()

    bench.tunnels.alive.clear()
    assert bench.turn(2) == {7}
    bench.tunnels.alive.add(7)
    assert bench.turn() == {7}
    bench.tunnels.alive.clear()
    assert bench.turn(3) == frozenset()
    assert bench.checks.watches[7].changed_at == 1060


def test_a_failed_exit_comes_back_after_several_good_checks() -> None:
    bench = Bench(7)
    bench.checks.configure(config(A))
    bench.turn()
    bench.tunnels.alive.clear()
    bench.turn(3)

    bench.tunnels.alive.add(7)

    assert bench.turn() == frozenset()
    assert bench.turn() == {7}
    assert bench.log == ["exit 7: up", "exit 7: down", "exit 7: up"]


def test_udp_is_lost_after_several_failures_and_back_at_once() -> None:
    bench = Bench(7)
    bench.checks.configure(config(A))
    bench.turn()
    assert bench.checks.without_udp == frozenset()

    bench.tunnels.tcp_only.add(7)
    bench.turn(2)
    assert bench.checks.without_udp == frozenset()
    assert bench.turn() == {7}
    assert bench.checks.without_udp == {7}

    bench.tunnels.tcp_only.clear()
    bench.turn()
    assert bench.checks.without_udp == frozenset()


def test_a_new_proxy_without_udp_is_known_at_once() -> None:
    bench = Bench(7)
    bench.tunnels.tcp_only.add(7)
    bench.checks.configure(config(A))

    assert bench.turn() == {7}
    assert bench.checks.without_udp == {7}


def test_an_exit_that_does_not_come_up_is_a_failed_check() -> None:
    bench = Bench(7)
    bench.tunnels.broken.add(7)
    bench.checks.configure(config(A))

    assert bench.turn() == frozenset()
    assert bench.checks.watches[7].health.failures == 1
    assert bench.log == ["exit 7: no such device"]


def test_a_check_waits_for_its_interval() -> None:
    bench = Bench(7)
    bench.checks.configure(config(A))
    bench.checks.poll()
    bench.checks.poll()
    bench.checks.poll()

    assert bench.tunnels.checked == [7]


def test_only_a_changed_exit_is_checked_at_once() -> None:
    bench = Bench(7, 9)
    bench.checks.configure(config(A, B))
    bench.checks.poll()

    bench.checks.configure(config(A, Exit(9, awg(mtu=1300))))
    bench.checks.poll()

    assert bench.tunnels.checked == [7, 9, 9]
    assert bench.checks.working == {7, 9}


def test_removed_and_disabled_exits_are_closed() -> None:
    bench = Bench(7, 9)
    bench.checks.configure(config(A, B))
    bench.turn()

    bench.checks.configure(config(Exit(7, awg(), enabled=False)))

    assert bench.turn() == frozenset()
    assert sorted(bench.tunnels.closed) == [7, 9]
    assert bench.checks.watches == {}


def test_an_exit_is_not_closed_during_its_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # the real threads
    started, release, done = threading.Event(), threading.Event(), threading.Event()

    class Slow(FakeTunnels):
        def check(self, way: Exit) -> Answer:
            started.set()
            release.wait(5)
            return Answer(alive=True, udp=True)

    tunnels = Slow()
    checks = Checks(tunnels.by_kind, done.set, log=lambda _line: None)
    checks.configure(config(A))
    checks.poll()
    assert started.wait(5)

    checks.configure(config())
    checks.poll()
    assert tunnels.closed == []
    release.set()
    assert done.wait(5)
    checks.poll()

    assert tunnels.closed == [7]
    assert checks.working == frozenset()
    checks.close()
