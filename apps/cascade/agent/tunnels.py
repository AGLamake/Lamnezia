"""The interfaces that lead to the exits, and whether the internet answers through one."""

import contextlib
import socket
from collections.abc import Callable
from pathlib import Path

from agent_kit import awg
from agent_kit.commands import run, write_secret
from amnezia_core.cascade_exits import AwgExit, Exit
from amnezia_core.cascade_nft import exit_mark, exit_route

# Asked over TCP through every exit: the address of a public resolver, reached by number.
TARGET = ("1.1.1.1", 443)
TIMEOUT = 4
KEEPALIVE = 25
# `socket.SO_MARK`, which Python names on Linux only.
_SO_MARK = 36


def reach(mark: int) -> bool:
    """Whether the target takes a TCP connection with this packet mark.

    An answer through a tunnel also proves its handshake is fresh.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(TIMEOUT)
        connection.setsockopt(socket.SOL_SOCKET, _SO_MARK, mark)
        try:
            connection.connect(TARGET)
        except OSError:
            return False
        return True


class AwgTunnels:
    """AmneziaWG exits; one exit is never handled by two threads at a time."""

    def __init__(self, folder: Path, reach: Callable[[int], bool] = reach) -> None:
        self._folder = folder
        self._reach = reach
        # What each interface was set up with.
        self._ready: dict[str, AwgExit] = {}
        self._failed: set[str] = set()

    def check(self, way: Exit) -> bool:
        """Bring the interface up if needed and try the internet through it.

        OSError or CalledProcessError when it cannot be brought up.
        """
        peer = way.way
        if not isinstance(peer, AwgExit):
            return False
        if self._ready.get(way.link) != peer or not awg.running(way.link):
            self._open(way, peer)
        elif way.link in self._failed:
            # The name of the server may have a new address; without DNS the old one stays.
            with contextlib.suppress(socket.gaierror):
                endpoint = _resolve(peer)
                run("awg", "set", way.link, "peer", peer.server_public_key, "endpoint", endpoint)
        alive = self._reach(exit_mark(way.number))
        (self._failed.discard if alive else self._failed.add)(way.link)
        return alive

    def close(self, way: Exit) -> None:
        """Remove the interface and the file with its keys."""
        self._ready.pop(way.link, None)
        self._failed.discard(way.link)
        awg.remove(way.link)
        self._file(way).unlink(missing_ok=True)

    def _open(self, way: Exit, peer: AwgExit) -> None:
        self._ready.pop(way.link, None)
        write_secret(self._file(way), _config(peer, _resolve(peer)))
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


def _resolve(peer: AwgExit) -> str:
    """The endpoint by address: `awg` itself would wait for a name for minutes."""
    host, port = peer.endpoint.host, peer.endpoint.port
    found = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)
    return f"{found[0][4][0]}:{port}"
