"""Starts the cascade agent in its container."""

import signal
import sys
import threading
from pathlib import Path

from amnezia_core.cascade_exits import AwgExit, SocksExit
from apps.cascade.agent.agent import POLL, RETRY, Agent
from apps.cascade.agent.attachments import Attachments
from apps.cascade.agent.checks import Checks, Tunnels
from apps.cascade.agent.docker import Docker
from apps.cascade.agent.guard import Guard
from apps.cascade.agent.limits import LimitedTunnels
from apps.cascade.agent.links import Links
from apps.cascade.agent.proxies import SocksTunnels
from apps.cascade.agent.router import Router
from apps.cascade.agent.tunnels import AwgTunnels

FOLDER = Path("/opt/amnezia/cascade")


def _log(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def main(folder: Path = FOLDER) -> None:
    """Work until the container is stopped. The links die with it, and the clients wait."""
    signal.signal(signal.SIGTERM, lambda _signal, _frame: sys.exit(0))
    wake = threading.Event()
    docker = Docker()
    tunnels: dict[str, Tunnels] = {
        AwgExit.KIND: LimitedTunnels(AwgTunnels(folder), log=_log),
        SocksExit.KIND: LimitedTunnels(SocksTunnels(folder), log=_log),
    }
    checks = Checks(tunnels, wake.set, log=_log)
    attachments = Attachments(docker, Links(), Guard(), log=_log)
    agent = Agent(folder, Router(), checks, attachments, log=_log)

    def changed() -> None:
        agent.containers_changed()
        wake.set()

    threading.Thread(target=docker.watch, args=(changed,), daemon=True).start()
    try:
        while True:
            wake.clear()
            wake.wait(POLL if agent.step() else RETRY)
    finally:
        agent.close()
        checks.close()


if __name__ == "__main__":
    main()
