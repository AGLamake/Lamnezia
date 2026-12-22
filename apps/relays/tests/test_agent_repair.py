"""The relay agent builds again the interfaces that are gone, as after an OOM kill."""

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agent_kit.resolver import Resolver
from agent_kit.tests.fakes import Unbound
from amnezia_core.relay import GroupState, RelayConfig, RelayGroup, RelayState
from apps.relays.agent.relay_agent import Agent, Shell
from apps.relays.tests.test_agent import PORT, A, B, C, Clock, FakeNetwork, core, service
from apps.relays.tests.test_agent_split import group, write_file

LR, LG, LU = f"lr{PORT}", f"lg{PORT}", f"lu{PORT}"
# A second, forwarded group next to the split one.
OTHER = 40000


def write_config(folder: Path) -> None:
    forwarded = RelayGroup(OTHER, tuple(core(backend) for backend in (A, B, C)), service())
    config = RelayConfig((group(), forwarded), failures=1, recovery=2)
    (folder / "config.json").write_text(config.to_json())
    os.utime(folder / "config.json", (1, 1))


@pytest.fixture
def network() -> FakeNetwork:
    return FakeNetwork(alive={A, B, C})


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    write_config(tmp_path)
    write_file(tmp_path, f"speed-{PORT}.sh", "true\n", 1)
    return tmp_path


@pytest.fixture
def agent(network: FakeNetwork, folder: Path) -> Agent:
    clock, log = Clock(), lambda line: None
    resolver = Resolver(folder, clock, log, Unbound(), lambda: True)
    started = Agent(network, folder, clock=clock, log=log, resolver=resolver)
    started.tick()
    return started


def state(folder: Path, port: int = PORT) -> GroupState:
    found = RelayState.parse((folder / "state.json").read_text()).group(port)
    assert found is not None
    return found


def test_nothing_is_built_again_while_every_interface_runs(
    network: FakeNetwork, folder: Path, agent: Agent
) -> None:
    mark = len(network.calls)

    agent.tick()

    names = {name for name, _ in network.since(mark)}
    assert not names & {"prepare", "clone", "limit", "point"}
    assert (state(folder).client_alive, state(folder).restored_at) == (True, None)
    assert state(folder, OTHER).client_alive is None, "a forwarded group has no client interface"


def test_a_lost_service_interface_is_prepared_before_the_probes(
    network: FakeNetwork, folder: Path, agent: Agent
) -> None:
    network.lost.add(LR)
    mark = len(network.calls)

    agent.tick()

    calls = network.since(mark)
    assert calls.index(("prepare", PORT)) < calls.index(("probe", A))
    assert state(folder).restored_at is None, "the clients' interface never stopped"


def test_a_lost_client_interface_comes_back_with_its_limits_and_uplink(
    network: FakeNetwork, folder: Path, agent: Agent
) -> None:
    network.lost.add(LG)
    mark = len(network.calls)

    agent.tick()

    calls = network.since(mark)
    assert calls[: calls.index(("probe", A))] == [
        ("clone", PORT),
        ("point", A),
        ("limit", f"speed-{PORT}.sh"),
    ]
    restored = state(folder)
    assert restored.client_alive is True
    assert restored.restored_at == RelayState.parse((folder / "state.json").read_text()).updated_at


def test_a_lost_uplink_comes_back_with_its_endpoint(
    network: FakeNetwork, folder: Path, agent: Agent
) -> None:
    network.lost.add(LU)
    mark = len(network.calls)

    agent.tick()

    calls = network.since(mark)
    assert calls.index(("clone", PORT)) < calls.index(("point", A))
    assert LU not in network.lost
    assert state(folder).restored_at is None


def test_a_failed_repair_is_told_and_tried_again_without_stopping_other_groups(
    network: FakeNetwork, folder: Path, agent: Agent
) -> None:
    network.lost |= {LG, LU}
    network.unbuildable.add(LG)
    network.alive.discard(A)

    agent.tick()

    assert state(folder).client_alive is False
    assert state(folder, OTHER).active == core(B), "the other group moved off a dead member"

    network.unbuildable.clear()
    agent.tick()

    assert state(folder).client_alive is True


def test_a_lost_service_interface_that_cannot_return_leaves_the_others_probed(
    network: FakeNetwork, folder: Path, agent: Agent
) -> None:
    network.lost.add(LR)
    network.unbuildable.add(LR)
    network.alive.discard(A)

    agent.tick()

    assert state(folder).active == core(A), "nothing is known without the probe interface"
    assert state(folder, OTHER).active == core(B)


def test_a_clone_that_failed_half_way_is_built_again(
    network: FakeNetwork, folder: Path, agent: Agent
) -> None:
    network.unbuildable.add(LU)
    write_file(folder, f"peers-{PORT}.conf", "[Peer]\n", 2)
    agent.tick()

    network.unbuildable.clear()
    mark = len(network.calls)
    agent.tick()

    assert ("clone", PORT) in network.since(mark), "every interface runs, the clone is not whole"


@pytest.mark.parametrize(
    ("answer", "port", "expected"),
    [
        ((0, "55424\n"), 55424, True),
        ((0, "55424\n"), None, True),
        ((0, "0\n"), 55424, False),
        ((1, ""), None, False),
    ],
)
def test_an_interface_runs_while_its_process_answers_on_the_port(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: tuple[int, str],
    port: int | None,
    expected: bool,
) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert command == ["awg", "show", LG, "listen-port"]
        return subprocess.CompletedProcess(command, answer[0], answer[1], "")

    monkeypatch.setattr(subprocess, "run", run)

    assert Shell(tmp_path).running(LG, port) is expected
