"""The AmneziaWG interfaces of an agent and a channel over one, on recorded commands."""

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_kit import awg
from agent_kit.awg import AwgChannel

NAME = "ce1"
PEER = {
    "private_key": "private",
    "preshared_key": "psk",
    "server_public_key": "server",
    "address": "10.8.1.253/32",
    "awg_params": {"Jc": 4, "H1": "5-9"},
}


class Commands:
    """Records the commands; the ones that start with a line of `failing` fail."""

    def __init__(self) -> None:
        self.done: list[str] = []
        self.failing: list[str] = []
        self.output = ""

    def __call__(self, command: Sequence[str], **options: Any) -> subprocess.CompletedProcess[str]:
        line = " ".join(command)
        self.done.append(line)
        failed = any(line.startswith(start) for start in self.failing)
        if failed and options.get("check"):
            raise subprocess.CalledProcessError(1, list(command))
        return subprocess.CompletedProcess(list(command), int(failed), self.output, "")


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> Commands:
    commands = Commands()
    monkeypatch.setattr(subprocess, "run", commands)
    return commands


def test_the_config_of_an_interface() -> None:
    config = awg.interface_config("private", {"Jc": 4})

    assert config == "[Interface]\nPrivateKey = private\nJc = 4\n"
    assert "ListenPort = 443\n" in awg.interface_config("private", {}, listen_port=443)


def test_a_new_channel_is_created_and_configured(tmp_path: Path, commands: Commands) -> None:
    commands.failing = [f"ip link show {NAME}"]

    AwgChannel(tmp_path).open(NAME, PEER)

    config = tmp_path / f"{NAME}.conf"
    assert config.read_text() == "[Interface]\nPrivateKey = private\nJc = 4\nH1 = 5-9\n"
    assert (tmp_path / f"{NAME}.psk").read_text() == "psk\n"
    assert commands.done[1:] == [
        f"amneziawg-go {NAME}",
        f"awg setconf {NAME} {config}",
        f"ip address replace 10.8.1.253/32 dev {NAME}",
        f"ip link set {NAME} up",
    ]


def test_an_unchanged_channel_keeps_its_peer(tmp_path: Path, commands: Commands) -> None:
    channel = AwgChannel(tmp_path)
    channel.open(NAME, PEER)
    commands.done.clear()

    channel.open(NAME, PEER)

    assert not any("amneziawg-go" in line or "setconf" in line for line in commands.done)


def test_changed_parameters_configure_the_channel_again(tmp_path: Path, commands: Commands) -> None:
    channel = AwgChannel(tmp_path)
    channel.open(NAME, PEER)
    commands.done.clear()

    channel.open(NAME, {**PEER, "awg_params": {"Jc": 5}})

    assert any(line.startswith(f"awg setconf {NAME}") for line in commands.done)


def test_pointing_changes_only_the_endpoint_of_the_peer(tmp_path: Path, commands: Commands) -> None:
    AwgChannel(tmp_path).point(NAME, PEER, "203.0.113.10:55424")

    (line,) = commands.done
    assert line == (
        f"awg set {NAME} peer server preshared-key {tmp_path / f'{NAME}.psk'} "
        "endpoint 203.0.113.10:55424 allowed-ips 0.0.0.0/0 persistent-keepalive 25"
    )


def test_a_channel_is_alive_while_the_target_answers_through_it(commands: Commands) -> None:
    assert AwgChannel.alive(NAME, "1.1.1.1")
    assert commands.done == [f"ping -c 1 -W 1 -I {NAME} 1.1.1.1"]

    commands.failing = ["ping"]
    assert not AwgChannel.alive(NAME, "1.1.1.1")


def test_an_interface_runs_while_its_process_answers(commands: Commands) -> None:
    commands.output = "55424\n"
    assert awg.running(NAME)
    assert awg.running(NAME, 55424)
    assert not awg.running(NAME, 443), "listens on another port"

    commands.failing = ["awg show"]
    assert not awg.running(NAME)


def test_closing_a_channel_that_is_gone_is_no_error(commands: Commands) -> None:
    commands.failing = ["ip link del"]

    AwgChannel.close(NAME)

    assert commands.done == [f"ip link del {NAME}"]


@pytest.mark.parametrize(
    ("output", "expected"), [("", False), ("key\t0\n", False), ("a\t0\nb\t1766400000\n", True)]
)
def test_a_handshake_has_a_time(output: str, expected: bool) -> None:
    assert awg.handshaken(output) is expected
