"""The domain rules in the agent: its resolvers, its own lookups and no name anywhere."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from agent_kit.resolver import RESOLVER_RETRY
from amnezia_core.cascade import Action, CascadeConfig, Rule
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_files import domains_file, domains_text
from amnezia_core.tests.test_cascade import awg
from apps.cascade.agent import checks as checks_module
from apps.cascade.agent.agent import STATE, Agent
from apps.cascade.agent.attachments import Attachments
from apps.cascade.agent.checks import Checks
from apps.cascade.agent.guard import Guard
from apps.cascade.agent.links import Links
from apps.cascade.agent.names import Names
from apps.cascade.agent.resolvers import Resolvers, config_file, start_dnsmasq
from apps.cascade.agent.router import Router
from apps.cascade.tests.fake_exits import InlinePool
from apps.cascade.tests.fake_network import FakeDocker, FakeNetwork
from apps.cascade.tests.test_agent import ENTRY, INTERVAL, Bench

SECRET = "secret-name.example"


class FakeProcess:
    """A dnsmasq that runs until `code` is set."""

    def __init__(self) -> None:
        self.code: int | None = None
        self.ended = False

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.ended, self.code = True, 0

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout: float | None = None) -> int:
        return self.code or 0


class Starter:
    def __init__(self) -> None:
        self.started: list[tuple[str, FakeProcess]] = []
        self.error: OSError | None = None

    def __call__(self, config: Path) -> FakeProcess:
        if self.error:
            raise self.error
        self.started.append((config.read_text(encoding="utf-8"), FakeProcess()))
        return self.started[-1][1]


class DomainBench(Bench):
    """A bench whose agent has fake resolvers and lookups."""

    def start(self) -> Agent:
        fake: Any = self.docker
        clock, note = (lambda: self.now), self.log.append
        self.starter = Starter()
        self.asked: list[str] = []
        resolvers = Resolvers(self.folder, clock, note, self.starter, lambda: True)
        pool: Any = InlinePool()
        return Agent(
            self.folder,
            Router(),
            Checks(self.tunnels.by_kind, lambda: None, clock, note),
            Attachments(fake, Links(), Guard(), clock, note),
            clock=clock,
            log=note,
            names=Names(resolvers, clock, self._lookup, pool),
        )

    def domains(self, *names: str) -> None:
        self.write(domains_file(1), domains_text(names))

    def table(self) -> str:
        return self.network.spaces[None].nft

    def _lookup(self, name: str) -> tuple[str, ...]:
        self.asked.append(name)
        return ("5.5.5.5",)


RULES = (Rule(1, Action.EXITS, (7,), domains=True),)
CONFIG = CascadeConfig(
    (ENTRY,), exits=(Exit(7, awg()),), rules=RULES,
    check_interval=INTERVAL, failures=2, recovery=2,
)  # fmt: skip


@pytest.fixture
def bench(
    tmp_path: Path, network: FakeNetwork, docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> DomainBench:
    monkeypatch.setattr(checks_module, "ThreadPoolExecutor", InlinePool)
    found = DomainBench(tmp_path, network, docker)
    found.domains(SECRET)
    found.configure(CONFIG)
    return found


def test_the_resolvers_run_and_the_domains_are_looked_up(bench: DomainBench) -> None:
    configs = [text for text, _process in bench.starter.started]

    assert any(f"nftset=/{SECRET}/4#ip#lamnezia_cascade#names_1" in text for text in configs)
    assert all("log-queries" not in text and "cache-size=0" in text for text in configs)
    assert SECRET in bench.asked
    assert "dnat" in bench.table() or "redirect to" in bench.table()
    assert (bench.state().resolver, bench.state().resolver_error) == ("running", "")


def test_the_addresses_stay_when_the_table_is_loaded_again(bench: DomainBench) -> None:
    bench.network.names[1] = {"5.5.5.5": 100}

    bench.fail(7)

    assert "5.5.5.5 timeout 100s" in bench.table()
    assert bench.state().rules[0].addresses == 1

    bench.domains("other.example")
    bench.turn()

    assert "5.5.5.5" not in bench.table()


def test_no_name_gets_to_the_state_or_the_log(bench: DomainBench) -> None:
    for _text, process in bench.starter.started:
        process.code = 2
    bench.turn(2)

    state = (bench.folder / STATE).read_text(encoding="utf-8")
    assert bench.state().resolver == "failed"
    assert any("resolver stopped" in line for line in bench.log)
    assert SECRET not in state + "\\n".join(bench.log)


def test_stopped_resolvers_start_again_and_the_redirect_follows(bench: DomainBench) -> None:
    bench.starter.started[0][1].code = 1
    bench.turn()
    assert "redirect to" not in bench.table()

    bench.now += RESOLVER_RETRY
    bench.turn()

    assert "redirect to" in bench.table()
    assert bench.state().resolver == "running"


def test_without_dnsmasq_the_state_says_so_and_close_stops_the_rest(
    tmp_path: Path,
) -> None:
    starter = Starter()
    resolvers = Resolvers(tmp_path, lambda: 0.0, lambda line: None, starter)
    assert resolvers.serve({53: "port=53\\n"})
    assert (tmp_path / config_file(53)).read_text(encoding="utf-8") == "port=53\\n"
    resolvers.stop()
    assert starter.started[0][1].ended

    starter.error = FileNotFoundError()
    assert not resolvers.serve({53: "port=53\\n"})
    assert resolvers.state() == ("missing", "")
    assert not resolvers.serve({})
    assert resolvers.state() == ("off", "")


@pytest.mark.parametrize("code", [0, 1])
def test_what_dnsmasq_prints_goes_nowhere(
    code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outputs: dict[str, Any] = {}

    def check(command: list[str], **_options: Any) -> "subprocess.CompletedProcess[bytes]":
        return subprocess.CompletedProcess(command, code, b"", f"bad line: {SECRET}".encode())

    def popen(command: list[str], **options: Any) -> FakeProcess:
        outputs.update(options)
        return FakeProcess()

    monkeypatch.setattr(subprocess, "run", check)
    monkeypatch.setattr(subprocess, "Popen", popen)

    if code:
        with pytest.raises(OSError, match="does not take its config") as raised:
            start_dnsmasq(tmp_path / "dnsmasq-53.conf")
        assert SECRET not in str(raised.value)
    else:
        start_dnsmasq(tmp_path / "dnsmasq-53.conf")
        assert outputs["stdout"] == outputs["stderr"] == subprocess.DEVNULL
