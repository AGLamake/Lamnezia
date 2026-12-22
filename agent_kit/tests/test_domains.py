"""The own domains of an agent: background lookups and the addresses they leave."""

from collections.abc import Callable

import pytest

from agent_kit.domains import Domains
from agent_kit.tests.fakes import Lookups, Moment

PORT = 55424


@pytest.fixture
def resolver() -> Lookups:
    return Lookups({"example.ru": ("93.184.215.14",), "video.example": ("5.8.1.1", "5.8.1.2")})


def domains(
    resolver: Lookups, clock: Callable[[], float], ready: Callable[[], bool] = lambda: True
) -> Domains:
    return Domains(clock, lookup=resolver.lookup, pool=resolver, interval=600, ready=ready)


def test_new_domains_are_looked_up_at_once(resolver: Lookups) -> None:
    found = domains(resolver, Moment())
    found.set(PORT, ("example.ru",), ("video.example",))

    assert found.poll()
    assert found.addresses(PORT) == (("93.184.215.14",), ("5.8.1.1", "5.8.1.2"))


def test_domains_are_looked_up_again_after_the_interval(resolver: Lookups) -> None:
    clock = Moment()
    found = domains(resolver, clock)
    found.set(PORT, ("example.ru",), ())
    found.poll()
    resolver.answers["example.ru"] = ("93.184.215.15",)

    clock.now += 599
    assert not found.poll()
    clock.now += 1
    assert found.poll()
    assert found.addresses(PORT) == (("93.184.215.15",), ())
    assert resolver.asked == ["example.ru", "example.ru"]


def test_a_name_that_fails_keeps_its_addresses(resolver: Lookups) -> None:
    clock = Moment()
    found = domains(resolver, clock)
    found.set(PORT, ("example.ru",), ())
    found.poll()
    del resolver.answers["example.ru"]

    clock.now += 600
    assert not found.poll()
    assert found.addresses(PORT) == (("93.184.215.14",), ())


def test_a_failed_resolver_is_told_and_the_addresses_stay(resolver: Lookups) -> None:
    clock = Moment()
    found = domains(resolver, clock)
    found.set(PORT, ("example.ru",), ("video.example",))
    found.poll()
    resolver.down = True

    clock.now += 600
    assert not found.poll()
    assert found.addresses(PORT) == (("93.184.215.14",), ("5.8.1.1", "5.8.1.2"))
    assert found.failure == "2 of 2 lookups failed: the resolver does not answer: timed out"
    assert "example" not in found.failure


def test_a_failed_round_is_tried_again_soon(resolver: Lookups) -> None:
    clock = Moment()
    found = domains(resolver, clock)
    resolver.down = True
    found.set(PORT, ("example.ru",), ())
    found.poll()
    resolver.down = False

    clock.now += 59
    assert not found.poll()
    clock.now += 1
    assert found.poll()
    assert found.addresses(PORT) == (("93.184.215.14",), ())
    assert found.failure == ""


def test_a_name_that_does_not_exist_is_no_failure(resolver: Lookups) -> None:
    found = domains(resolver, Moment())
    found.set(PORT, ("gone.example",), ())
    found.poll()

    assert found.failure == ""


def test_no_lookups_while_the_resolver_is_not_ready(resolver: Lookups) -> None:
    ready = False
    found = domains(resolver, Moment(), lambda: ready)
    found.set(PORT, ("example.ru",), ())

    assert not found.poll()
    assert resolver.asked == []
    ready = True
    assert found.poll()
    assert resolver.asked == ["example.ru"]


def test_a_slow_lookup_does_not_hold_up_the_poll(resolver: Lookups) -> None:
    found = domains(resolver, Moment())
    resolver.held = True
    found.set(PORT, ("example.ru",), ())

    assert not found.poll()
    assert found.addresses(PORT) == ((), ())
    resolver.finish()
    assert found.poll()
    assert found.addresses(PORT) == (("93.184.215.14",), ())


def test_known_names_need_no_new_round(resolver: Lookups) -> None:
    found = domains(resolver, Moment())
    found.set(PORT, ("example.ru",), ("video.example",))
    found.poll()

    assert found.set(PORT, ("video.example",), ("example.ru",))
    assert not found.poll()
    assert found.addresses(PORT) == (("5.8.1.1", "5.8.1.2"), ("93.184.215.14",))
    assert len(resolver.asked) == 2


def test_dropped_names_forget_their_addresses(resolver: Lookups) -> None:
    clock = Moment()
    found = domains(resolver, clock)
    found.set(PORT, ("example.ru",), ())
    found.poll()
    found.drop(PORT)
    found.set(9733, ("video.example",), ())
    found.poll()

    found.set(PORT, ("example.ru",), ())
    assert found.addresses(PORT) == ((), ())
