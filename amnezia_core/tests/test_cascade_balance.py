from collections import Counter
from collections.abc import Mapping
from ipaddress import IPv4Address

import pytest

from amnezia_core.cascade_balance import PATIENCE, Balance
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_files import Client
from amnezia_core.cascade_load import Traffic
from amnezia_core.tests.test_cascade import awg

A, B, C = 1, 2, 3
MBIT = 125_000.0
STEP = 10


def exits(*numbers: int, **limits: int) -> tuple[Exit, ...]:
    return tuple(Exit(n, awg(), speed_limit=limits.get(f"limit_{n}", 0)) for n in numbers)


def client(number: int) -> Client:
    return Client(1, IPv4Address("10.8.1.0") + number)


def traffic(speeds: Mapping[tuple[int, int], float]) -> Traffic:
    """Speeds in Mbit/s by the number of the client and of the exit."""
    found = Traffic()
    found.speeds = {(client(who), way): mbit * MBIT for (who, way), mbit in speeds.items()}
    found.bytes = {slot: int(speed) for slot, speed in found.speeds.items()}
    return found


def run(balance: Balance, ways: tuple[Exit, ...], load: Traffic, start: int, seconds: int) -> None:
    for now in range(start, start + seconds + 1, STEP):
        balance.update(ways, load, now)


class TestNewClients:
    def test_the_least_loaded_exit_takes_them(self) -> None:
        balance = Balance()
        balance.update(exits(A, B), traffic({(1, A): 50, (2, B): 10}), 0)

        assert balance.newcomers == B

    def test_the_load_is_a_part_of_the_speed_limit(self) -> None:
        balance = Balance()
        # 50 of 200 Mbit/s against 40 of 50.
        ways = exits(A, B, limit_1=200, limit_2=50)
        balance.update(ways, traffic({(1, A): 50, (2, B): 40}), 0)

        assert balance.newcomers == A

    def test_among_idle_exits_the_one_with_fewer_clients_takes_them(self) -> None:
        balance = Balance({client(1): A, client(2): A, client(3): B})
        balance.update(exits(A, B, C), Traffic(), 0)
        assert balance.newcomers == C

    def test_a_client_stays_on_the_exit_it_started_with(self) -> None:
        balance = Balance()
        balance.update(exits(A, B), traffic({(1, A): 5, (1, B): 30, (2, A): 3}), 0)

        assert balance.shares == {client(1): B, client(2): A}

    def test_only_clients_of_the_rule_get_a_share(self) -> None:
        balance = Balance({client(3): A})
        load = traffic({(1, A): 5, (2, B): 5, (1, 9): 90})
        balance.update(exits(A, B), load, 0, {client(1)})

        assert balance.shares == {client(1): A}


class TestStickiness:
    def test_even_loads_move_nobody(self) -> None:
        load = traffic({(1, A): 20, (2, A): 20, (3, B): 32})
        balance = Balance()
        run(balance, exits(A, B), load, 0, 3600)

        assert balance.shares == {client(1): A, client(2): A, client(3): B}

    def test_a_difference_moves_clients_only_after_minutes(self) -> None:
        load = traffic({(1, A): 30, (2, A): 30, (3, B): 5})
        balance = Balance()
        run(balance, exits(A, B), load, 0, int(PATIENCE) - STEP)
        assert Counter(balance.shares.values()) == {A: 2, B: 1}

        balance.update(exits(A, B), load, PATIENCE)
        assert Counter(balance.shares.values()) == {A: 1, B: 2}

    def test_a_short_difference_does_not_add_up(self) -> None:
        skewed = traffic({(1, A): 30, (2, A): 30})
        balance = Balance({client(1): A, client(2): A})
        for start in range(0, 1200, 200):
            run(balance, exits(A, B), skewed, start, 150)
            balance.update(exits(A, B), Traffic(), start + 160)

        assert balance.shares == {client(1): A, client(2): A}

    def test_open_connections_on_the_former_exit_cause_no_second_move(self) -> None:
        # The traffic stays on A: the connections were open before the move.
        load = traffic({(1, A): 30, (2, A): 30})
        balance = Balance()
        run(balance, exits(A, B), load, 0, int(PATIENCE))
        moved = dict(balance.shares)
        assert Counter(moved.values()) == {A: 1, B: 1}

        run(balance, exits(A, B), load, 200, 3600)
        assert balance.shares == moved

    def test_one_busy_client_does_not_go_back_and_forth(self) -> None:
        balance = Balance()
        run(balance, exits(A, B), traffic({(1, A): 90, (2, B): 0}), 0, 3600)

        assert balance.shares == {client(1): A, client(2): B}

    def test_a_move_that_changes_little_is_not_made(self) -> None:
        balance = Balance()
        run(balance, exits(A, B), traffic({(1, A): 90, (2, A): 4, (3, B): 1}), 0, 3600)

        assert balance.shares == {client(1): A, client(2): A, client(3): B}
        assert balance.newcomers == B

    def test_moves_are_minutes_apart(self) -> None:
        balance = Balance()
        ways = exits(A, B)
        run(balance, ways, traffic({(1, A): 30, (2, A): 30}), 0, int(PATIENCE))
        before = dict(balance.shares)
        busy = next(who for who, way in before.items() if way == B)
        skewed = traffic({(3, B): 40, (int(busy.address) & 0xFF, B): 40})
        run(balance, ways, skewed, 190, 170)
        assert balance.shares == before | {client(3): B}

        run(balance, ways, skewed, 370, STEP)
        assert balance.shares != before | {client(3): B}

    def test_few_moves_even_out_many_clients(self) -> None:
        load = traffic({(number, A): 1 + number % 5 for number in range(1, 101)})
        balance = Balance()
        run(balance, exits(A, B), load, 0, int(PATIENCE))

        left = sum(
            speed for (who, _), speed in load.speeds.items() if balance.shares[who] == A
        ) / sum(load.speeds.values())
        assert left == pytest.approx(0.58, abs=0.03)


class TestFailedExits:
    def test_its_clients_move_at_once_and_the_others_stay(self) -> None:
        shares = {client(1): A, client(2): B, client(3): A, client(4): C}
        balance = Balance(shares)
        load = traffic({(1, A): 40, (2, B): 10, (3, A): 20, (4, C): 25})
        balance.update(exits(B, C), load, 0)

        assert balance.shares == {client(1): B, client(2): B, client(3): C, client(4): C}

    def test_silent_clients_are_spread_too(self) -> None:
        balance = Balance({client(number): A for number in range(1, 11)})
        balance.update(exits(B, C), Traffic(), 0)

        assert Counter(balance.shares.values()) == {B: 5, C: 5}

    def test_they_do_not_return_when_the_exit_does(self) -> None:
        balance = Balance({client(1): A, client(2): B})
        balance.update(exits(B), Traffic(), 0)
        run(balance, exits(A, B), Traffic(), 10, 3600)

        assert balance.shares == {client(1): B, client(2): B}
        assert balance.newcomers == A

    def test_with_no_exit_left_the_shares_wait(self) -> None:
        shares = {client(1): A, client(2): B}
        balance = Balance(dict(shares))
        balance.update((), Traffic(), 0)

        assert balance.shares == shares
