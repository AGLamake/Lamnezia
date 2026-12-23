"""Checks of the exits: each in a thread, so a dead exit delays neither the others nor the agent."""

import subprocess
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Protocol

from agent_kit.health import Health
from amnezia_core.cascade import CascadeConfig
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_state import Limiting

_THREADS = 32


@dataclass(frozen=True)
class Answer:
    """What a check found: whether the internet answers through the exit, and over UDP too, and
    whether the speed limit is in place."""

    alive: bool
    udp: bool
    limiting: Limiting = Limiting.OFF


class Tunnels(Protocol):
    """What the checks do to the exits; both methods run commands and may raise their errors."""

    def check(self, way: Exit) -> Answer:
        """Bring the exit up if needed and try the internet through it."""
        ...

    def close(self, way: Exit) -> None:
        """Remove the interface of the exit."""


@dataclass
class Watch:
    """An exit as the rules see it. It is out of use after several failures in a row and back
    after several good checks, but the first good check of a new one is enough. UDP is lost after
    several failures too and is back at once."""

    alive: bool = False
    udp: bool = False
    udp_failures: int = 0
    changed_at: int | None = None
    health: Health = field(default_factory=Health)
    good: int = 0
    due: float = 0.0
    limiting: Limiting = Limiting.OFF

    def record(self, answer: Answer, now: int, config: CascadeConfig) -> bool:
        """Take the result of a check; True if the exit went up or down."""
        answered = answer.alive
        self.limiting = answer.limiting
        if answered:
            self.udp_failures = 0 if answer.udp else self.udp_failures + 1
            self.udp = answer.udp or (self.udp and self.udp_failures < config.failures)
        self.health.record(answered, now)
        self.good = self.good + 1 if answered else 0
        if self.alive:
            changed = self.health.failures >= config.failures
        else:
            changed = self.good >= (1 if self.changed_at is None else config.recovery)
        if changed:
            self.alive, self.changed_at = not self.alive, now
        return changed


class Checks:
    """Runs the checks when they are due. `tunnels` has the handler of each kind of exit; `done`
    is called from a thread when a check has ended."""

    def __init__(
        self,
        tunnels: Mapping[str, Tunnels],
        done: Callable[[], None],
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = print,
    ) -> None:
        self._tunnels = tunnels
        self._done = done
        self._clock = clock
        self._log = log
        self._config = CascadeConfig(())
        self._exits: dict[int, Exit] = {}
        self._closing: dict[int, Exit] = {}
        self._jobs: dict[int, Future[Answer]] = {}
        self._pool = ThreadPoolExecutor(_THREADS, thread_name_prefix="exit")
        self.watches: dict[int, Watch] = {}

    @property
    def working(self) -> frozenset[int]:
        return frozenset(number for number, watch in self.watches.items() if watch.alive)

    @property
    def without_udp(self) -> frozenset[int]:
        """Working exits that do not carry UDP."""
        return frozenset(number for number in self.working if not self.watches[number].udp)

    @property
    def settled(self) -> bool:
        """Every exit has been checked at least once."""
        return all(watch.health.checked_at is not None for watch in self.watches.values())

    def configure(self, config: CascadeConfig) -> None:
        """Check the exits of the config from now on; the interfaces of the others go."""
        before, self._config = self._exits, config
        self._exits = {way.number: way for way in config.exits if way.enabled}
        self._closing |= before
        for number, way in self._exits.items():
            self._closing.pop(number, None)
            watch = self.watches.setdefault(number, Watch())
            if before.get(number) != way:
                watch.due = 0.0
        self.watches = {number: self.watches[number] for number in self._exits}

    def poll(self) -> bool:
        """Take the results, start the checks that are due; True if there were results."""
        now = self._clock()
        ended = [number for number, job in self._jobs.items() if job.done()]
        for number in ended:
            self._take(number, self._jobs.pop(number), int(now))
        for number in [number for number in self._closing if number not in self._jobs]:
            way = self._closing.pop(number)
            self._tunnels[way.way.KIND].close(way)
        for number, way in self._exits.items():
            watch = self.watches[number]
            if number not in self._jobs and now >= watch.due:
                watch.due = now + self._config.check_interval
                self._jobs[number] = self._pool.submit(self._tunnels[way.way.KIND].check, way)
                self._jobs[number].add_done_callback(lambda _job: self._done())
        return bool(ended)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _take(self, number: int, job: Future[Answer], now: int) -> None:
        try:
            answer = job.result()
        except (OSError, subprocess.SubprocessError) as error:
            self._log(f"exit {number}: {error}")
            answer = Answer(alive=False, udp=False)
        watch = self.watches.get(number)
        if watch is not None and watch.record(answer, now, self._config):
            self._log(f"exit {number}: {'up' if watch.alive else 'down'}")
