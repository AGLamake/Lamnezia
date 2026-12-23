"""AmneziaWG exits: the interface that leads to each, and whether the internet answers there."""

import contextlib
import socket
from collections.abc import Callable
from pathlib import Path

from agent_kit import awg
from agent_kit.commands import run, write_secret
from amnezia_core.cascade_exits import AwgExit, Exit
from amnezia_core.cascade_nft import exit_route
from amnezia_core.cascade_rule_nft import exit_mark
from apps.cascade.agent.checks import Answer
from apps.cascade.agent.endpoints import resolve
from apps.cascade.agent.probes import connects

KEEPALIVE = 25


class AwgTunnels:
    """AmneziaWG exits; one exit is never handled by two threads at a time."""

    def __init__(self, folder: Path, reach: Callable[[int], bool] = connects) -> None:
        self._folder = folder
        self._reach = reach
        # What each interface was set up with.
        self._ready: dict[str, AwgExit] = {}
        self._failed: set[str] = set()

    def check(self, way: Exit) -> Answer:
        """Bring the interface up if needed and try the internet through it.

        OSError or CalledProcessError when it cannot be brought up.
        """
        peer = way.way
        assert isinstance(peer, AwgExit)
        if self._ready.get(way.link) != peer or not awg.running(way.link):
            self._open(way, peer)
        elif way.link in self._failed:
            # The name of the server may have a new address; without DNS the old one stays.
            with contextlib.suppress(socket.gaierror):
                endpoint = str(resolve(peer.endpoint))
                run("awg", "set", way.link, "peer", peer.server_public_key, "endpoint", endpoint)
        alive = self._reach(exit_mark(way.number))
        (self._failed.discard if alive else self._failed.add)(way.link)
        return Answer(alive, udp=alive)

    def close(self, way: Exit) -> None:
        """Remove the interface and the file with its keys."""
        self._ready.pop(way.link, None)
        self._failed.discard(way.link)
        awg.remove(way.link)
        self._file(way).unlink(missing_ok=True)

    def _open(self, way: Exit, peer: AwgExit) -> None:
        self._ready.pop(way.link, None)
        write_secret(self._file(way), _config(peer, str(resolve(peer.endpoint))))
        awg.create(way.link)
        run("awg", "setconf", way.link, str(self._file(way)))
        run("ip", "address", "flush", "dev", way.link)
        # Without its network, which would lead there past the rules.
        run("ip", "address", "add", f"{peer.address.ip}/32", "dev", way.link)
        run("ip", "link", "set", way.link, "mtu", str(peer.mtu), "up")
        run("ip", *exit_route(way).split())
        self._ready[way.link] = peer

    def _file(self, way: Exit) -> Path:
        return self._folder / f"{way.link}.conf"


def _config(peer: AwgExit, endpoint: str) -> str:
    """The file for `awg setconf`, with the peer: a server without a preshared key has no line."""
    lines = [
        awg.interface_config(peer.private_key, peer.awg_params),
        "[Peer]",
        f"PublicKey = {peer.server_public_key}",
        *([f"PresharedKey = {peer.preshared_key}"] if peer.preshared_key else []),
        f"Endpoint = {endpoint}",
        "AllowedIPs = 0.0.0.0/0",
        f"PersistentKeepalive = {KEEPALIVE}",
    ]
    return "\n".join(lines) + "\n"
