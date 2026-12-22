"""The relay agent with own domains of a split group: the lookups and the sets they fill."""

from collections.abc import Callable
from pathlib import Path

import pytest

from agent_kit.domains import Domains
from agent_kit.tests.fakes import Lookups
from amnezia_core.relay import RelayState
from apps.relays.agent.relay_agent import Agent, parse_domains
from apps.relays.tests.test_agent import PORT, A, B, C, Clock, FakeNetwork
from apps.relays.tests.test_agent_split import write_config, write_file

DOMAINS = f"domains-{PORT}.txt"


@pytest.fixture
def resolver() -> Lookups:
    return Lookups({"example.ru": ("93.184.215.14",), "video.example": ("5.8.1.1", "5.8.1.2")})


def domains(
    resolver: Lookups, clock: Callable[[], float], ready: Callable[[], bool] = lambda: True
) -> Domains:
    return Domains(clock, lookup=resolver.lookup, pool=resolver, interval=600, ready=ready)


def test_parse_domains_splits_the_directions() -> None:
    text = "local example.ru\n# own\nabroad video.example\n\nlocal example.ru\n"

    assert parse_domains(text) == (("example.ru",), ("video.example",))


@pytest.mark.parametrize("text", ["example.ru\n", "elsewhere example.ru\n", "local a b\n"])
def test_parse_domains_refuses_a_bad_line(text: str) -> None:
    with pytest.raises(ValueError, match="line 1"):
        parse_domains(text)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    write_config(tmp_path)
    return tmp_path


@pytest.fixture
def network() -> FakeNetwork:
    return FakeNetwork(alive={A, B, C})


def agent(network: FakeNetwork, folder: Path, resolver: Lookups, log: list[str]) -> Agent:
    clock = Clock()
    started = Agent(network, folder, clock, log.append, domains=domains(resolver, clock))
    started.tick()
    return started


def test_a_stopped_agent_closes_its_lookups(
    network: FakeNetwork, folder: Path, resolver: Lookups, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stop(_seconds: float) -> None:
        raise SystemExit(0)

    monkeypatch.setattr("apps.relays.agent.relay_agent.time.sleep", stop)

    with pytest.raises(SystemExit):
        agent(network, folder, resolver, []).run()

    assert resolver.closed


def test_domain_addresses_reach_the_sets(
    network: FakeNetwork, folder: Path, resolver: Lookups
) -> None:
    log: list[str] = []
    relay = agent(network, folder, resolver, log)
    write_file(folder, DOMAINS, "local example.ru\nabroad video.example\n", 10)
    mark = len(network.calls)

    relay.tick()

    assert network.since(mark).count(("forward", None)) == 1
    assert f"set dl_{PORT} {{" in network.rules and "93.184.215.14" in network.rules
    assert "elements = { 5.8.1.1,\n\t\t\t5.8.1.2 }" in network.rules
    assert f"ip daddr @da_{PORT} meta mark set" in network.rules
    assert not any("example" in line for line in log)


def test_a_broken_domain_list_keeps_the_domains(
    network: FakeNetwork, folder: Path, resolver: Lookups
) -> None:
    log: list[str] = []
    relay = agent(network, folder, resolver, log)
    write_file(folder, DOMAINS, "local example.ru\n", 10)
    relay.tick()
    write_file(folder, DOMAINS, "local example.ru\nnot a line at all\n", 20)

    relay.tick()

    assert "93.184.215.14" in network.rules
    assert any("domain list ignored" in line for line in log)


def test_a_removed_domain_list_empties_the_sets(
    network: FakeNetwork, folder: Path, resolver: Lookups
) -> None:
    relay = agent(network, folder, resolver, [])
    write_file(folder, DOMAINS, "local example.ru\n", 10)
    relay.tick()
    (folder / DOMAINS).unlink()

    relay.tick()

    assert "93.184.215.14" not in network.rules


def test_a_removed_network_list_empties_the_set(
    network: FakeNetwork, folder: Path, resolver: Lookups
) -> None:
    relay = agent(network, folder, resolver, [])
    write_file(folder, f"networks-{PORT}.txt", "5.8.0.0/16\n", 10)
    relay.tick()
    (folder / f"networks-{PORT}.txt").unlink()

    relay.tick()

    assert "5.8.0.0/16" not in network.rules


def test_the_state_tells_why_the_lookups_failed(
    network: FakeNetwork, folder: Path, resolver: Lookups
) -> None:
    log: list[str] = []
    relay = agent(network, folder, resolver, log)
    resolver.down = True
    write_file(folder, DOMAINS, "local example.ru\n", 10)

    relay.tick()

    state = RelayState.parse((folder / "state.json").read_text()).resolver
    assert state.lookup_error == "1 of 1 lookups failed: the resolver does not answer: timed out"
    assert not any("example" in line for line in log)
