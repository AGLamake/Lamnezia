"""The agent as a whole on a network in memory: failed exits, containers started again, configs."""

import os
import re
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from typing import Any

import pytest

from amnezia_core.cascade import Action, CascadeConfig, Entry, OnFailure, Rule
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_files import Client, clients_file, clients_text
from amnezia_core.cascade_state import CascadeState
from amnezia_core.tests.test_cascade import KEY, PSK, awg
from apps.cascade.agent import checks as checks_module
from apps.cascade.agent.agent import CONFIG, START_GRACE, STATE, Agent
from apps.cascade.agent.attachments import Attachments
from apps.cascade.agent.checks import Checks
from apps.cascade.agent.guard import Guard
from apps.cascade.agent.links import Links
from apps.cascade.agent.router import Router
from apps.cascade.tests.fake_exits import FakeTunnels, InlinePool
from apps.cascade.tests.fake_network import AGENT, HELD, PAST, FakeDocker, FakeNetwork

NAME = "amnezia-awg2"
ENTRY = Entry(1, NAME, "awg0", IPv4Network("10.8.1.0/24"))
INTERVAL = 10
TO_FIRST, TO_SECOND, DIRECTLY = "or 0x700 goto chosen", "or 0x900 goto chosen", "goto directly"


def config(on_failure: OnFailure = OnFailure.NEXT, **rule: Any) -> CascadeConfig:
    """Everything goes to exit 7, and with `next` to exit 9 after it."""
    ways = (7, 9) if on_failure is OnFailure.NEXT else (7,)
    return CascadeConfig(
        (ENTRY,),
        exits=(Exit(7, awg()), Exit(9, awg())),
        rules=(Rule(1, Action.EXITS, ways, on_failure=on_failure, everywhere=True, **rule),),
        check_interval=INTERVAL,
        failures=2,
        recovery=2,
    )


class Bench:
    """An agent with one running container, 50, and two exits that work."""

    def __init__(self, folder: Path, network: FakeNetwork, docker: FakeDocker) -> None:
        self.folder, self.network, self.docker = folder, network, docker
        self.tunnels = FakeTunnels(7, 9)
        self.now = 1000.0
        self.log: list[str] = []
        self._written = 0
        docker.containers[NAME] = 50
        network.container(50)
        self.agent = self.start()

    def start(self) -> Agent:
        fake: Any = self.docker
        clock, note = (lambda: self.now), self.log.append
        return Agent(
            self.folder,
            Router(),
            Checks(self.tunnels.by_kind, lambda: None, clock, note),
            Attachments(fake, Links(), Guard(), clock, note),
            clock=clock,
            log=note,
        )

    def write(self, name: str, text: str) -> None:
        self._written += 1
        (self.folder / name).write_text(text, encoding="utf-8")
        os.utime(self.folder / name, (self._written, self._written))

    def configure(self, wanted: CascadeConfig) -> None:
        self.write(CONFIG, wanted.to_json())
        self.turn()

    def turn(self, times: int = 1) -> None:
        """One interval: the checks run, then their results are taken."""
        for _ in range(times):
            self.agent.step()
            self.agent.step()
            self.now += INTERVAL

    def fail(self, *exits: int) -> None:
        self.tunnels.alive -= set(exits)
        self.turn(2)

    def verdict(self) -> str:
        """The last line of the rule: where its new connections go."""
        found = re.search(r"chain rule_1 \{\n(.*?)\n\t\}", self.network.spaces[None].nft, re.DOTALL)
        assert found is not None
        return found[1].splitlines()[-1].strip()

    def way(self, pid: int = 50) -> str:
        return self.network.spaces[pid].way()

    def state(self) -> CascadeState:
        return CascadeState.parse((self.folder / STATE).read_text(encoding="utf-8"))


