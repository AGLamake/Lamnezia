"""Own domains of an agent's rules: background lookups and the addresses they gave.

The names are resources the users visit: nothing here logs them or keeps them in a failure.
"""

from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Protocol

from agent_kit.dns import ResolverError, resolve
from agent_kit.resolver import RESOLVER_ERROR_LIMIT

# Seconds between lookups of the own domains, and lookups at a time.
RESOLVE_INTERVAL = 600
RESOLVE_WORKERS = 8
# Seconds before a round of lookups the resolver failed is tried again.
LOOKUP_RETRY = 60


class Pool(Protocol):
    def submit(self, fn: Callable[[str], tuple[str, ...]], name: str, /) -> Future[Any]: ...

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None: ...


class Domains:
    """The own domains of each group, by its port, and their addresses.

    The names are looked up in the background through the agent's own resolver, the one the
    clients ask, all at once every `interval` seconds and right after a group gets a new list,
    so a slow resolver never holds up the probes. No round starts while the resolver is not
    `ready`. A name that does not resolve keeps the addresses it had; when the resolver fails,
    `failure` says so and the round is tried again a minute later. Nothing about the
    names is logged or kept in the failure: they are resources the users visit.
    """

    def __init__(
        self,
        clock: Callable[[], float],
        lookup: Callable[[str], tuple[str, ...]] = resolve,
        pool: Pool | None = None,
        interval: float = RESOLVE_INTERVAL,
        ready: Callable[[], bool] = lambda: True,
    ) -> None:
        self._clock = clock
        self._lookup = lookup
        self._pool = pool if pool is not None else ThreadPoolExecutor(RESOLVE_WORKERS)
        self._interval = interval
        self._ready = ready
        self.failure = ""
        self._lists: dict[int, tuple[tuple[str, ...], tuple[str, ...]]] = {}
        self._addresses: dict[str, tuple[str, ...]] = {}
        self._round: dict[str, Future[Any]] = {}
        self._due = 0.0

    def set(self, port: int, local: tuple[str, ...], abroad: tuple[str, ...]) -> bool:
        """Give the group its domains; True when its addresses change."""
        before = self.addresses(port)
        self._lists[port] = (local, abroad)
        if not set(local + abroad) <= self._addresses.keys():
            self._due = 0.0
        return self.addresses(port) != before

    def drop(self, port: int) -> None:
        self._lists.pop(port, None)

    def close(self) -> None:
        """Drop the lookups not started yet; one under way ends by its own timeout."""
        self._pool.shutdown(wait=False, cancel_futures=True)

    def poll(self) -> bool:
        """Take a finished round and start one that is due; True when addresses changed."""
        changed = False
        if self._round and all(future.done() for future in self._round.values()):
            changed = self._take()
        if not self._round and self._lists and self._clock() >= self._due and self._ready():
            names = sorted(
                {name for pair in self._lists.values() for part in pair for name in part}
            )
            self._round = {name: self._pool.submit(self._lookup, name) for name in names}
            self._due = self._clock() + self._interval
            if all(future.done() for future in self._round.values()):
                changed = self._take() or changed
        return changed

    def addresses(self, port: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The addresses of the group's local and abroad domains."""
        local, abroad = self._lists.get(port, ((), ()))
        return self._of(local), self._of(abroad)

    def _of(self, names: Iterable[str]) -> tuple[str, ...]:
        return tuple(
            sorted({address for name in names for address in self._addresses.get(name, ())})
        )

    def _take(self) -> bool:
        before = {port: self.addresses(port) for port in self._lists}
        failures = []
        for name, future in self._round.items():
            error = future.exception()
            if isinstance(error, ResolverError):
                failures.append(str(error))
            elif error is None and (found := future.result()):
                self._addresses[name] = found
        self.failure = self._failure(failures, len(self._round))
        if failures:
            self._due = min(self._due, self._clock() + LOOKUP_RETRY)
        self._round = {}
        wanted = {name for pair in self._lists.values() for part in pair for name in part}
        for name in set(self._addresses) - wanted:
            del self._addresses[name]
        return any(self.addresses(port) != addresses for port, addresses in before.items())

    @staticmethod
    def _failure(failures: list[str], total: int) -> str:
        if not failures:
            return ""
        return f"{len(failures)} of {total} lookups failed: {failures[0]}"[:RESOLVER_ERROR_LIMIT]
