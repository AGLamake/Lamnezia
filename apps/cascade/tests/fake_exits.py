"""Exits in memory, and a thread pool that runs its jobs at once."""

from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from amnezia_core.cascade_exits import Exit


class FakeTunnels:
    """The internet answers through the exits in `alive`; the ones in `broken` do not come up."""

    def __init__(self, *alive: int) -> None:
        self.alive = set(alive)
        self.broken: set[int] = set()
        self.checked: list[int] = []
        self.closed: list[int] = []

    def check(self, way: Exit) -> bool:
        self.checked.append(way.number)
        if way.number in self.broken:
            raise OSError("no such device")
        return way.number in self.alive

    def close(self, way: Exit) -> None:
        self.closed.append(way.number)


class InlinePool:
    """In place of ThreadPoolExecutor."""

    def __init__(self, *_arguments: object, **_options: object) -> None:
        pass

    def submit(self, work: Callable[..., bool], *arguments: Any) -> "Future[bool]":
        future: Future[bool] = Future()
        try:
            future.set_result(work(*arguments))
        except Exception as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_options: object) -> None:
        pass
