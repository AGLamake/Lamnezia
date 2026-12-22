"""Fakes for the tests of the agents: lookups, a clock and the resolver process."""

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_kit.dns import ResolverError


class Lookups:
    """Lookups that finish at once, or only when `finish` is called if `held`."""

    def __init__(self, answers: dict[str, tuple[str, ...]]) -> None:
        self.answers = answers
        self.asked: list[str] = []
        self.held = False
        self.down = False
        self.closed = False
        self._waiting: list[tuple[Future[Any], str]] = []

    def submit(self, fn: Callable[[str], tuple[str, ...]], name: str, /) -> Future[Any]:
        self.asked.append(name)
        future: Future[Any] = Future()
        if self.held:
            self._waiting.append((future, name))
        else:
            self._answer(future, name)
        return future

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.closed = True

    def finish(self) -> None:
        for future, name in self._waiting:
            self._answer(future, name)
        self._waiting = []

    def lookup(self, name: str) -> tuple[str, ...]:
        if self.down:
            raise ResolverError("the resolver does not answer: timed out")
        if name not in self.answers:
            raise OSError("no such name")
        return self.answers[name]

    def _answer(self, future: Future[Any], name: str) -> None:
        try:
            future.set_result(self.lookup(name))
        except (OSError, ResolverError) as error:
            future.set_exception(error)


class Moment:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class FakeProcess:
    """A resolver process: runs until `code` is set."""

    code: int | None = None

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.code = 0

    def kill(self) -> None:
        self.code = -9

    def wait(self, timeout: float | None = None) -> int:
        return self.code or 0


@dataclass
class Unbound:
    """Starts fake resolver processes with the config they got; raises while `missing`."""

    missing: bool = False
    started: list[tuple[str, FakeProcess]] = field(default_factory=list)

    def __call__(self, config: Path) -> FakeProcess:
        if self.missing:
            raise FileNotFoundError("unbound-checkconf")
        process = FakeProcess()
        self.started.append((config.read_text(), process))
        return process

    @property
    def running(self) -> list[FakeProcess]:
        return [process for _, process in self.started if process.code is None]
