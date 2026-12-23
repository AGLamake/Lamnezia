"""SOCKS5 exits: the program of each proxy, its file with the login, its checks and its end."""

import json
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from amnezia_core.cascade_exits import Exit
from amnezia_core.tests.test_cascade import socks
from apps.cascade.agent import proxies as module
from apps.cascade.agent.checks import Answer
from apps.cascade.agent.proxies import SocksTunnels

EXIT = Exit(7, socks())
MARK = 0x700


class FakeProgram:
    """In place of a running hev-socks5-tunnel; a `stubborn` one has to be killed."""

    def __init__(self, stubborn: bool) -> None:
        self.stubborn = stubborn
        self.code: int | None = None

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.code = None if self.stubborn else 0

    def kill(self) -> None:
        self.code = -9

    def wait(self, timeout: float | None = None) -> int:
        if self.code is None:
            raise subprocess.TimeoutExpired("hev", timeout or 0)
        return self.code


class Bench:
    """`refusals`: how many times the route is refused before the interface is up."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.programs: list[FakeProgram] = []
        self.commands: list[list[str]] = []
        self.routes: list[str] = []
        self.address = "203.0.113.5"
        self.refusals = 0
        self.stubborn = self.dies = False
        self.alive = self.udp = True
        self.udp_marks: list[int] = []
        self.tunnels = SocksTunnels(folder, lambda _mark: self.alive, self._reach_udp)
        monkeypatch.setattr(subprocess, "Popen", self._start)
        monkeypatch.setattr(module, "ok", self._route)
        monkeypatch.setattr(time, "sleep", lambda _seconds: None)
        monkeypatch.setattr(socket, "getaddrinfo", self._resolve)

    @property
    def running(self) -> list[FakeProgram]:
        return [program for program in self.programs if program.code is None]

    def _reach_udp(self, mark: int) -> bool:
        self.udp_marks.append(mark)
        return self.udp

    def _start(self, command: list[str], **streams: Any) -> FakeProgram:
        assert set(streams.values()) == {subprocess.DEVNULL}
        self.commands.append(command)
        self.programs.append(FakeProgram(self.stubborn))
        return self.programs[-1]

    def _route(self, *command: str) -> bool:
        self.routes.append(" ".join(command))
        if self.dies:
            self.programs[-1].code = 1
        self.refusals -= 1
        return self.refusals < 0 and not self.dies

    def _resolve(self, _host: str, port: int, *_kind: Any) -> list[Any]:
        if not self.address:
            raise socket.gaierror
        return [(0, 0, 0, "", (self.address, port))]


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    return Bench(tmp_path, monkeypatch)


def test_the_program_is_started_once_and_the_route_waits_for_it(
    bench: Bench, tmp_path: Path
) -> None:
    bench.refusals = 2

    assert bench.tunnels.check(EXIT) == Answer(alive=True, udp=True)
    assert bench.tunnels.check(EXIT).alive

    assert bench.commands == [["hev-socks5-tunnel", str(tmp_path / "cs7.yml")]]
    assert bench.routes == ["ip route replace default dev cs7 metric 1 table 10007"] * 3
    assert bench.udp_marks == [MARK, MARK]


def test_the_login_is_in_the_file_only(bench: Bench, tmp_path: Path) -> None:
    login = {"username": 'li"sa: #1', "password": "п\\ass"}
    bench.tunnels.check(Exit(7, socks(**login)))

    lines = (tmp_path / "cs7.yml").read_text(encoding="utf-8").splitlines()
    for name, value in login.items():
        line = next(line for line in lines if line.startswith(f"  {name}: "))
        assert json.loads(line.partition(": ")[2]) == value
        assert value not in str(bench.commands) + str(bench.routes)
    assert "  address: 203.0.113.5" in lines
    assert "  log-file: 'null'" in lines


def test_an_open_proxy_gets_no_login(bench: Bench, tmp_path: Path) -> None:
    bench.tunnels.check(Exit(7, socks("", "")))

    assert "username" not in (tmp_path / "cs7.yml").read_text(encoding="utf-8")


def test_a_proxy_without_udp(bench: Bench) -> None:
    bench.udp = False

    assert bench.tunnels.check(EXIT) == Answer(alive=True, udp=False)


def test_a_dead_proxy_is_not_asked_over_udp(bench: Bench) -> None:
    bench.alive = False

    assert bench.tunnels.check(EXIT) == Answer(alive=False, udp=False)
    assert bench.udp_marks == []


def test_a_changed_proxy_and_a_dead_program_are_started_again(bench: Bench) -> None:
    bench.tunnels.check(EXIT)
    bench.tunnels.check(Exit(7, socks(password="other")))
    assert len(bench.programs) == 2
    assert len(bench.running) == 1

    bench.programs[-1].code = 139
    bench.tunnels.check(Exit(7, socks(password="other")))

    assert len(bench.programs) == 3
    assert len(bench.running) == 1


def test_after_a_failure_a_new_address_of_the_name_is_used(bench: Bench) -> None:
    bench.alive = False
    bench.tunnels.check(EXIT)
    bench.tunnels.check(EXIT)
    bench.address = ""
    bench.tunnels.check(EXIT)
    assert len(bench.programs) == 1

    bench.address = "203.0.113.77"
    bench.tunnels.check(EXIT)

    assert len(bench.programs) == 2
    assert len(bench.running) == 1


@pytest.mark.parametrize("dies", [True, False])
def test_an_interface_that_does_not_come_up_is_an_error_without_the_login(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, dies: bool
) -> None:
    monkeypatch.setattr(module, "START_TIMEOUT", 0.0)
    bench.dies, bench.refusals = dies, 5

    with pytest.raises(OSError, match="has not brought cs7 up") as error:
        bench.tunnels.check(EXIT)

    assert "proxy-password" not in str(error.value)
    assert bench.running == []


def test_close_stops_the_program_and_removes_its_file(bench: Bench, tmp_path: Path) -> None:
    bench.stubborn = True
    bench.tunnels.check(EXIT)

    bench.tunnels.close(EXIT)
    bench.tunnels.close(EXIT)

    assert [program.code for program in bench.programs] == [-9]
    assert list(tmp_path.iterdir()) == []
