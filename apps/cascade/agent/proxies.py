"""SOCKS5 exits: hev-socks5-tunnel makes the interface that leads to each proxy."""

import contextlib
import json
import socket
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from agent_kit.commands import ok, write_secret
from amnezia_core.cascade_exits import Endpoint, Exit, SocksExit
from amnezia_core.cascade_nft import exit_route
from amnezia_core.cascade_rule_nft import exit_mark
from apps.cascade.agent.checks import Answer
from apps.cascade.agent.endpoints import resolve
from apps.cascade.agent.probes import answers, answers_udp

PROGRAM = "hev-socks5-tunnel"
# The traffic of the clients takes this address on every interface; the program answers to it.
ADDRESS = "198.18.0.1"
MTU = 1500
# Seconds the program has to bring its interface up, and to stop.
START_TIMEOUT, STOP_TIMEOUT = 5.0, 2.0
_PAUSE = 0.1


@dataclass(frozen=True)
class _Tunnel:
    """A running program and what it was started with."""

    proxy: SocksExit
    endpoint: Endpoint
    process: "subprocess.Popen[bytes]"

    @property
    def runs(self) -> bool:
        return self.process.poll() is None


class SocksTunnels:
    """One program for each proxy; one exit is never handled by two threads at a time.

    The program connects without a mark, so its way to the proxy is not through itself. When it
    dies its interface goes with it, and the clients wait at the route that holds them.
    """

    def __init__(
        self,
        folder: Path,
        reach: Callable[[int], bool] = answers,
        reach_udp: Callable[[int], bool] = answers_udp,
    ) -> None:
        self._folder = folder
        self._reach = reach
        self._reach_udp = reach_udp
        self._tunnels: dict[str, _Tunnel] = {}
        self._failed: set[str] = set()

    def check(self, way: Exit) -> Answer:
        """Start the program if needed and try the internet through it, then UDP as well.

        OSError when its interface does not come up.
        """
        proxy = way.way
        assert isinstance(proxy, SocksExit)
        tunnel = self._tunnels.get(way.link)
        if tunnel is None or tunnel.proxy != proxy or not tunnel.runs:
            self._open(way, proxy, resolve(proxy.endpoint))
        elif way.link in self._failed:
            # The name of the proxy may have a new address; without DNS the old one stays.
            with contextlib.suppress(socket.gaierror):
                endpoint = resolve(proxy.endpoint)
                if endpoint != tunnel.endpoint:
                    self._open(way, proxy, endpoint)
        mark = exit_mark(way.number)
        alive = self._reach(mark)
        (self._failed.discard if alive else self._failed.add)(way.link)
        return Answer(alive, udp=alive and self._reach_udp(mark))

    def close(self, way: Exit) -> None:
        """Stop the program, its interface goes too, and remove the file with the login."""
        self._failed.discard(way.link)
        self._stop(way)
        self._file(way).unlink(missing_ok=True)

    def _open(self, way: Exit, proxy: SocksExit, endpoint: Endpoint) -> None:
        self._stop(way)
        write_secret(self._file(way), _config(way.link, proxy, endpoint))
        # Its messages would name the addresses the clients visit.
        process = subprocess.Popen(
            [PROGRAM, str(self._file(way))],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        tunnel = self._tunnels[way.link] = _Tunnel(proxy, endpoint, process)
        deadline = time.monotonic() + START_TIMEOUT
        # The route is taken only once the interface is up.
        while not ok("ip", *exit_route(way).split()):
            if not tunnel.runs or time.monotonic() >= deadline:
                self._stop(way)
                raise OSError(f"{PROGRAM} has not brought {way.link} up")
            time.sleep(_PAUSE)

    def _stop(self, way: Exit) -> None:
        tunnel = self._tunnels.pop(way.link, None)
        if tunnel is None:
            return
        tunnel.process.terminate()
        try:
            tunnel.process.wait(STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            tunnel.process.kill()
            tunnel.process.wait()

    def _file(self, way: Exit) -> Path:
        return self._folder / f"{way.link}.yml"


def _config(link: str, proxy: SocksExit, endpoint: Endpoint) -> str:
    """The YAML file of the program. A JSON string is a YAML one, whatever the login has."""
    lines = [
        "tunnel:",
        f"  name: {link}",
        f"  mtu: {MTU}",
        f"  ipv4: {ADDRESS}",
        "socks5:",
        f"  address: {endpoint.host}",
        f"  port: {endpoint.port}",
        "  udp: 'udp'",
    ]
    if proxy.username:
        lines += [
            f"  username: {json.dumps(proxy.username, ensure_ascii=False)}",
            f"  password: {json.dumps(proxy.password, ensure_ascii=False)}",
        ]
    return "\n".join([*lines, "misc:", "  log-file: 'null'", "  log-level: error"]) + "\n"
