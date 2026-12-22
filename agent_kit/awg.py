"""AmneziaWG interfaces of an agent: create, configure and check one, and a channel over it."""

import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agent_kit.commands import ok, run, write_secret

# Seconds a ping through a channel waits for its answer.
PING_TIMEOUT = 1


def create(name: str) -> bool:
    """Start the userspace interface unless it is there; True if it was created."""
    if ok("ip", "link", "show", name):
        return False
    run("amneziawg-go", name)
    return True


def remove(name: str) -> None:
    """Delete the interface; nothing happens when there is none."""
    ok("ip", "link", "del", name)


def interface_config(
    private_key: str, awg_params: Mapping[str, Any], listen_port: int | None = None
) -> str:
    """The `[Interface]` section for `awg setconf` and `awg syncconf`."""
    lines = ["[Interface]", f"PrivateKey = {private_key}"]
    if listen_port is not None:
        lines.append(f"ListenPort = {listen_port}")
    lines += [f"{key} = {value}" for key, value in awg_params.items()]
    return "\n".join(lines) + "\n"


def running(name: str, port: int | None = None) -> bool:
    """Whether the process of the interface answers; with `port`, whether it listens on it."""
    # `awg` asks the process of the interface: a dead or lost one gives an error.
    found = subprocess.run(
        ["awg", "show", name, "listen-port"], capture_output=True, text=True, check=False
    )
    return found.returncode == 0 and (port is None or found.stdout.strip() == str(port))


def handshaken(output: str) -> bool:
    """`awg show <if> latest-handshakes` has a peer with a handshake time other than 0."""
    return any(line.split()[-1:] not in ([], ["0"]) for line in output.splitlines())


class AwgChannel:
    """A channel as an AmneziaWG client of a server, with the parameters of its clients: filters
    on the way pass it like any client (docs/SPLIT.md section 10).

    `peer` is the client part of the config: `private_key`, `awg_params`, `preshared_key`,
    `address` and `server_public_key`. Another kind of channel would be a class with the same
    methods.
    """

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def open(self, name: str, peer: Mapping[str, Any]) -> None:
        """Bring the interface up; a new or changed one has no peer until `point`."""
        created = create(name)
        text = interface_config(peer["private_key"], peer["awg_params"])
        changed = write_secret(self._folder / f"{name}.conf", text)
        write_secret(self._folder / f"{name}.psk", f"{peer['preshared_key']}\n")
        if created or changed:
            # setconf drops the peer: the agent points the channel again right after.
            run("awg", "setconf", name, str(self._folder / f"{name}.conf"))
        run("ip", "address", "replace", str(peer["address"]), "dev", name)
        run("ip", "link", "set", name, "up")

    def point(self, name: str, peer: Mapping[str, Any], endpoint: str) -> None:
        """Point the channel at the server; only the endpoint of its peer changes."""
        key = str(peer["server_public_key"])
        run(
            "awg", "set", name, "peer", key, "preshared-key", str(self._folder / f"{name}.psk"),
            "endpoint", endpoint, "allowed-ips", "0.0.0.0/0", "persistent-keepalive", "25",
        )  # fmt: skip

    @staticmethod
    def alive(name: str, target: str) -> bool:
        """Whether the target answers a ping through the channel."""
        return ok("ping", "-c", "1", "-W", str(PING_TIMEOUT), "-I", name, target)

    @staticmethod
    def close(name: str) -> None:
        remove(name)
