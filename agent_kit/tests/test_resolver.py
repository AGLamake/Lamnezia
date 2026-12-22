"""The resolver of an agent's clients: start, retry, readiness and the state it tells."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from agent_kit.resolver import RESOLVER_ERROR_LIMIT, RESOLVER_RETRY, Resolver, start_unbound
from agent_kit.tests.fakes import FakeProcess, Moment, Unbound

SUBNET = "10.8.1.0/24"


@pytest.fixture
def unbound() -> Unbound:
    return Unbound()


def test_a_resolver_that_does_not_start_is_tried_again_later(tmp_path: Path) -> None:
    clock, log, unbound = Moment(), list[str](), Unbound(missing=True)
    resolver = Resolver(tmp_path, clock, log.append, unbound)

    assert not resolver.serve([SUBNET])
    assert not resolver.stale()
    clock.now += RESOLVER_RETRY
    assert resolver.stale() and not resolver.serve([SUBNET])
    unbound.missing = False
    clock.now += RESOLVER_RETRY

    assert resolver.serve([SUBNET])
    assert len(log) == 1 and "resolver not started" in log[0]


def test_unbound_runs_with_its_output_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "", "")

    def popen(command: list[str], **kwargs: Any) -> object:
        calls.append((command, kwargs))
        return object()

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", popen)

    start_unbound(tmp_path / "resolver.conf")

    (check, _), (command, options) = calls
    assert check[0] == "unbound-checkconf"
    assert command[:3] == ["unbound", "-d", "-p"]
    assert options["stdout"] == options["stderr"] == subprocess.DEVNULL


def test_a_bad_config_is_not_started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "syntax error", "")

    monkeypatch.setattr(subprocess, "run", run)

    with pytest.raises(OSError, match="syntax error"):
        start_unbound(tmp_path / "resolver.conf")


def test_a_long_failure_is_cut_in_the_state(tmp_path: Path) -> None:
    def start(config: Path) -> FakeProcess:
        raise OSError("bad config: " + "x" * 1000)

    resolver = Resolver(tmp_path, Moment(), lambda line: None, start)
    resolver.serve([SUBNET])

    state = resolver.state()
    assert state["status"] == "failed"
    assert len(state["error"]) == RESOLVER_ERROR_LIMIT


def test_a_started_resolver_is_no_longer_missing(tmp_path: Path) -> None:
    clock, unbound = Moment(), Unbound(missing=True)
    resolver = Resolver(tmp_path, clock, lambda line: None, unbound)
    resolver.serve([SUBNET])
    unbound.missing = False
    clock.now += RESOLVER_RETRY

    resolver.serve([SUBNET])

    assert resolver.state() == {"status": "running"}


def test_a_resolver_just_started_is_ready_once_its_port_opens(
    tmp_path: Path, unbound: Unbound
) -> None:
    checks: list[bool] = [False, True]
    resolver = Resolver(tmp_path, Moment(), lambda line: None, unbound, lambda: checks.pop(0))
    assert not resolver.ready(), "not started"

    resolver.serve([SUBNET])

    assert not resolver.ready(), "unbound is still starting"
    assert resolver.ready()
    assert resolver.ready(), "an open port is not checked again"
    assert not checks


def test_a_restarted_resolver_waits_for_its_port_again(tmp_path: Path, unbound: Unbound) -> None:
    open_port = True
    resolver = Resolver(tmp_path, Moment(), lambda line: None, unbound, lambda: open_port)
    resolver.serve([SUBNET])
    assert resolver.ready()

    open_port = False
    resolver.serve([SUBNET, "10.8.2.0/24"])

    assert not resolver.ready()
