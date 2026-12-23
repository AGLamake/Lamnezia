"""The interface of an AmneziaWG exit: how it is set up, checked, pointed again and removed."""

import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agent_kit import awg as awg_module
from amnezia_core.cascade_exits import Endpoint, Exit
from amnezia_core.tests.test_cascade import KEY, PSK, awg, socks
from apps.cascade.agent import tunnels as module
from apps.cascade.agent.tunnels import AwgTunnels

EXIT = Exit(7, awg())
MARK = 0x700


class Bench:
    """Records the commands. `addresses`: what the name of the server has; `alive`: whether the
    target answers."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.commands: list[str] = []
        self.links: set[str] = set()
        self.addresses = ["203.0.113.5"]
        self.alive = True
        self.marks: list[int] = []
        self.tunnels = AwgTunnels(folder, self._reach)
        monkeypatch.setattr(module, "run", self._run)
        monkeypatch.setattr(awg_module, "create", self.links.add)
        monkeypatch.setattr(awg_module, "remove", self.links.discard)
        monkeypatch.setattr(awg_module, "running", self.links.__contains__)
        monkeypatch.setattr(socket, "getaddrinfo", self._resolve)

    def _run(self, *command: str) -> str:
        self.commands.append(" ".join(command))
        return ""

    def _reach(self, mark: int) -> bool:
        self.marks.append(mark)
        return self.alive

    def _resolve(self, _host: str, port: int, *_kind: Any) -> list[Any]:
        if not self.addresses:
            raise socket.gaierror
        return [(0, 0, 0, "", (address, port)) for address in self.addresses]


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    return Bench(tmp_path, monkeypatch)


def test_the_interface_is_set_up_once(bench: Bench, tmp_path: Path) -> None:
    assert bench.tunnels.check(EXIT)
    assert bench.tunnels.check(EXIT)

    assert bench.commands == [
        f"awg setconf ce7 {tmp_path / 'ce7.conf'}",
        "ip address flush dev ce7",
        "ip address add 10.8.1.7/32 dev ce7",
        "ip link set ce7 mtu 1376 up",
        "ip route replace default dev ce7 metric 1 table 10007",
    ]
    assert bench.marks == [MARK, MARK]


def test_the_keys_are_in_the_file_only(bench: Bench, tmp_path: Path) -> None:
    bench.tunnels.check(EXIT)

    text = (tmp_path / "ce7.conf").read_text(encoding="utf-8")
    assert f"PresharedKey = {PSK}" in text
    assert "I1 = <b 0x01><r 2>" in text
    assert "Endpoint = 203.0.113.5:55424" in text
    assert not any(secret in line for line in bench.commands for secret in (PSK, KEY.private_key))


def test_a_server_without_a_preshared_key(bench: Bench, tmp_path: Path) -> None:
    bench.tunnels.check(Exit(7, awg(preshared_key="")))

    assert "PresharedKey" not in (tmp_path / "ce7.conf").read_text(encoding="utf-8")


def test_a_changed_exit_and_a_lost_interface_are_set_up_again(bench: Bench) -> None:
    bench.tunnels.check(EXIT)
    bench.tunnels.check(Exit(7, awg(endpoint=Endpoint("203.0.113.9", 1))))
    bench.links.clear()
    bench.tunnels.check(EXIT)

    assert len([line for line in bench.commands if "setconf" in line]) == 3


def test_after_a_failure_the_name_is_asked_again(bench: Bench) -> None:
    bench.alive = False
    assert not bench.tunnels.check(EXIT)
    bench.commands.clear()
    bench.addresses = ["203.0.113.77"]

    bench.tunnels.check(EXIT)

    assert bench.commands == [f"awg set ce7 peer {KEY.public_key} endpoint 203.0.113.77:55424"]


def test_without_dns_the_old_address_stays(bench: Bench) -> None:
    bench.alive = False
    bench.tunnels.check(EXIT)
    bench.commands.clear()
    bench.addresses, bench.alive = [], True

    assert bench.tunnels.check(EXIT)
    assert bench.commands == []


def test_a_half_made_interface_is_set_up_from_the_start(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*command: str) -> str:
        raise subprocess.CalledProcessError(1, command)

    with monkeypatch.context() as broken:
        broken.setattr(module, "run", fail)
        with pytest.raises(subprocess.CalledProcessError):
            bench.tunnels.check(EXIT)

    assert bench.tunnels.check(EXIT)
    assert "setconf" in bench.commands[0]


def test_close_removes_the_interface_and_its_keys(bench: Bench, tmp_path: Path) -> None:
    bench.tunnels.check(EXIT)

    bench.tunnels.close(EXIT)

    assert bench.links == set()
    assert list(tmp_path.iterdir()) == []


def test_another_kind_of_exit_does_not_work(bench: Bench) -> None:
    assert not bench.tunnels.check(Exit(3, socks()))
    assert bench.commands == []