@pytest.fixture
def bench(
    tmp_path: Path, network: FakeNetwork, docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> Bench:
    monkeypatch.setattr(checks_module, "ThreadPoolExecutor", InlinePool)
    return Bench(tmp_path, network, docker)


def test_the_clients_go_to_the_agent_only_after_its_rules_are_loaded(bench: Bench) -> None:
    bench.configure(config())

    assert bench.way() == AGENT
    assert TO_FIRST in bench.verdict()
    lines = bench.network.commands
    assert lines.index((None, "nft -f -")) < min(i for i, (pid, _) in enumerate(lines) if pid == 50)
    state = bench.state()
    assert (state.guard, state.error) == (True, "")
    assert state.entries[0].attached
    assert [(exit_.number, exit_.alive) for exit_ in state.exits] == [(7, True), (9, True)]
    assert (state.exits[0].bytes_out, state.exits[0].bytes_in) == (10, 20)


def test_without_its_rules_the_agent_attaches_nobody(bench: Bench) -> None:
    bench.network.broken = "nft -f"

    bench.configure(config())

    assert not any(pid == 50 for pid, _line in bench.network.commands)
    assert bench.state().error
    bench.network.broken = ""
    bench.turn()
    assert bench.way() == AGENT
    assert bench.state().error == ""


def test_a_container_started_again_is_attached_at_its_event(bench: Bench) -> None:
    bench.configure(config())
    bench.network.stop(50)
    bench.docker.containers[NAME] = 51
    bench.network.container(51)

    bench.agent.containers_changed()
    bench.agent.step()

    assert bench.way(51) == AGENT
    assert PAST not in bench.network.ways[51]


def test_a_lost_event_is_made_up_for_by_the_interval(bench: Bench) -> None:
    bench.configure(config())
    bench.network.stop(50)
    bench.docker.containers[NAME] = 51
    bench.network.container(51)

    bench.turn()

    assert bench.way(51) == AGENT


def test_the_next_exit_takes_over_and_the_old_connections_are_dropped(bench: Bench) -> None:
    bench.configure(config())
    bench.network.commands.clear()

    bench.fail(7)

    assert TO_SECOND in bench.verdict()
    own = [line for pid, line in bench.network.commands if pid is None]
    assert own.index("nft -f -") < own.index(f"conntrack -D -m {0x700}/{0xFFFFF00}")
    assert not bench.network.ran(f"{0x900}/")
    assert not bench.state().exits[0].alive


def test_the_first_exit_is_used_again_when_it_is_back(bench: Bench) -> None:
    bench.configure(config())
    bench.fail(7)
    bench.network.commands.clear()

    bench.tunnels.alive.add(7)
    bench.turn(2)

    assert TO_FIRST in bench.verdict()
    assert not bench.network.ran("conntrack")


@pytest.mark.parametrize(
    ("on_failure", "verdict"),
    [(OnFailure.DIRECT, DIRECTLY), (OnFailure.BLOCK, "drop"), (OnFailure.NEXT, "drop")],
)
def test_the_policy_when_no_exit_works(bench: Bench, on_failure: OnFailure, verdict: str) -> None:
    bench.configure(config(on_failure))

    bench.fail(7, 9)

    assert bench.verdict() == verdict
    assert bench.way() == AGENT


def test_udp_goes_on_when_a_proxy_stops_to_carry_it(bench: Bench) -> None:
    bench.configure(config())
    assert "udp" not in bench.network.spaces[None].nft
    bench.network.commands.clear()

    bench.tunnels.tcp_only.add(7)
    bench.turn(2)

    assert f"meta l4proto udp ct mark set ct mark {TO_SECOND}" in bench.network.spaces[None].nft
    assert TO_FIRST in bench.verdict()
    assert bench.network.ran(f"conntrack -D -p udp -m {0x700}/{0xFFFFF00}")
    assert not bench.network.ran("conntrack -D -m")
    assert [(way.alive, way.udp) for way in bench.state().exits] == [(True, False), (True, True)]


def test_failed_rules_are_tried_again_and_the_connections_dropped_then(bench: Bench) -> None:
    bench.configure(config())
    bench.network.broken = "nft -f"
    bench.fail(7)
    assert TO_FIRST in bench.verdict()
    assert not bench.network.ran("conntrack")

    bench.network.broken = ""
    bench.turn()

    assert TO_SECOND in bench.verdict()
    assert bench.network.ran("conntrack")


def test_a_broken_config_leaves_the_previous_one(bench: Bench) -> None:
    bench.configure(config())

    bench.write(CONFIG, "{")
    bench.turn()

    assert CONFIG in bench.state().error
    assert bench.way() == AGENT
    assert TO_FIRST in bench.verdict()


def test_a_config_waits_for_the_files_of_its_rules(bench: Bench) -> None:
    bench.configure(config())
    bench.configure(config(selected=True))
    assert "no clients" in bench.state().error
    assert "saddr" not in bench.network.spaces[None].nft

    bench.write(clients_file(1), clients_text([Client(1, IPv4Address("10.8.1.2"))]))
    bench.turn()

    assert bench.state().error == ""
    assert bench.state().rules[0].clients == 1
    assert "10.8.1.2" in bench.network.spaces[None].nft


def test_an_agent_started_again_waits_for_its_exits_but_not_forever(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Checks, "settled", False)
    bench.write(CONFIG, config().to_json())
    bench.agent.step()
    bench.agent.step()
    assert not bench.network.spaces[50].rules

    bench.now += START_GRACE
    bench.agent.step()

    assert bench.way() == AGENT


def test_the_clients_are_held_while_the_agent_is_away(bench: Bench) -> None:
    bench.configure(config())
    bench.network.stop_agent()
    assert bench.way() == HELD
    bench.network.ways[50].clear()

    bench.agent = bench.start()
    bench.turn()

    assert bench.way() == AGENT
    assert PAST not in bench.network.ways[50]


def test_an_empty_config_releases_the_containers(bench: Bench) -> None:
    bench.configure(config())

    bench.configure(CascadeConfig(()))

    assert bench.network.spaces[50].rules == []
    assert sorted(bench.tunnels.closed) == [7, 9]
    assert bench.state().entries == ()


def test_docker_without_an_answer_is_in_the_state(bench: Bench) -> None:
    bench.configure(config())
    bench.docker.down = True

    bench.turn()

    assert "Docker does not answer" in bench.state().error
    assert not bench.state().guard
    assert not bench.agent.step()


def test_without_a_config_the_agent_only_reports(bench: Bench) -> None:
    bench.turn()

    assert bench.state().entries == ()
    assert bench.network.commands == []


def test_the_state_and_the_log_have_no_secrets(bench: Bench) -> None:
    bench.tunnels.broken.add(7)
    bench.configure(config())

    text = "\n".join([*bench.log, (bench.folder / STATE).read_text(encoding="utf-8")])
    assert not any(secret in text for secret in (PSK, KEY.private_key, "exit.example.com"))
