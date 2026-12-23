from ipaddress import IPv4Address

import pytest

from agent_kit.tests.nft_check import check_ruleset
from amnezia_core.cascade_files import Client
from amnezia_core.cascade_load import Traffic, counted_bytes, counting_table

ANN = Client(1, IPv4Address("10.8.1.2"))


def counted(*elements: tuple[int, str, int]) -> dict[str, object]:
    """The answer of `nft -j list set`: mark, address and bytes of each element."""
    rows = [
        {"elem": {"val": {"concat": [mark, ip]}, "timeout": 3600, "counter": {"bytes": total}}}
        for mark, ip, total in elements
    ]
    return {"nftables": [{"metainfo": {}}, {"set": {"name": "clients", "elem": rows}}]}


def test_the_counting_table_is_valid() -> None:
    check_ruleset(counting_table())


def test_the_mark_names_the_entry_and_the_exit() -> None:
    answer = counted((0x701, "10.8.1.2", 50), (0x902, "10.8.1.3", 7))

    assert counted_bytes(answer) == {
        (ANN, 7): 50,
        (Client(2, IPv4Address("10.8.1.3")), 9): 7,
    }


@pytest.mark.parametrize("answer", [[], {"nftables": [{"set": {"name": "clients"}}]}])
def test_nothing_is_counted_yet(answer: object) -> None:
    assert counted_bytes(answer) == {}


class TestSpeeds:
    def test_the_first_counters_have_no_speed(self) -> None:
        traffic = Traffic()
        traffic.record({(ANN, 7): 10**9}, 100)

        assert traffic.speeds == {(ANN, 7): 0}

    def test_a_steady_speed_is_reached_in_minutes_and_fades(self) -> None:
        traffic = Traffic()
        for turn in range(31):
            traffic.record({(ANN, 7): turn * 10_000}, turn * 10)
        assert traffic.speeds[ANN, 7] == pytest.approx(1000, rel=0.02)

        traffic.record({(ANN, 7): 300_000}, 600)
        assert traffic.speeds[ANN, 7] < 10

    def test_a_counter_that_started_again_is_not_a_negative_speed(self) -> None:
        traffic = Traffic()
        traffic.record({(ANN, 7): 5000}, 0)
        traffic.record({(ANN, 7): 600}, 600)

        assert traffic.speeds[ANN, 7] == pytest.approx(1, rel=0.01)

    def test_two_readings_at_one_moment_change_nothing(self) -> None:
        traffic = Traffic()
        traffic.record({(ANN, 7): 0}, 0)
        traffic.record({(ANN, 7): 6000}, 60)
        speed = traffic.speeds[ANN, 7]
        traffic.record({(ANN, 7): 6000}, 60)

        assert traffic.speeds == {(ANN, 7): speed}
