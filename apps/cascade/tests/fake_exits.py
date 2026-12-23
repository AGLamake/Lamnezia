"""Exits in memory, and a thread pool that runs its jobs at once."""

from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from amnezia_core.cascade_exits import AwgExit, Exit, SocksExit
from apps.cascade.agent.checks import Answer, Tunnels


class FakeTunnels:
    """The internet answers through the exits in `alive`; over TCP only through those in
    `tcp_only`; the ones in `broken` do not come up."""

    def __init__(self, *alive: int) -> None:
        self.alive = set(alive)
        self.broken: set[int] = set()
        self.tcp_only: set[int] = set()
        self.checked: list[int] = []
        self.closed: list[int] = []

    @property
    def by_kind(self) -> dict[str, Tunnels]:
        """As the checks take them."""
        return {AwgExit.KIND: self, SocksExit.KIND: self}

    def check(self, way: Exit) -> Answer:
        self.checked.append(way.number)
        if way.number in self.broken:
            raise OSError("no such device")
        alive = way.number in self.alive
        return Answer(alive, udp=alive and way.number not in self.tcp_only)

    def close(self, way: Exit) -> None:
        self.closed.append(way.number)


class InlinePool:
    """In place of ThreadPoolExecutor."""

    def __init__(self, *_arguments: object, **_options: object) -> None:
        pass

    def submit(self, work: Callable[..., Answer], *arguments: Any) -> "Future[Answer]":
        future: Future[Answer] = Future()
        try:
            future.set_result(work(*arguments))
        except Exception as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_options: object) -> None:
        pass
