"""Balanced rules in the agent as a whole: shares by the counted traffic, failures, restarts."""

from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import pytest

from amnezia_core.cascade import Action, CascadeConfig, Rule
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_files import Client, clients_file, clients_text
from amnezia_core.cascade_state import ClientState
from amnezia_core.tests.test_cascade import awg
from apps.cascade.agent import checks as checks_module
from apps.cascade.agent.router import Router
from apps.cascade.tests.fake_exits import InlinePool
from apps.cascade.tests.fake_network import AGENT, FakeDocker, FakeNetwork
from apps.cascade.tests.test_agent import ENTRY, INTERVAL, Bench

ANN, BOB = (Client(1, IPv4Address(f"10.8.1.{number}")) for number in (2, 3))
ON_7, ON_9 = 0x701, 0x901
MBIT = 125_000


def balanced(**fields: Any) -> CascadeConfig:
    return CascadeConfig(
        (ENTRY,),
        exits=(Exit(7, awg()), Exit(9, awg())),
        rules=(Rule(1, Action.EXITS, (7, 9), balance=True, everywhere=True, **fields),),
        check_interval=INTERVAL,
        failures=2,
        recovery=2,
    )


@pytest.fixture
def bench(
    tmp_path: Path, network: FakeNetwork, docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> Bench:
    monkeypatch.setattr(checks_module, "ThreadPoolExecutor", InlinePool)
    return Bench(tmp_path, network, docker)


def shares(bench: Bench) -> dict[Client, int]:
    return dict(bench.state().rules[0].shares)


def spend(bench: Bench, times: int, **speeds: int) -> None:
    """Intervals with traffic: megabits per second by `<client>_<exit>`."""
    clients, marks = {"ann": ANN, "bob": BOB}, {"7": ON_7, "9": ON_9}
    for _ in range(times):
        for name, mbit in speeds.items():
            who, way = name.split("_")
            slot = (marks[way], str(clients[who].address))
            counted = bench.network.counted
            counted[slot] = counted.get(slot, 0) + mbit * MBIT * INTERVAL
        bench.turn()


def test_a_client_keeps_the_exit_it_started_with(bench: Bench) -> None:
    bench.configure(balanced())
    spend(bench, 5, ann_7=20, bob_9=20)

    assert shares(bench) == {ANN: 7, BOB: 9}
    changes = "".join(bench.network.spaces[None].rebalanced)
    assert "0x1 . 10.8.1.2 : 0x701" in changes


def test_the_rules_are_not_loaded_while_nothing_moves(bench: Bench) -> None:
    bench.configure(balanced())
    spend(bench, 5, ann_7=20, bob_9=20)
    done = len(bench.network.ran("nft -f"))
    spend(bench, 30, ann_7=20, bob_9=20)

    assert len(bench.network.ran("nft -f")) == done


def test_an_uneven_load_moves_one_client_and_keeps_its_connections(bench: Bench) -> None:
    bench.configure(balanced())
    spend(bench, 12, ann_7=20, bob_7=20)
    assert shares(bench) == {ANN: 7, BOB: 7}

    spend(bench, 12, ann_7=20, bob_7=20)
    assert sorted(shares(bench).values()) == [7, 9]
    assert not bench.network.ran("conntrack")


def test_the_clients_of_a_failed_exit_move_with_the_rules(bench: Bench) -> None:
    bench.configure(balanced())
    spend(bench, 3, ann_7=20, bob_9=20)
    bench.fail(7)

    assert shares(bench) == {ANN: 9, BOB: 9}
    assert "0x1 . 10.8.1.2 : 0x901" in bench.network.spaces[None].nft
    assert bench.network.ran("conntrack -D -m 1792/")


def test_the_exits_outlive_a_restart_of_the_agent(bench: Bench) -> None:
    bench.configure(balanced())
    spend(bench, 3, ann_9=20, bob_9=20)

    bench.network.stop_agent()
    bench.network.counted.clear()
    bench.agent = bench.start()
    bench.turn()

    assert shares(bench) == {ANN: 9, BOB: 9}
    assert "0x1 . 10.8.1.2 : 0x901" in bench.network.spaces[None].nft


def test_a_key_removed_from_the_rule_loses_its_share(bench: Bench) -> None:
    bench.write(clients_file(1), clients_text([ANN, BOB]))
    bench.configure(balanced(selected=True))
    spend(bench, 3, ann_7=1, bob_9=1)
    bench.write(clients_file(1), clients_text([BOB]))
    bench.turn()

    assert shares(bench) == {BOB: 9}


def test_without_exits_nothing_is_counted(bench: Bench) -> None:
    plain = Rule(1, Action.BLOCK, everywhere=True)
    bench.configure(CascadeConfig((ENTRY,), rules=(plain,)))
    bench.turn(3)

    assert not bench.network.spaces[None].counting
    assert bench.state().clients == ()


def test_the_state_has_the_bytes_of_each_client_on_each_exit(bench: Bench) -> None:
    plain = Rule(1, Action.EXITS, (7,), everywhere=True)
    bench.configure(CascadeConfig((ENTRY,), exits=(Exit(7, awg()),), rules=(plain,)))
    slot = (ON_7, str(ANN.address))
    bench.network.counted[slot], bench.network.received[slot] = 10, 20
    bench.turn()

    assert bench.network.spaces[None].counting
    assert bench.state().clients == (ClientState(ANN, 7, 10, 20),)


def test_the_state_tells_which_run_of_the_agent_counted(bench: Bench) -> None:
    bench.configure(balanced())
    first = bench.state().started
    bench.network.stop_agent()
    bench.agent = bench.start()
    bench.turn()

    second = bench.state().started
    assert first is not None and second is not None and second > first


def test_failed_counting_stops_neither_the_rules_nor_the_links(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_router: Router) -> None:
        raise OSError("no counters")

    monkeypatch.setattr(Router, "counted", fail)
    bench.configure(balanced())

    assert (bench.way(), bench.verdict()) == (AGENT, "ct mark set ct mark or 0x700 goto chosen")
    assert "no counters" in bench.state().error
    # Not an empty list: the panel would forget the counters it has and count them again.
    assert bench.state().clients is None


def test_a_failed_change_of_shares_is_loaded_with_the_rules(bench: Bench) -> None:
    bench.configure(balanced())
    bench.turn()
    bench.network.counted[ON_9, str(ANN.address)] = 5
    bench.network.broken = "nft -f"
    bench.agent.step()
    bench.network.broken = ""
    bench.turn()

    assert "0x1 . 10.8.1.2 : 0x901" in bench.network.spaces[None].nft
